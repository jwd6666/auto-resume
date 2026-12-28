"""多平台任务调度器。

架构要点：
- 每个投递计划（Task）在独立线程里跑独立的 Proactor 事件循环（兼容 Windows Playwright）；
- 一个计划可包含多个平台目标 PlatformTarget：
  - exec_mode="parallel"：在同一个事件循环内并发运行多个平台的 Automator（各自独立 Chrome 实例）；
  - exec_mode="serial"：按勾选顺序依次轮投各平台，同一时刻只开一个平台浏览器；
- 浏览器登录态按「平台」隔离与共享：profile_key = platform_<平台>，同平台跨计划复用登录 Cookie；
  投递计数与任务去重则按「运行 key（run_key）」隔离（单平台计划沿用计划 id，多平台为 <计划id>_<平台>），
  两者解耦互不干扰；
- 平台互斥锁：同一平台浏览器目录同一时间只允许一个自动化实例占用，跨计划争用时排队等待并打日志，
  彻底避免 Chrome user_data_dir 独占锁冲突；
- 跨循环日志/状态推送通过 run_coroutine_threadsafe 调度回 FastAPI 主循环执行。
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import WebSocket

from ..core.config import PROFILES_DIR
from ..core.logger import get_logger
from ..schemas.task import (
    AIConfig,
    JobFilter,
    PlatformTarget,
    SubTask,
    TaskCreate,
    TaskInfo,
    build_platform_targets,
)
from . import storage
from .platforms.base import (
    BasePlatformAutomator,
    clear_login_session,
    clear_profile,
    has_login_session,
    platform_profile_key,
)
from .platforms.registry import (
    ALL_PLATFORM_KEYS,
    PLATFORM_META,
    normalize_platform,
    resolve_automator,
)


def run_key_for(info: TaskInfo, platform: str) -> str:
    """平台目标在 greeted_jobs 表中的存储 key：单平台计划沿用任务 id，多平台按平台区分。"""
    if len(info.platforms or []) <= 1:
        return info.id
    return f"{info.id}_{platform}"


class TaskRuntime:
    """投递计划的运行时状态。"""

    def __init__(self, info: TaskInfo) -> None:
        self.info = info
        self.automator: Optional[BasePlatformAutomator] = None
        self.automators: Dict[str, BasePlatformAutomator] = {}
        self.thread: Optional[threading.Thread] = None
        self.thread_loop: Optional[asyncio.AbstractEventLoop] = None
        self.subscribers: List[WebSocket] = []
        self.stop_requested: bool = False
        self.target_stop_requested: set[str] = set()
        self.active_tasks: set[asyncio.Task] = set()
        self.target_states: Dict[str, dict] = {}
        self._init_target_states()

    def _run_key(self, platform: str) -> str:
        return run_key_for(self.info, platform)

    def _init_target_states(self) -> None:
        for t in build_platform_targets(self.info):
            p = t.platform
            if p in self.target_states:
                continue
            self.target_states[p] = {
                "platform": p,
                "status": "idle",
                "sent_today": storage.count_greeted_today(self._run_key(p)),
                "daily_limit": t.daily_limit,
                "last_msg": "",
                "has_login": has_login_session(platform_profile_key(p)),
            }

    def refresh_idle_counters(self) -> None:
        """空闲状态下同步今日计数和平台登录态（跨计划今日去重/新登录后能及时反映）。"""
        if self.thread and self.thread.is_alive():
            return
        self._init_target_states()
        for t in build_platform_targets(self.info):
            st = self.target_states.get(t.platform)
            if st:
                st["sent_today"] = storage.count_greeted_today(self._run_key(t.platform))
                st["daily_limit"] = t.daily_limit
                st["has_login"] = has_login_session(platform_profile_key(t.platform))
                if st["status"] not in ("queued", "running", "launching", "paused", "awaiting_login", "logged_in"):
                    st["status"] = "idle"
        self.info.has_login = self._all_targets_login()

    def _all_targets_login(self) -> bool:
        ts = [t for t in build_platform_targets(self.info) if t.enabled]
        if not ts:
            return False
        return all(has_login_session(platform_profile_key(t.platform)) for t in ts)

    def is_running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def to_dict(self) -> dict:
        d = self.info.model_dump()
        if not self.info.platforms or len(self.info.platforms) <= 1:
            d["sent_today"] = storage.count_greeted_today(run_key_for(self.info, self.info.platform))
            d["has_login"] = has_login_session(platform_profile_key(self.info.platform))
            d["sub_sent_today"] = [
                storage.count_greeted_today(self.info.id, sub_index=i)
                for i in range(len(self.info.sub_tasks))
            ]
            # 单平台也回填 target_states，前端卡片可以统一读平台状态
            ts = self.target_states.get(self.info.platform)
            if ts:
                ts["sent_today"] = d["sent_today"]
                ts["has_login"] = d["has_login"]
        else:
            d["sent_today"] = sum(
                storage.count_greeted_today(run_key_for(self.info, p))
                for p in {t.platform for t in self.info.platforms if t.enabled}
            )
            d["has_login"] = self._all_targets_login()
            d["sub_sent_today"] = [
                storage.count_greeted_today(run_key_for(self.info, t.platform), sub_index=i)
                for t in self.info.platforms if t.enabled for i in range(0)
            ]
            # 未在本次运行中的目标也实时刷新今日已投数
            for p, st in self.target_states.items():
                st["sent_today"] = storage.count_greeted_today(run_key_for(self.info, p))
                st["has_login"] = has_login_session(platform_profile_key(p))
        d["target_states"] = self.target_states
        d["running"] = self.is_running()
        return d


class TaskManager:
    def __init__(self) -> None:
        self._runtimes: Dict[str, TaskRuntime] = {}
        self._main_loop: Optional[asyncio.AbstractEventLoop] = None
        # 平台浏览器 profile 互斥占用：platform → (claim_id, 占用线程引用)
        self._claims_guard = threading.Lock()
        self._platform_claims: Dict[str, tuple[str, Optional[threading.Thread]]] = {}
        # 平台中心的独立登录会话（不属于任何投递计划）：platform → runtime
        self._account_runtimes: Dict[str, TaskRuntime] = {}

    async def init(self) -> None:
        self._main_loop = asyncio.get_running_loop()
        storage.init_db()
        self._migrate_legacy_profiles()
        for info in storage.list_tasks():
            self._runtimes[info.id] = TaskRuntime(info)

    def _migrate_legacy_profiles(self) -> None:
        """把老按任务保存的浏览器登录目录迁移到平台共享目录，老用户无需重新扫码。"""
        try:
            legacy_tasks = storage.list_tasks()
        except Exception:
            legacy_tasks = []
        for p in ALL_PLATFORM_KEYS:
            dst = PROFILES_DIR / platform_profile_key(p)
            marker = dst / ".login_ok"
            if marker.exists() or (dst.exists() and any(dst.iterdir())):
                continue
            # 找该平台最近一个带登录标记的老任务目录
            candidates = [
                PROFILES_DIR / t.id for t in legacy_tasks
                if t.platform == p and (PROFILES_DIR / t.id / ".login_ok").exists()
            ]
            if not candidates:
                continue
            src = candidates[0]
            try:
                shutil.move(str(src), str(dst))
            except Exception:
                try:
                    shutil.copytree(str(src), str(dst), dirs_exist_ok=True)
                except Exception:
                    pass

    # ---------------- CRUD ----------------
    def _build_targets_from_payload(self, payload: TaskCreate) -> tuple[List[PlatformTarget], str]:
        """把 payload 规整为 targets 列表并校验同平台不重复、子任务非空。"""
        if payload.platforms:
            seen = set()
            cleaned: List[PlatformTarget] = []
            for t in payload.platforms:
                key = normalize_platform(t.platform)
                if key in seen:
                    raise ValueError(f"同一平台「{PLATFORM_META[key]['label']}」在一个计划中只能配置一次，多个关键词请放到该平台的子任务里")
                seen.add(key)
                subs = list(t.sub_tasks)
                if t.enabled and not subs:
                    raise ValueError(f"已勾选平台「{PLATFORM_META[key]['label']}」至少需要一条关键词/城市条件")
                if not subs:
                    subs = [SubTask(filter=JobFilter(keyword="默认"), limit=t.daily_limit)]
                cleaned.append(t.model_copy(update={"platform": key, "sub_tasks": subs}))
            enabled = [t for t in cleaned if t.enabled]
            if not enabled:
                raise ValueError("请至少勾选一个启用平台")
            first_platform = enabled[0].platform
            return cleaned, first_platform

        # 老单平台任务兼容路径
        key = normalize_platform(payload.platform)
        sub_tasks = self._resolve_sub_tasks(payload)
        target = PlatformTarget(
            platform=key,
            enabled=True,
            daily_limit=payload.daily_limit,
            sub_tasks=sub_tasks,
            resume_name=(payload.resume_name or "").strip() or None,
            greet_image=payload.greet_image,
            greetings=list(payload.greetings or []),
            ai_config=payload.ai_config,
            interval_seconds=payload.interval_seconds,
        )
        return [target], key

    @staticmethod
    def _resolve_sub_tasks(payload: TaskCreate):
        sub_tasks = list(payload.sub_tasks)
        if not sub_tasks and payload.filter is not None:
            sub_tasks = [SubTask(filter=payload.filter, limit=payload.daily_limit)]
        if not sub_tasks:
            raise ValueError("sub_tasks 至少需要 1 条")
        return sub_tasks

    def _apply_payload_to_info(self, info: TaskInfo, payload: TaskCreate) -> None:
        targets, primary_platform = self._build_targets_from_payload(payload)
        enabled = [t for t in targets if t.enabled]
        info.platform = primary_platform  # type: ignore[assignment]
        info.name = payload.name
        info.platforms = targets
        info.exec_mode = payload.exec_mode
        info.sub_tasks = list(enabled[0].sub_tasks)
        info.filter = enabled[0].sub_tasks[0].filter
        info.greetings = payload.greetings
        info.interval_seconds = payload.interval_seconds
        # 多平台计划 daily_limit 存各平台目标总和，前端展示更直观
        info.daily_limit = (
            sum(t.daily_limit for t in enabled) if len(targets) > 1 else targets[0].daily_limit
        )
        info.click_delay_seconds = payload.click_delay_seconds
        info.ai_config = payload.ai_config
        info.greet_image = payload.greet_image
        info.resume_name = (payload.resume_name or "").strip() or None

    async def create(self, payload: TaskCreate) -> TaskInfo:
        info = TaskInfo(
            id=uuid.uuid4().hex[:12],
            platform="boss",
            name=payload.name,
            status="idle",
            sub_tasks=[SubTask(filter=JobFilter(keyword="占位"), limit=1)],  # 占位，随后覆盖
            greetings=payload.greetings,
            interval_seconds=payload.interval_seconds,
            daily_limit=payload.daily_limit,
            click_delay_seconds=payload.click_delay_seconds,
            created_at=datetime.now().isoformat(timespec="seconds"),
        )
        self._apply_payload_to_info(info, payload)
        storage.save_task(info)
        self._runtimes[info.id] = TaskRuntime(info)
        return info

    async def update(self, task_id: str, payload: TaskCreate) -> TaskInfo:
        rt = self._runtimes.get(task_id)
        if not rt:
            raise KeyError(task_id)
        if rt.is_running():
            await self.stop(task_id)
        self._apply_payload_to_info(rt.info, payload)
        rt.target_states = {}
        rt._init_target_states()
        storage.save_task(rt.info)
        return rt.info

    def list(self) -> List[dict]:
        out = []
        for rt in self._runtimes.values():
            rt.refresh_idle_counters()
            out.append(rt.to_dict())
        return out

    def get(self, task_id: str) -> Optional[TaskRuntime]:
        return self._runtimes.get(task_id)

    def get_run_keys(self, task_id: str) -> List[str]:
        rt = self._runtimes.get(task_id)
        if not rt:
            return [task_id]
        return list({run_key_for(rt.info, t.platform) for t in build_platform_targets(rt.info)})

    async def remove(self, task_id: str) -> None:
        await self.stop(task_id)
        # 注意：不删除平台共享浏览器 profile（其它计划还在用），只删任务存储
        clear_login_session(task_id)
        storage.delete_task(task_id)
        self._runtimes.pop(task_id, None)

    # ---------------- 控制 ----------------
    async def start(self, task_id: str, only_platform: Optional[str] = None) -> dict:
        """启动投递：only_platform 为空时按计划执行模式投递全部启用平台，否则只投指定平台。"""
        return await self._launch_worker(task_id, mode="run", only_platform=only_platform)

    async def start_login(self, task_id: str, platform: Optional[str] = None) -> dict:
        """仅登录模式：为指定平台（默认计划首个平台）打开登录浏览器。"""
        return await self._launch_worker(task_id, mode="login", only_platform=platform)

    # 目标平台处于活跃（运行中/排队/启动/暂停）状态的集合
    _ACTIVE_TARGET_STATUSES = ("queued", "launching", "awaiting_login", "running", "paused")

    async def _launch_worker(
        self, task_id: str, mode: str = "run", only_platform: Optional[str] = None,
    ) -> dict:
        rt = self._runtimes.get(task_id)
        if not rt:
            raise KeyError(task_id)
        if rt.is_running():
            if mode == "run" and only_platform is not None:
                return await self._start_target_in_running_plan(rt, only_platform)
            if mode == "run" and only_platform is None:
                # 补启动计划中尚未在运行/排队的启用平台（全部已在跑时幂等返回）
                all_targets = build_platform_targets(rt.info)
                missing = [
                    t for t in all_targets
                    if t.enabled and rt.target_states.get(t.platform, {}).get("status") not in self._ACTIVE_TARGET_STATUSES
                ]
                if not missing:
                    return rt.to_dict()
                if rt.info.exec_mode == "serial":
                    raise ValueError("顺序轮投进行中，请停止计划后再单独启动某个平台")
                self._spawn_extra_targets_on_loop(rt, missing)
                rt.info.status = "running"
                await self._broadcast(task_id, {
                    "type": "status", "task_id": task_id, "status": rt.info.status,
                    "payload": {"platforms": True}, "info": rt.to_dict(),
                })
                return rt.to_dict()
            raise ValueError("该计划当前有正在运行的平台，请先停止后再操作")

        all_targets = build_platform_targets(rt.info)
        if mode == "login":
            p_filter = only_platform or all_targets[0].platform
            selected = [t for t in all_targets if t.platform == normalize_platform(p_filter)][:1]
            if not selected:
                selected = [PlatformTarget(
                    platform=normalize_platform(p_filter), enabled=True,
                    daily_limit=50, sub_tasks=[SubTask(filter=JobFilter(keyword="登录"), limit=1)],
                )]
        else:
            selected = [
                t for t in all_targets
                if t.enabled and (only_platform is None or t.platform == normalize_platform(only_platform))
            ]
        if not selected:
            raise ValueError("没有可执行的启用平台")

        if mode == "run":
            # 保留当日真实投递计数（重启不清零，防止同一岗位重复打扰与超额）
            pass

        rt.stop_requested = False
        rt.target_stop_requested.clear()
        rt.active_tasks.clear()
        rt.automators = {}
        rt.automator = None
        for t in selected:
            p = t.platform
            rk = run_key_for(rt.info, p)
            rt.target_states[p] = {
                "platform": p,
                "status": "launching" if mode == "login" else "idle",
                "sent_today": storage.count_greeted_today(rk),
                "daily_limit": t.daily_limit,
                "last_msg": "",
                "has_login": has_login_session(platform_profile_key(p)),
            }

        rt.info.status = "launching" if mode == "login" else "idle"
        thread = threading.Thread(
            target=self._run_plan_in_thread,
            args=(rt, mode, selected, asyncio.get_running_loop()),
            name=f"task-{task_id}-{mode}",
            daemon=True,
        )
        rt.thread = thread
        thread.start()
        await self._broadcast(task_id, {
            "type": "status", "task_id": task_id, "status": rt.info.status,
            "payload": {}, "info": rt.to_dict(),
        })
        return rt.to_dict()

    # ---------------- 平台互斥 ----------------
    def _release_platform(self, platform: str, claim_id: str) -> None:
        with self._claims_guard:
            cur = self._platform_claims.get(platform)
            if cur and cur[0] == claim_id:
                self._platform_claims.pop(platform, None)

    async def _acquire_platform(
        self, platform: str, claim_id: str, owner_thread: threading.Thread,
        should_abort, logger,
    ) -> bool:
        """占用平台共享浏览器目录；被其他运行实例占用时排队等待（持有者线程退出自动回收）。"""
        announced = False
        label = PLATFORM_META.get(platform, {}).get("label", platform)
        while True:
            if should_abort():
                return False
            with self._claims_guard:
                cur = self._platform_claims.get(platform)
                if cur is None or cur[0] == claim_id:
                    self._platform_claims[platform] = (claim_id, owner_thread)
                    return True
                # 占用线程已退出但未来得及释放 → 自动回收
                holder_thread = cur[1]
                if holder_thread is not None and not holder_thread.is_alive():
                    self._platform_claims[platform] = (claim_id, owner_thread)
                    return True
            if not announced:
                await logger.log("WARN", f"平台「{label}」的浏览器正被其他任务占用，已自动排队，空闲后自动开始...")
                announced = True
            await asyncio.sleep(2)

    # ---------------- 计划协程编排 ----------------
    def _run_plan_in_thread(
        self, rt: TaskRuntime, mode: str, targets: List[PlatformTarget], main_loop: asyncio.AbstractEventLoop,
    ) -> None:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        rt.thread_loop = loop
        try:
            loop.run_until_complete(self._run_plan_co(rt, mode, targets, main_loop))
        except BaseException:
            pass
        finally:
            try:
                loop.close()
            except Exception:
                pass

    def _track_target_task(self, rt: TaskRuntime, coro) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        rt.active_tasks.add(task)
        task.add_done_callback(lambda _t: rt.active_tasks.discard(_t))
        return task

    async def _start_target_in_running_plan(self, rt: TaskRuntime, only_platform: str) -> dict:
        """计划线程仍在运行时，单独启动/重启某一个平台目标（并行模式支持）。"""
        p = normalize_platform(only_platform)
        if rt.info.exec_mode == "serial":
            raise ValueError("顺序轮投进行中，请停止计划后再单独启动某个平台")
        target = next(
            (t for t in build_platform_targets(rt.info) if t.platform == p and t.enabled), None,
        )
        if target is None:
            raise ValueError(f"计划中未找到启用的平台「{p}」配置")

        st = rt.target_states.get(p, {})
        # 已暂停的平台点「启本平台」直接恢复该平台
        if st.get("status") == "paused" and p in rt.automators and p not in rt.target_stop_requested:
            rt.automators[p].request_resume()
            st["status"] = "running"
            rt.info.status = "running"
            await self._broadcast(rt.info.id, {
                "type": "status", "task_id": rt.info.id, "status": rt.info.status,
                "payload": {"platform": p}, "info": rt.to_dict(),
            })
            return rt.to_dict()

        if st.get("status") in self._ACTIVE_TARGET_STATUSES and p not in rt.target_stop_requested:
            return rt.to_dict()

        self._spawn_extra_targets_on_loop(rt, [target])
        rt.target_states[p] = {
            "platform": p,
            "status": "queued",
            "sent_today": storage.count_greeted_today(run_key_for(rt.info, p)),
            "daily_limit": target.daily_limit,
            "last_msg": "准备启动...",
            "has_login": has_login_session(platform_profile_key(p)),
        }
        rt.info.status = "running"
        await self._broadcast(rt.info.id, {
            "type": "status", "task_id": rt.info.id, "status": rt.info.status,
            "payload": {"platform": p}, "info": rt.to_dict(),
        })
        return rt.to_dict()

    def _spawn_extra_targets_on_loop(self, rt: TaskRuntime, targets: List[PlatformTarget]) -> None:
        """从主循环线程把追加的平台目标任务投递到计划线程的 loop 上。"""
        loop = rt.thread_loop
        if loop is None or loop.is_closed():
            raise ValueError("计划运行线程未就绪，请稍后重试")

        def _create() -> None:
            for t in targets:
                rt.target_stop_requested.discard(t.platform)
                self._track_target_task(
                    rt, self._run_one_target(
                        rt, t, "run", self._main_loop, get_logger(rt.info.id),
                        group_size=max(2, len(rt.info.platforms or [])),
                    ),
                )

        loop.call_soon_threadsafe(_create)

    def _recompute_plan_status(self, rt: TaskRuntime) -> str:
        """根据各目标平台最新状态汇总整体计划状态（mode=run）。"""
        if rt.stop_requested:
            return "stopped"
        sts = [st.get("status") for st in rt.target_states.values()]
        if any(s in ("queued", "launching", "awaiting_login", "running") for s in sts):
            return "running"
        if any(s == "paused" for s in sts):
            return "paused"
        non_idle = [s for s in sts if s != "idle"]
        if non_idle and all(s == "error" for s in non_idle):
            return "error"
        if any(s in ("finished", "stopped", "logged_in") for s in non_idle):
            return "finished"
        return "idle"

    async def _run_one_target(
        self, rt: TaskRuntime, t: PlatformTarget, mode: str,
        main_loop: asyncio.AbstractEventLoop, plan_logger, group_size: int = 1,
    ) -> str:
        task_id = rt.info.id
        p = t.platform
        rk = run_key_for(rt.info, p) if mode == "run" else f"{task_id}_login_{p}"
        label = PLATFORM_META.get(p, {}).get("label", p)
        should_abort = (
            (lambda: rt.stop_requested or p in rt.target_stop_requested)
            if mode == "run" else (lambda: rt.stop_requested)
        )

        # 进入平台浏览器目录排队前先置 queued，便于前端区分「排队中」与「正在启动浏览器」
        await self._push_target_status(
            rt, main_loop, p, p, "queued",
            {"msg": f"{label} 等待浏览器资源...", "has_login": has_login_session(platform_profile_key(p))},
        )
        if should_abort():
            await self._push_target_status(rt, main_loop, p, p, "stopped", {"msg": "已停止"})
            return "stopped"

        claim_id = f"{rk}:{uuid.uuid4().hex[:8]}"
        acquired = await self._acquire_platform(
            p, claim_id, threading.current_thread(), should_abort, plan_logger,
        )
        if not acquired or should_abort():
            if acquired:
                self._release_platform(p, claim_id)
            await self._push_target_status(rt, main_loop, p, p, "stopped", {"msg": "已停止"})
            return "stopped"

        await self._push_target_status(
            rt, main_loop, p, p, "launching",
            {"msg": f"{label} 正在启动浏览器..."},
        )

        auto = self._build_automator_for_target(rt, t, rk, plan_logger, main_loop, p, task_id)
        rt.automators[p] = auto
        rt.automator = auto
        try:
            if mode == "login":
                await auto.run_login_only()
            else:
                await auto.run()
        except asyncio.CancelledError:
            await self._push_target_status(rt, main_loop, p, p, "stopped", {"msg": "已停止"})
        except Exception as e:
            rt.target_states[p]["last_msg"] = str(e)[:160]
            await self._push_target_status(rt, main_loop, p, p, "error", {"msg": str(e)[:200]})
        finally:
            self._release_platform(p, claim_id)
            # 关键：平台协程结束后清理句柄，否则后续「启本平台」会误判该平台仍在运行
            rt.automators.pop(p, None)
            if rt.automator is auto:
                rt.automator = next(iter(rt.automators.values()), None)
            cur_status = rt.target_states.get(p, {}).get("status")
            if cur_status in ("queued", "running", "launching", "awaiting_login", "logged_in", "paused"):
                stopped_flag = (rt.stop_requested or p in rt.target_stop_requested) if mode == "run" else rt.stop_requested
                end_status = "stopped" if stopped_flag else ("logged_in" if mode == "login" else "finished")
                rt.target_states[p]["status"] = end_status
            if mode == "run":
                rt.info.status = self._recompute_plan_status(rt)  # type: ignore[assignment]
                rt.info.has_login = rt._all_targets_login()
                await self._push_target_status(
                    rt, main_loop, p, p, rt.target_states[p].get("status", "finished"),
                    {"msg": rt.target_states.get(p, {}).get("last_msg") or "本轮结束"},
                )
        return str(rt.target_states.get(p, {}).get("status", "finished"))

    async def _run_plan_co(
        self, rt: TaskRuntime, mode: str, targets: List[PlatformTarget], main_loop: asyncio.AbstractEventLoop,
    ) -> None:
        task_id = rt.info.id
        plan_logger = get_logger(task_id)

        try:
            if mode == "login":
                for t in targets[:1]:
                    await self._run_one_target(rt, t, mode, main_loop, plan_logger, group_size=1)
            elif rt.info.exec_mode == "serial":
                # 按顺序轮投：每个平台依次跑完
                for t in targets:
                    if rt.stop_requested:
                        break
                    await self._run_one_target(rt, t, mode, main_loop, plan_logger, group_size=len(targets))
            else:
                tasks = [
                    self._track_target_task(rt, self._run_one_target(rt, t, mode, main_loop, plan_logger, group_size=len(targets)))
                    for t in targets
                ]
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            # 先让线程上已排队的追加任务回调落地，再等待所有追加目标跑完，避免提前关闭 loop
            await asyncio.sleep(0.05)
            for _ in range(5):
                pending = [t for t in list(rt.active_tasks) if not t.done()]
                if not pending:
                    break
                await asyncio.gather(*pending, return_exceptions=True)

            # 汇总整体计划状态
            if mode == "login":
                ok_login = any(rt.target_states.get(t.platform, {}).get("status") == "logged_in" for t in targets[:1])
                final_status = "logged_in" if ok_login else "idle"
            else:
                final_status = self._recompute_plan_status(rt)
            rt.info.status = final_status  # type: ignore[assignment]
            rt.info.has_login = rt._all_targets_login()
            rt.automator = None
            rt.automators = {}
            await self._call_in_main_loop(main_loop, self._broadcast(task_id, {
                "type": "status", "task_id": task_id, "status": final_status,
                "payload": {"platforms": True}, "info": rt.to_dict(),
            }))

    def _build_automator_for_target(
        self, rt: TaskRuntime, t: PlatformTarget, rk: str, logger, main_loop, p: str, task_id: str,
    ) -> BasePlatformAutomator:
        cls = resolve_automator(p)

        async def on_log(entry: dict) -> None:
            entry2 = dict(entry)
            entry2["platform"] = p
            await self._call_in_main_loop(main_loop, self._broadcast(task_id, {
                "type": "log", "task_id": task_id, "entry": entry2,
            }))

        async def on_status(status: str, payload: dict) -> None:
            await self._push_target_status(rt, main_loop, p, t.platform, status, payload or {})

        subs = t.sub_tasks or [SubTask(filter=JobFilter(keyword="平台登录"), limit=1)]
        greetings = list(t.greetings or rt.info.greetings or [])
        if not greetings:
            greetings = ["您好，我对贵公司的职位很感兴趣，期待与您进一步沟通！"]
        # AI 配置与图片简历只对 BOSS 生效，避免非 BOSS 目标继承计划级 BOSS AI 配置
        ai_config: Optional[AIConfig] = (
            (t.ai_config if t.ai_config is not None else rt.info.ai_config) if p == "boss" else None
        )
        greet_image = t.greet_image if t.greet_image is not None else (
            rt.info.greet_image if p == "boss" else None
        )
        return cls(
            task_id=rk,
            name=f"{rt.info.name}·{PLATFORM_META.get(p, {}).get('short_label', p)}" if len(rt.info.platforms or []) > 1 else rt.info.name,
            sub_tasks=subs,
            greetings=greetings,
            interval_seconds=t.interval_seconds or rt.info.interval_seconds,
            daily_limit=t.daily_limit,
            click_delay_seconds=rt.info.click_delay_seconds,
            ai_config=ai_config,
            greet_image=greet_image,
            resume_name=t.resume_name,
            logger=logger,
            on_log=on_log,
            on_status=on_status,
            profile_key=platform_profile_key(p),
        )

    async def _push_target_status(
        self, rt: TaskRuntime, main_loop, key: str, platform: str, status: str, payload: dict,
    ) -> None:
        st = rt.target_states.get(key)
        if st is None:
            st = {"platform": platform, "daily_limit": rt.info.daily_limit}
            rt.target_states[key] = st
        st["status"] = status
        if "sent_today" in payload and payload["sent_today"] is not None:
            st["sent_today"] = payload["sent_today"]
        else:
            st["sent_today"] = storage.count_greeted_today(run_key_for(rt.info, platform))
        if "msg" in payload and payload["msg"] is not None:
            st["last_msg"] = payload["msg"]
            if len(rt.automators) <= 1 or status in ("error", "finished", "awaiting_login"):
                rt.info.last_msg = f"[{PLATFORM_META.get(platform, {}).get('short_label', platform)}] {payload['msg']}" if len(rt.info.platforms or []) > 1 else payload["msg"]
        if status in ("logged_in", "running"):
            st["has_login"] = True
        elif status == "idle":
            st["has_login"] = has_login_session(platform_profile_key(platform))

        if status in ("running", "launching", "awaiting_login") and rt.info.status != "running":
            rt.info.status = "running"  # type: ignore[assignment]
        elif status == "paused" and not any(
            s.get("status") in ("queued", "running", "launching", "awaiting_login") for s in rt.target_states.values()
        ):
            rt.info.status = "paused"  # type: ignore[assignment]

        await self._call_in_main_loop(main_loop, self._broadcast(rt.info.id, {
            "type": "status", "task_id": rt.info.id, "status": rt.info.status,
            "payload": {**payload, "platform": platform, "target_status": status},
            "info": rt.to_dict(),
        }))

    async def pause(self, task_id: str) -> None:
        rt = self._runtimes.get(task_id)
        if not rt:
            return
        for auto in list(rt.automators.values()):
            auto.request_pause()
        if rt.automator:
            rt.automator.request_pause()
        rt.info.status = "paused"
        for st in rt.target_states.values():
            if st.get("status") in ("running", "launching"):
                st["status"] = "paused"
        await self._broadcast(task_id, {
            "type": "status", "task_id": task_id, "status": "paused",
            "payload": {}, "info": rt.to_dict(),
        })

    async def resume(self, task_id: str) -> None:
        rt = self._runtimes.get(task_id)
        if not rt:
            return
        for auto in list(rt.automators.values()):
            auto.request_resume()
        if rt.automator:
            rt.automator.request_resume()
        rt.info.status = "running"
        for st in rt.target_states.values():
            if st.get("status") == "paused":
                st["status"] = "running"
        await self._broadcast(task_id, {
            "type": "status", "task_id": task_id, "status": "running",
            "payload": {}, "info": rt.to_dict(),
        })

    async def stop(self, task_id: str) -> None:
        rt = self._runtimes.get(task_id)
        if not rt:
            return
        rt.stop_requested = True
        for auto in list(rt.automators.values()):
            auto.request_stop()
        if rt.automator:
            rt.automator.request_stop()
        if rt.thread and rt.thread.is_alive():
            await asyncio.to_thread(rt.thread.join, 20)
        rt.info.status = "stopped"
        for st in rt.target_states.values():
            if st.get("status") in ("running", "launching", "paused", "awaiting_login"):
                st["status"] = "stopped"
        await self._broadcast(task_id, {
            "type": "status", "task_id": task_id, "status": "stopped",
            "payload": {}, "info": rt.to_dict(),
        })

    async def stop_platform(self, task_id: str, platform: str) -> None:
        """只停止多平台计划中的某一个平台，其余平台继续运行；不影响后续再次单独启动该平台。"""
        rt = self._runtimes.get(task_id)
        if not rt:
            raise KeyError(task_id)
        p = normalize_platform(platform)
        rt.target_stop_requested.add(p)
        auto = rt.automators.get(p)
        if auto:
            auto.request_stop()
        if rt.target_states.get(p) and rt.target_states[p].get("status") in self._ACTIVE_TARGET_STATUSES:
            rt.target_states[p].update(status="stopped", last_msg="手动停止该平台")
        rt.info.status = self._recompute_plan_status(rt)  # type: ignore[assignment]
        rt.info.has_login = rt._all_targets_login()
        await self._broadcast(task_id, {
            "type": "status", "task_id": task_id, "status": rt.info.status,
            "payload": {"platform": p, "target_status": "stopped"},
            "info": rt.to_dict(),
        })

    # ---------------- 简历目录（兼容任务接口） ----------------
    async def fetch_resumes(self, task_id: str, platform: Optional[str] = None) -> dict:
        rt = self._runtimes.get(task_id)
        if not rt:
            raise KeyError(task_id)
        p = normalize_platform(platform or rt.info.platform)
        return await self.fetch_platform_resumes(p, force=True)

    # ---------------- 平台账号中心 ----------------
    def platform_status(self, platform: str) -> dict:
        p = normalize_platform(platform)
        pk = platform_profile_key(p)
        from . import resume_catalog
        cache = resume_catalog.load_cache(p, pk)
        sess = self._account_runtimes.get(p)
        login_running = bool(sess and sess.is_running())
        login_state = None
        if sess and sess.target_states.get(p):
            login_state = sess.target_states[p]
        running_plans = []
        for rt in self._runtimes.values():
            if rt.is_running() and p in rt.automators:
                st = rt.target_states.get(p, {})
                if st.get("status") in ("running", "launching", "paused", "awaiting_login"):
                    running_plans.append({"task_id": rt.info.id, "name": rt.info.name, "status": st.get("status")})
        return {
            "platform": p,
            "meta": PLATFORM_META.get(p, {}),
            "has_login": has_login_session(pk),
            "login_running": login_running,
            "login_state": login_state,
            "running_plans": running_plans,
            "resumes": cache.get("items") or [],
            "fetched_at": cache.get("fetched_at"),
            "hint": cache.get("hint"),
        }

    def start_platform_login(self, platform: str) -> dict:
        p = normalize_platform(platform)
        existing = self._account_runtimes.get(p)
        if existing and existing.is_running():
            return {"ok": True, "already_running": True, "status": self.platform_status(p)}
        info = TaskInfo(
            id=f"acct_{p}",
            platform=p,  # type: ignore[arg-type]
            name=f"{PLATFORM_META[p]['label']}平台登录",
            status="idle",
            sub_tasks=[SubTask(filter=JobFilter(keyword="平台登录"), limit=1)],
            greetings=["您好，我对这个岗位很感兴趣"],
            interval_seconds=5,
            daily_limit=1,
            created_at=datetime.now().isoformat(timespec="seconds"),
        )
        rt = TaskRuntime(info)
        t = PlatformTarget(platform=p, enabled=True, daily_limit=50, sub_tasks=info.sub_tasks)
        rt.target_states[p] = {
            "platform": p, "status": "queued", "sent_today": 0,
            "daily_limit": t.daily_limit,
            "last_msg": "正在准备登录窗口（若浏览器被占用将自动排队）...",
            "has_login": has_login_session(platform_profile_key(p)),
        }
        self._account_runtimes[p] = rt
        main_loop = self._main_loop

        thread = threading.Thread(
            target=self._run_account_login_thread, args=(rt, t, main_loop), daemon=True,
            name=f"platform-login-{p}",
        )
        rt.thread = thread
        thread.start()
        return {"ok": True, "status": self.platform_status(p)}

    def _run_account_login_thread(self, rt: TaskRuntime, t: PlatformTarget, main_loop) -> None:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        rt.thread_loop = loop
        try:
            loop.run_until_complete(self._account_login_co(rt, t))
        except Exception:
            pass
        finally:
            try:
                loop.close()
            except Exception:
                pass

    async def _account_login_co(self, rt: TaskRuntime, t: PlatformTarget) -> None:
        p = t.platform
        claim_id = f"acct_{p}:{uuid.uuid4().hex[:8]}"
        logger = get_logger(f"account_{p}")
        owner_thread = threading.current_thread()
        rt.target_states[p] = {
            "platform": p, "status": "queued", "sent_today": 0,
            "daily_limit": t.daily_limit,
            "last_msg": "登录窗口排队等待该平台浏览器空闲...",
            "has_login": has_login_session(platform_profile_key(p)),
        }
        acquired = await self._acquire_platform(p, claim_id, owner_thread, lambda: rt.stop_requested, logger)
        if not acquired or rt.stop_requested:
            if acquired:
                self._release_platform(p, claim_id)
            rt.target_states[p].update(status="stopped", last_msg="已取消登录")
            return
        rt.target_states[p].update(status="launching", last_msg="正在打开登录浏览器窗口...")

        async def on_log(entry: dict) -> None:
            return None

        async def on_status(status: str, payload: dict) -> None:
            rt.target_states[p]["status"] = status
            if payload.get("msg"):
                rt.target_states[p]["last_msg"] = payload["msg"]
            if status in ("logged_in", "running"):
                rt.target_states[p]["has_login"] = True

        cls = resolve_automator(p)
        auto = cls(
            task_id=f"acct_{p}",
            name=f"{PLATFORM_META[p]['label']}平台登录",
            sub_tasks=t.sub_tasks,
            greetings=["您好"],
            interval_seconds=5,
            daily_limit=50,
            click_delay_seconds=3,
            ai_config=None,
            logger=logger,
            on_log=on_log,
            on_status=on_status,
            profile_key=platform_profile_key(p),
        )
        rt.automator = auto
        rt.automators[p] = auto
        try:
            await auto.run_login_only()
            st = rt.target_states[p]
            if st.get("status") in ("running", "launching", "awaiting_login"):
                st["status"] = "logged_in"
        except Exception as e:
            rt.target_states[p]["status"] = "error"
            rt.target_states[p]["last_msg"] = str(e)[:150]
        finally:
            self._release_platform(p, claim_id)
            rt.automator = None
            rt.automators = {}

    async def logout_platform(self, platform: str) -> dict:
        p = normalize_platform(platform)
        # 检查是否有正在使用该平台浏览器的计划或登录会话
        sess = self._account_runtimes.get(p)
        if sess and sess.is_running():
            sess.stop_requested = True
            if sess.automator:
                sess.automator.request_stop()
            if sess.thread:
                await asyncio.to_thread(sess.thread.join, 8)
        for rt in self._runtimes.values():
            if rt.is_running() and p in rt.automators:
                return {"ok": False, "msg": f"该平台正在执行投递计划「{rt.info.name}」，请先停止该计划后再退出登录"}
        with self._claims_guard:
            self._platform_claims.pop(p, None)
        clear_profile(platform_profile_key(p))
        from . import resume_catalog
        resume_catalog.clear_cache(p, platform_profile_key(p))
        return {"ok": True, "status": self.platform_status(p)}

    async def fetch_platform_resumes(self, platform: str, force: bool = True) -> dict:
        from . import resume_catalog
        p = normalize_platform(platform)
        pk = platform_profile_key(p)
        if not PLATFORM_META.get(p, {}).get("supports_resume_select"):
            cached = resume_catalog.load_cache(p, pk)
            if not cached.get("hint"):
                cached["hint"] = "BOSS直聘走账号默认在线简历投递，图片简历在计划里单独配置"
            return cached
        cached = resume_catalog.load_cache(p, pk)
        if cached.get("items") and not force:
            return cached

        # 1) 若平台中心登录会话或某个运行中的计划浏览器还开着，优先借用现有浏览器（避免 profile 占用冲突）
        candidates: List[tuple[BasePlatformAutomator, asyncio.AbstractEventLoop]] = []
        sess = self._account_runtimes.get(p)
        if sess and sess.automator and sess.is_running() and sess.thread_loop:
            candidates.append((sess.automator, sess.thread_loop))
        for rt in self._runtimes.values():
            auto = rt.automators.get(p)
            if auto and rt.thread_loop and rt.is_running() and getattr(auto, "_ctx", None) is not None:
                candidates.append((auto, rt.thread_loop))
        for auto, loop in candidates:
            try:
                fut = asyncio.run_coroutine_threadsafe(auto.fetch_resumes(), loop)
                return await asyncio.wait_for(asyncio.wrap_future(fut), timeout=90)
            except Exception as e:
                cached["hint"] = f"浏览器内抓取失败：{str(e)[:100]}"
                return cached

        if not has_login_session(pk):
            return {
                "items": cached.get("items") or [], "fetched_at": cached.get("fetched_at"),
                "source": cached.get("source"),
                "hint": "尚未登录该平台，请先点击「登录账号」扫码登录后再同步简历",
            }
        try:
            res = await asyncio.to_thread(resume_catalog.fetch_via_profile_sync, pk, p)
        except resume_catalog.ProfileBusy as e:
            return {
                "items": cached.get("items") or [], "fetched_at": cached.get("fetched_at"),
                "hint": f"浏览器被占用：{e}，可先关闭相关窗口后重试",
            }
        items = res.get("items") or []
        if res.get("needLogin"):
            hint = "登录态已失效，请点击「退出/重新登录」重新扫码后再同步简历"
        elif res.get("wrongPage"):
            hint = f"没能打开简历页（当前 {res.get('url')}），请稍后重试"
        elif items:
            hint = None
        else:
            hint = "未解析到简历名称，可在计划中填默认简历（留空）正常投递"
        return resume_catalog.save_cache(p, pk, items, "headless", hint)

    # ---------------- WebSocket ----------------
    def subscribe(self, task_id: str, ws: WebSocket) -> None:
        rt = self._runtimes.get(task_id)
        if rt:
            rt.subscribers.append(ws)

    def unsubscribe(self, task_id: str, ws: WebSocket) -> None:
        rt = self._runtimes.get(task_id)
        if rt and ws in rt.subscribers:
            rt.subscribers.remove(ws)

    async def _broadcast(self, task_id: str, message: dict) -> None:
        rt = self._runtimes.get(task_id)
        if not rt:
            return
        dead: List[WebSocket] = []
        for ws in rt.subscribers:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.unsubscribe(task_id, ws)

    @staticmethod
    async def _call_in_main_loop(main_loop: Optional[asyncio.AbstractEventLoop], coro) -> None:
        if main_loop is None or main_loop.is_closed():
            # 主循环不可用时必须显式关闭协程，否则触发 "coroutine was never awaited" 警告
            coro.close()
            return
        future = asyncio.run_coroutine_threadsafe(coro, main_loop)
        await asyncio.wrap_future(future)


manager = TaskManager()
