"""BOSS 招聘助手任务 / 登录 / 批量动作的生命周期与并发互斥管理。

线程模型与现有投递端 TaskManager 对齐：
- 每个运行实例在独立守护线程 + Windows ProactorEventLoop 中运行 patchright 浏览器；
- 招聘者账号共享同一个 profile（boss_recruiter），因此同一时刻只允许一个浏览器实例持有该目录：
  - 任务运行中 → 不允许另开任务/批量触达/同步职位（明确报错告知当前占用者）；
  - 登录会话中 → 不允许并发开任务，防止 Chrome user_data_dir 独占锁冲突；
- 停止/暂停通过 loop.call_soon_threadsafe 投递回对应线程的事件循环，跨线程安全。
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import sys
import threading
import uuid
from typing import Any, Optional

from ...core.logger import get_logger
from ...schemas.recruit import RecruitTaskCreate
from . import boss_hr_actions as actions
from . import recruit_store as store
from .boss_hr_automator import HR_PROFILE_KEY, BossHrAutomator, merge_synced_jobs_into_store
from ..platforms.base import clear_login_session, clear_profile, has_login_session

_ACTIVE_DB_STATUSES = ("running", "launching", "awaiting_login", "paused")


class RecruitManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._claim: Optional[dict] = None  # {owner_id, kind, label, thread, loop, auto, stop}
        self._tasks: dict[str, dict] = {}
        self._batches: dict[str, dict] = {}
        self._login: dict[str, Any] = {"status": "idle", "msg": "", "last_success_at": ""}

    # ── 基础线程/认领工具 ─────────────────────────────────────────────────────

    def _acquire_claim(self, owner_id: str, kind: str, label: str) -> None:
        with self._lock:
            cur = self._claim
            if cur is not None:
                t: Optional[threading.Thread] = cur.get("thread")
                if t is None or t.is_alive():
                    if cur.get("owner_id") == owner_id:
                        raise ValueError(f"「{cur.get('label')}」已在运行中，无需重复启动")
                    raise ValueError(f"招聘者浏览器正被「{cur.get('label')}」占用。同一时间只能运行一个招聘者浏览器实例，请先停止它或等它完成。")
            self._claim = {"owner_id": owner_id, "kind": kind, "label": label, "thread": None, "loop": None, "auto": None}

    def _release_claim(self, owner_id: str) -> None:
        with self._lock:
            if self._claim and self._claim.get("owner_id") == owner_id:
                self._claim = None

    def _spawn_proactor_thread(self, target_coro_factory, name: str) -> threading.Thread:
        """启动一个独立线程并为其创建 Proactor 事件循环执行协程工厂。"""
        def _target() -> None:
            if sys.platform == "win32":
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            with self._lock:
                if self._claim is not None:
                    self._claim["loop"] = loop
            try:
                loop.run_until_complete(target_coro_factory(loop))
            except BaseException:
                pass
            finally:
                try:
                    pending = asyncio.all_tasks(loop)
                    for t in pending:
                        t.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    loop.close()
                except Exception:
                    pass

        thread = threading.Thread(target=_target, name=name, daemon=True)
        with self._lock:
            if self._claim is not None:
                self._claim["thread"] = thread
        thread.start()
        return thread

    def _control_call(self, entry: dict, method_name: str) -> bool:
        auto = entry.get("auto")
        loop: Optional[asyncio.AbstractEventLoop] = entry.get("loop")
        t: Optional[threading.Thread] = entry.get("thread")
        if not auto or not loop or not t or not t.is_alive() or loop.is_closed():
            return False
        fn = getattr(auto, method_name, None)
        if not fn:
            return False
        try:
            loop.call_soon_threadsafe(fn)
            return True
        except Exception:
            return False

    # ── 筛选任务 CRUD 控制 ────────────────────────────────────────────────────

    def list_tasks_merged(self, limit: int = 50) -> list[dict]:
        rows = store.list_tasks(limit=limit)
        for r in rows:
            t = self._tasks.get(r["id"])
            r["is_running"] = bool(t and t.get("thread") and t["thread"].is_alive())
        return rows

    def get_task_detail(self, task_id: str) -> Optional[dict]:
        r = store.get_task(task_id)
        if not r:
            return None
        t = self._tasks.get(task_id)
        r["is_running"] = bool(t and t.get("thread") and t["thread"].is_alive())
        return r

    def get_task_logs(self, task_id: str, n: int = 200) -> list[dict]:
        return get_logger(f"hr_{task_id}").tail(max(1, min(500, int(n))))

    async def start_task(self, task_id: str, confirm_auto_greet: bool = False) -> dict:
        row = store.get_task(task_id)
        if not row:
            raise ValueError("招聘任务不存在")
        with self._lock:
            cur_t = self._tasks.get(task_id)
            if cur_t and cur_t.get("thread") and cur_t["thread"].is_alive():
                return self.get_task_detail(task_id) or row

        cfg_raw = dict(row.get("config") or {})
        cfg = RecruitTaskCreate(**{k: v for k, v in cfg_raw.items() if k in RecruitTaskCreate.model_fields})
        if cfg.exec_mode == "auto_greet":
            if not confirm_auto_greet:
                raise ValueError("启动自动打招呼模式需显式确认（confirm_auto_greet=True）：系统只会对粗筛 pass 且达分数线的候选人触达，不会自动处理 review 候选人。")
            latch = actions.read_stop_latch()
            if latch.get("open"):
                raise ValueError(f"停止闩锁处于打开状态（{latch.get('reason', '')}），禁止启动自动打招呼。请先在 BOSS 核实并清除停止开关。")

        job = store.get_job(cfg.job_ref)
        if not job:
            raise ValueError("关联的职位档案不存在，请先创建或同步职位")

        self._acquire_claim(task_id, "task", f"筛选任务「{row.get('name') or task_id}」")
        loop_ready = threading.Event()

        async def _on_log(entry: dict) -> None:
            # entry 已由 Base._log 写入 get_logger(f"hr_{task_id}")，此处无需重复写文件
            return None

        async def _on_status(status: str, payload: dict) -> None:
            msg = str(payload.get("msg") or "")
            if status in ("launching", "running"):
                store.update_task(task_id, status="running", last_msg=msg or "正在运行")
            elif status == "awaiting_login":
                store.update_task(task_id, status="awaiting_login", last_msg="请在弹出的招聘者浏览器中扫码登录 BOSS 企业招聘账号")
            elif status == "error":
                latch = actions.read_stop_latch()
                if latch.get("open"):
                    store.update_task(task_id, status="breaker", last_msg=msg or latch.get("reason", "触发平台风控"), breaker_reason=latch.get("reason", ""))
                else:
                    store.update_task(task_id, status="error", last_msg=msg or "任务异常终止")

        auto = BossHrAutomator(
            task_id=task_id,
            name=row.get("name") or job.get("name") or "招聘筛选",
            job=job,
            cfg=cfg,
            on_log=_on_log,
            on_status=_on_status,
            mode="task",
        )
        store.update_task(task_id, status="running", last_msg="正在启动招聘者浏览器…", breaker_reason="")
        entry: dict[str, Any] = {"thread": None, "loop": None, "auto": auto}
        self._tasks[task_id] = entry

        async def _run(loop: asyncio.AbstractEventLoop) -> None:
            with self._lock:
                if self._claim and self._claim.get("owner_id") == task_id:
                    self._claim["loop"] = loop
                    self._claim["auto"] = auto
            entry["loop"] = loop
            loop_ready.set()
            try:
                await auto.run()
            except asyncio.CancelledError:
                pass
            except Exception as e:
                store.update_task(task_id, status="error", last_msg=f"运行异常：{str(e)[:200]}")
            finally:
                cur_row = store.get_task(task_id)
                cur_status = (cur_row or {}).get("status")
                if cur_status in _ACTIVE_DB_STATUSES:
                    if auto._stop_event.is_set():
                        store.update_task(task_id, status="stopped", last_msg="任务已停止")
                    elif auto.final_state == "breaker":
                        store.update_task(task_id, status="breaker", last_msg=auto.breaker_reason, breaker_reason=auto.breaker_reason)
                    elif auto.final_state in ("stopped", "completed"):
                        store.update_task(task_id, status=auto.final_state, last_msg=cur_row.get("last_msg") or ("已完成" if auto.final_state == "completed" else "已停止"))
                    else:
                        store.update_task(task_id, status="completed", last_msg="任务流程结束")
                self._release_claim(task_id)

        t = self._spawn_proactor_thread(_run, f"hr-task-{task_id}")
        entry["thread"] = t
        with self._lock:
            if self._claim and self._claim.get("owner_id") == task_id:
                self._claim["thread"] = t
                self._claim["auto"] = auto
        return self.get_task_detail(task_id) or row

    async def control_task(self, task_id: str, action: str) -> dict:
        row = store.get_task(task_id)
        if not row:
            raise ValueError("招聘任务不存在")
        entry = self._tasks.get(task_id) or {}
        if action == "pause":
            if self._control_call(entry, "request_pause"):
                store.update_task(task_id, status="paused", last_msg="正在暂停任务…")
        elif action == "resume":
            if self._control_call(entry, "request_resume"):
                store.update_task(task_id, status="running", last_msg="已恢复任务执行")
        elif action == "stop":
            self._control_call(entry, "request_stop")
            cur_status = (store.get_task(task_id) or {}).get("status")
            if cur_status not in ("running", "launching", "awaiting_login", "paused"):
                pass
            else:
                store.update_task(task_id, status="stopped", last_msg="已发送停止指令，浏览器即将关闭")
                # 若线程迟迟未退出（如卡在长 sleep 内），5 秒后再同步一次状态（不强制杀 Chrome 子进程）
        else:
            raise ValueError(f"不支持的任务控制操作：{action}")
        return self.get_task_detail(task_id) or row

    # ── 企业招聘者登录会话 ────────────────────────────────────────────────────

    def login_status(self) -> dict:
        cur = self._claim
        owner_label = cur.get("label") if cur and cur.get("thread") and cur["thread"].is_alive() else ""
        return {
            "has_login_session": has_login_session(HR_PROFILE_KEY),
            "session_state": self._login.get("status", "idle"),
            "message": self._login.get("msg", ""),
            "last_success_at": self._login.get("last_success_at", ""),
            "browser_busy_by": owner_label or "",
            "latch": actions.read_stop_latch(),
        }

    async def start_login(self) -> dict:
        with self._lock:
            if self._login.get("status") in ("launching", "awaiting_login"):
                t = self._login.get("thread")
                if t and t.is_alive():
                    return self.login_status()
        self._acquire_claim("recruiter_login", "login", "企业招聘账号扫码登录")
        loop_ready = threading.Event()
        state_box: dict[str, Any] = {"auto": None, "thread": None, "loop": None}
        self._login.update({"status": "launching", "msg": "正在打开企业招聘登录页…", "thread": None, "auto": None})

        async def _on_status(status: str, payload: dict) -> None:
            msg = str(payload.get("msg") or "")
            if status == "awaiting_login":
                self._login.update({"status": "awaiting_login", "msg": "浏览器已打开，请使用 BOSS 直聘企业版 App 扫码（或切换账号密码登录）。未登录超过 10 分钟会自动超时。"})
            elif status == "logged_in":
                from .recruit_store import now_iso
                self._login.update({"status": "logged_in", "msg": "企业招聘者登录成功！Cookie 已保存，可以开始同步职位与筛选。", "last_success_at": now_iso()})
            elif status == "error":
                self._login.update({"status": "error", "msg": f"登录失败或超时：{msg}"})
            elif status == "launching":
                self._login.update({"status": "launching", "msg": msg or "正在启动浏览器…"})

        auto = BossHrAutomator(
            task_id="recruiter_login",
            name="企业招聘登录",
            cfg=RecruitTaskCreate(job_ref="login"),
            on_status=_on_status,
            mode="login",
        )

        async def _run(loop: asyncio.AbstractEventLoop) -> None:
            state_box["loop"] = loop
            loop_ready.set()
            try:
                await auto.run_login_only()
            except Exception as e:
                self._login.update({"status": "error", "msg": f"登录异常：{str(e)[:200]}"})
            finally:
                self._release_claim("recruiter_login")

        t = self._spawn_proactor_thread(_run, "hr-recruiter-login")
        state_box["thread"] = t
        self._login["thread"] = t
        self._login["auto"] = auto
        with self._lock:
            if self._claim and self._claim.get("owner_id") == "recruiter_login":
                self._claim["thread"] = t
                self._claim["auto"] = auto
        return self.login_status()

    async def stop_login(self) -> dict:
        auto = self._login.get("auto")
        loop = None
        if self._claim and self._claim.get("kind") == "login":
            loop = self._claim.get("loop")
            auto = self._claim.get("auto") or auto
        if auto is not None:
            if loop is not None and not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(auto.request_stop)
                except Exception:
                    auto.request_stop()
            else:
                auto.request_stop()
        self._login.update({"status": "closed", "msg": "登录浏览器已关闭（如已扫码成功，登录态已保存）"})
        self._release_claim("recruiter_login")
        return self.login_status()

    async def logout(self) -> dict:
        # 若仍有运行实例占用 profile，先拒绝登出（避免删目录与运行中的 Chrome 冲突）
        with self._lock:
            cur = self._claim
            if cur and cur.get("thread") and cur["thread"].is_alive():
                raise ValueError(f"招聘者浏览器正被「{cur.get('label')}」占用，请先停止后再退出登录")
        clear_login_session(HR_PROFILE_KEY)
        clear_profile(HR_PROFILE_KEY)
        self._login = {"status": "idle", "msg": "已退出企业招聘账号登录并清理独立浏览器目录", "last_success_at": ""}
        return self.login_status()

    # ── 同步 BOSS 在招职位（需要浏览器会话，等待完成后返回结果） ──────────────────

    async def sync_jobs(self, timeout: float = 95.0) -> dict:
        self._acquire_claim(f"sync_{uuid.uuid4().hex[:6]}", "sync", "同步 BOSS 在招职位")
        owner_id = self._claim["owner_id"] if self._claim else ""
        future: concurrent.futures.Future = concurrent.futures.Future()
        auto = BossHrAutomator(
            task_id=f"sync_{uuid.uuid4().hex[:6]}",
            name="同步在招职位",
            cfg=RecruitTaskCreate(job_ref="sync"),
            mode="sync_jobs",
        )

        async def _run(loop: asyncio.AbstractEventLoop) -> None:
            try:
                await auto.run()
                if auto._stop_event.is_set():
                    fut_res = {"ok": False, "message": "同步已取消"}
                elif auto.synced_jobs:
                    merged = merge_synced_jobs_into_store(auto.synced_jobs)
                    fut_res = {"ok": True, "message": f"同步成功：新增 {merged['added']} 个、更新 {merged['updated']} 个职位（已保留本地自定义规则）", "merged": merged, "count": len(auto.synced_jobs)}
                else:
                    fut_res = {"ok": False, "message": "未从 BOSS 读取到在招职位。可能账号无在招职位或登录态已过期，请确认已登录企业招聘账号。", "merged": {"added": 0, "updated": 0}}
                if not future.done():
                    future.set_result(fut_res)
            except Exception as e:
                if not future.done():
                    future.set_result({"ok": False, "message": f"同步职位失败：{str(e)[:200]}"})
            finally:
                self._release_claim(owner_id)

        self._spawn_proactor_thread(_run, f"hr-{owner_id}")
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout=timeout)
        except asyncio.TimeoutError:
            return {"ok": False, "message": f"同步职位超时（{int(timeout)} 秒），请在弹出的浏览器完成登录或检查页面后重试。"}

    # ── 候选人批量动作（后台串行执行 + 进度查询） ─────────────────────────────

    def start_batch(self, items: list[dict], message: str = "", force: bool = False) -> dict:
        allowed = {"greet", "send_message", "request_resume", "favorite", "download_pdf", "rescore"}
        clean: list[dict] = []
        for it in items[:200]:
            act = str(it.get("action") or "")
            if act not in allowed:
                raise ValueError(f"不支持的批量动作：{act}")
            j_ref = str(it.get("job_ref") or "").strip()
            ck = str(it.get("cand_key") or "").strip()
            if not j_ref or not ck:
                continue
            clean.append({
                "job_ref": j_ref,
                "cand_key": ck,
                "action": act,
                "message": str(it.get("message") if it.get("message") is not None else message or "")[:600],
                "force": bool(it.get("force", force)),
            })
        if not clean:
            raise ValueError("未选择任何有效候选人")
        # 先过滤出本地库真实存在的候选人，再占用浏览器 claim 或启动线程，避免无效批量误开浏览器
        clean = [c for c in clean if store.get_candidate(c["job_ref"], c["cand_key"]) is not None]
        if not clean:
            raise ValueError("所选候选人在本地库中不存在，请刷新候选人列表后重试")

        # 纯重评分不需要浏览器，直接在异步任务里快速执行
        if all(c["action"] == "rescore" for c in clean):
            return self._run_local_rescore_batch(clean)

        batch_id = f"rb_{uuid.uuid4().hex[:10]}"
        label = f"候选人批量操作（{len(clean)} 人）"
        self._acquire_claim(batch_id, "batch", label)
        bstate: dict[str, Any] = {
            "batch_id": batch_id,
            "status": "running",
            "total": len(clean),
            "done": 0,
            "results": [],
            "message": "正在启动招聘者浏览器执行批量操作…",
        }
        self._batches[batch_id] = bstate

        owner_id = batch_id
        auto = BossHrAutomator(
            task_id=batch_id,
            name=label,
            cfg=RecruitTaskCreate(job_ref=clean[0]["job_ref"], interval_seconds=18),
            manual_items=clean,
            mode="manual",
        )

        async def _on_status(status: str, payload: dict) -> None:
            msg = str(payload.get("msg") or "")
            bstate["message"] = msg
            if status == "awaiting_login":
                bstate["message"] = "请在弹出的浏览器扫码登录企业招聘账号后再执行批量操作…"
            elif status == "error":
                bstate["status"] = "error"
                bstate["message"] = msg or "批量操作异常终止"

        # 手动批量动作的 on_log 由 Base._log 写入 logger，额外同步到 bstate 便于前端实时看
        async def _manual_on_log(entry: dict) -> None:
            logs = bstate.setdefault("logs", [])
            logs.append(entry)
            if len(logs) > 200:
                del logs[:100]

        auto.on_log = _manual_on_log
        auto.on_status = _on_status

        async def _run(loop: asyncio.AbstractEventLoop) -> None:
            with self._lock:
                if self._claim and self._claim.get("owner_id") == owner_id:
                    self._claim["loop"] = loop
                    self._claim["auto"] = auto
            try:
                await auto.run()
                bstate["results"] = auto.manual_results
                bstate["done"] = len(auto.manual_results)
                if bstate.get("status") != "error":
                    if auto._stop_event.is_set():
                        bstate["status"] = "stopped"
                        bstate["message"] = "批量操作已手动停止"
                    else:
                        bstate["status"] = "completed"
                        ok_n = sum(1 for r in auto.manual_results if r.get("status") == "sent")
                        un_n = sum(1 for r in auto.manual_results if r.get("status") == "unknown")
                        sk_n = sum(1 for r in auto.manual_results if r.get("status") in ("skipped", "already_contacted", "already_requested"))
                        bstate["message"] = f"批量操作完成：成功 {ok_n}，跳过/已做过 {sk_n}，结果未知 {un_n}，失败 {len(auto.manual_results) - ok_n - un_n - sk_n}"
            except Exception as e:
                bstate["status"] = "error"
                bstate["message"] = f"批量操作异常：{str(e)[:200]}"
            finally:
                bstate["results"] = auto.manual_results
                bstate["done"] = len(auto.manual_results)
                self._release_claim(owner_id)

        t = self._spawn_proactor_thread(_run, f"hr-{batch_id}")
        with self._lock:
            if self._claim and self._claim.get("owner_id") == owner_id:
                self._claim["thread"] = t
        bstate["thread"] = t
        bstate["auto"] = auto
        return {k: v for k, v in bstate.items() if k not in ("thread", "auto")}

    def _run_local_rescore_batch(self, clean: list[dict]) -> dict:
        state = _do_local_rescore(clean)
        self._batches[state["batch_id"]] = state
        return dict(state)

    def get_batch(self, batch_id: str) -> Optional[dict]:
        b = self._batches.get(batch_id)
        if not b:
            return None
        return {k: v for k, v in b.items() if k not in ("thread", "auto")}

    def current_runtime_status(self) -> dict:
        with self._lock:
            cur = self._claim
            busy = bool(cur and cur.get("thread") and cur["thread"].is_alive())
            active_tasks = [
                tid for tid, e in self._tasks.items()
                if e.get("thread") and e["thread"].is_alive()
            ]
            return {
                "busy": busy,
                "busy_by": (cur.get("label") if busy and cur else "") or "",
                "active_task_ids": active_tasks,
                "latch": actions.read_stop_latch(),
            }


def _do_local_rescore(clean: list[dict]) -> dict:
    from . import screener
    from ...schemas.recruit import default_dimensions_for_kind
    results = []
    for it in clean:
        j_ref, ck = it["job_ref"], it["cand_key"]
        row = store.get_candidate(j_ref, ck)
        if not row:
            results.append({"job_ref": j_ref, "cand_key": ck, "action": "rescore", "status": "failed", "message": "候选人不存在"})
            continue
        job = store.get_job(j_ref) or {
            "id": j_ref, "name": "在招职位", "boss_job_id": row.get("boss_job_id") or "",
            "must": {}, "dimensions": default_dimensions_for_kind("general"), "thresholds": {},
        }
        card = dict(row.get("card") or {})
        for k in ("encrypt_geek_id", "expect_id", "friend_id", "security_id", "name"):
            if row.get(k):
                card[k] = row[k]
        st1 = screener.stage1_gate(
            card, job.get("must") or {}, job_salary_max=screener.job_salary_max_k(job),
            already_contacted=False if row.get("source_mode") == "greeting" else store.is_already_contacted(j_ref, ck),
        )
        score_res = screener.rule_prescore(job, card, st1, row.get("resume_text") or "")
        pipe = "rejected" if not st1.get("passed") else ("manual_review" if score_res.get("recommendation") == "review" else "scored")
        store.update_candidate(j_ref, ck, stage1=st1, score_result=score_res, pipeline_status=pipe)
        results.append({"job_ref": j_ref, "cand_key": ck, "action": "rescore", "status": "sent", "message": f"重新筛选完成：粗筛{'通过' if st1.get('passed') else '淘汰'}，规则预估 {score_res['total_score']} 分"})
    batch_id = f"rb_{uuid.uuid4().hex[:10]}"
    state = {
        "batch_id": batch_id, "status": "completed", "total": len(clean), "done": len(results),
        "results": results, "message": f"已本地重新筛选 {len(results)} 人（未消耗模型与简历查看次数）",
    }
    return state


recruit_manager = RecruitManager()
