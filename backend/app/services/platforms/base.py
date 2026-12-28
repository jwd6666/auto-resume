"""平台自动化基类：浏览器启动 / 登录引导 / 暂停停止 / 日志状态推送 / 失败快照。

从 BossAutomator 抽出的公共机制，行为与原实现保持等价：
- 浏览器内核按设置解析（本机 Chrome 优先，内置 Chrome for Testing 兜底），显式 executable_path；
- 每任务独立 user_data_dir（持久化登录态），账号互不污染；
- patchright 反检测形态：不传 args / user_agent / viewport，只用 no_viewport + locale + timezone；
- 启动后停在首页让用户手动登录，检测到登录成功（平台各自的 _is_logged_in）后继续。

子类必须实现：
- ``_is_logged_in()``  当前页面是否已是登录态
- ``_run_loop()``      登录完成后的主循环（打招呼/投递）

子类可覆盖：
- ``_on_ready()``      登录成功、进入主循环前的钩子（如 BOSS 跳搜索页）
- ``PLATFORM`` / ``HOME_URL`` / ``RUNNING_MSG``

页面改版兜底：``dump_page_snapshot`` 把当前页面 HTML 落到 debug_logs，
供「连续抓不到预期结构」时排查，避免静默吞掉失败。
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable, List, Optional

# 使用 patchright（playwright 的反检测增强分支）替代原生 playwright
# patchright 修补了 navigator.webdriver、CDP 信号、cdc_ runtime、Closed Shadow Roots 等检测点
from patchright.async_api import (
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)

from ...core.config import (
    DEBUG_LOGS_DIR,
    DEFAULT_CLICK_DELAY_SECONDS,
    PROFILES_DIR,
)
from ...core.logger import TaskLogger
from ...schemas.task import AIConfig, SubTask
from .. import app_settings, profile_guard, ua_brand
from ..browser_path import ChromeCandidate, describe as describe_browsers, resolve as resolve_chrome

LogPusher = Callable[[dict], Awaitable[None]]
StatusPusher = Callable[[str, dict], Awaitable[None]]

# patchright 官方文档推荐：不要传 user_agent / viewport，使用真实浏览器默认值
# 也不要加 --disable-blink-features=AutomationControlled 等 args，会反向暴露
# 内核不再固定为 channel="chrome"：改为显式 executable_path，见 _launch()


def platform_profile_key(platform: str) -> str:
    """平台共享登录目录的 key（一个平台一套登录态，所有投递计划复用）。"""
    return f"platform_{(platform or 'boss').strip().lower()}"


def _profile_dir(task_id: str) -> Path:
    p = PROFILES_DIR / task_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def _login_marker(task_id: str) -> Path:
    """登录成功标记文件：task_id 参数可传任务 id 或平台 profile key。"""
    return PROFILES_DIR / task_id / ".login_ok"


def has_login_session(task_id: str) -> bool:
    """该任务是否已经成功登录过（cookie 已保存）。"""
    return _login_marker(task_id).exists()


def clear_login_session(task_id: str) -> None:
    """清登录态（删 marker）。"""
    try:
        _login_marker(task_id).unlink(missing_ok=True)
    except Exception:
        pass


def clear_profile(task_id: str) -> None:
    """清整个浏览器 profile（cookie 等也一并清掉）。任务删除时调用。"""
    import shutil
    p = PROFILES_DIR / task_id
    if p.exists():
        try:
            shutil.rmtree(p, ignore_errors=True)
        except Exception:
            pass


class BasePlatformAutomator:
    """单个平台任务执行体。一次实例服务一个 task_id。

    各平台共用同一构造签名，TaskManager 通过 registry 按 platform 实例化。
    """

    # ---- 子类覆盖的类属性 ----
    PLATFORM: str = "base"
    HOME_URL: str = ""
    RUNNING_MSG: str = "登录成功"

    def __init__(
        self,
        task_id: str,
        name: str,
        sub_tasks: List[SubTask],
        greetings: List[str],
        interval_seconds: int,
        daily_limit: int,
        logger: TaskLogger,
        on_log: LogPusher,
        on_status: StatusPusher,
        click_delay_seconds: int = DEFAULT_CLICK_DELAY_SECONDS,
        ai_config: Optional[AIConfig] = None,
        greet_image: Optional[str] = None,
        resume_name: Optional[str] = None,
        profile_key: Optional[str] = None,
    ) -> None:
        if not sub_tasks:
            raise ValueError("sub_tasks 至少需要 1 条")
        self.task_id = task_id
        # profile_key 决定浏览器 user_data_dir 与登录 marker 位置（按平台共享登录态）；
        # task_id 仍用于 SQLite 投递计数/去重与日志 key，两者解耦互不影响。
        self.profile_key = (profile_key or task_id).strip() or task_id
        self.name = name
        self.sub_tasks = sub_tasks
        # 当前正在执行的子任务索引；子类主循环会顺序推进
        self._sub_index = 0
        # 老字段保留，方便日志/状态推送时取首个 filter 当兜底
        self.filter = sub_tasks[0].filter
        self.greetings = greetings
        self.interval = interval_seconds
        self.daily_limit = daily_limit
        self.click_delay_seconds = max(0, click_delay_seconds)
        self.logger = logger
        self.on_log = on_log
        self.on_status = on_status
        self.ai_config = ai_config
        self.greet_image = (greet_image or "").strip() or None
        # 投递时使用的简历名称（仅智联等有多份简历的平台使用；空=账号默认简历）
        self.resume_name = (resume_name or "").strip() or None

        self._pw: Optional[Playwright] = None
        self._ctx: Optional[BrowserContext] = None
        self._page: Optional[Page] = None
        self._chrome: Optional[ChromeCandidate] = None
        self._brand: Optional[ua_brand.BrandAligner] = None
        self._stop_event = asyncio.Event()
        self._pause_event = asyncio.Event()
        self._pause_event.set()  # set = 不暂停

        # 服务端硬上限标记（如 BOSS「明天再来」/ 智联「达到上限」），由子类置位
        self._daily_limit_hit = False

    # ---------------- 外部控制 ----------------
    def request_stop(self) -> None: self._stop_event.set(); self._pause_event.set()
    def request_pause(self) -> None: self._pause_event.clear()
    def request_resume(self) -> None: self._pause_event.set()

    # ---------------- 子类契约 ----------------
    async def _is_logged_in(self) -> bool:
        """快速探测：当前页面是否已是登录态。子类必须实现。"""
        raise NotImplementedError

    async def _run_loop(self) -> None:
        """登录完成后的主循环（打招呼/投递）。子类必须实现。"""
        raise NotImplementedError

    async def _on_ready(self) -> None:
        """登录成功、进入主循环前的钩子。默认无操作。"""
        return None

    async def _on_logged_in(self) -> None:
        """刚完成登录时的钩子：子类可顺手同步账号数据（如简历列表）。

        默认无操作；实现方必须保证失败不影响主流程。
        """
        return None

    async def fetch_resumes(self) -> dict:
        """用当前浏览器会话抓账号下的简历列表（只读）。

        子类未实现时抛出 NotImplementedError；返回值约定：
        ``{"items": [{"name": str, "type": "file"|"online"}], "hint": str|None}``
        """
        raise NotImplementedError

    # ---------------- 主流程 ----------------
    async def run(self) -> None:
        """完整流程：登录（若未登录）→ 就绪钩子 → 平台主循环。"""
        try:
            await self._push_status("launching", {"msg": "启动浏览器..."})
            await self._launch()

            if not await self._is_logged_in():
                await self._push_status("awaiting_login", {"msg": "请在浏览器中完成登录"})
                await self._wait_for_login()

            self._mark_login_success()
            await self._push_status("running", {"msg": self.RUNNING_MSG})
            await self._on_logged_in()
            await self._on_ready()
            await self._run_loop()
        except asyncio.CancelledError:
            await self._log("WARN", "任务被取消")
            raise
        except Exception as e:
            await self._log("ERROR", f"任务异常：{e}")
            await self._push_status("error", {"msg": str(e)})
        finally:
            await self._cleanup()

    async def run_login_only(self) -> None:
        """仅登录：打开浏览器 → 等用户登录 → 关闭浏览器（profile 保存 cookie）。"""
        try:
            await self._push_status("launching", {"msg": "启动浏览器..."})
            await self._launch()

            if await self._is_logged_in():
                await self._log("INFO", "检测到已登录态，无需重复登录")
            else:
                await self._push_status("awaiting_login", {"msg": "请在浏览器中完成登录"})
                await self._wait_for_login()
                await self._log("SUCCESS", "登录成功，账号信息已保存")

            self._mark_login_success()
            await self._on_logged_in()
            await self._push_status("logged_in", {"msg": "登录完成，可以开始任务"})
        except asyncio.CancelledError:
            await self._log("WARN", "登录被取消")
            raise
        except Exception as e:
            await self._log("ERROR", f"登录异常：{e}")
            await self._push_status("error", {"msg": str(e)})
        finally:
            await self._cleanup()

    # ---------------- 浏览器启动 ----------------
    async def _launch(self) -> None:
        """启动浏览器。

        内核来源按设置解析（auto / system / bundled）：
          - 本机装了 Google Chrome → 直接复用（版本最新，指纹最接近普通用户）
          - 没装 → 用随包内置的 Chrome for Testing，用户零安装也能跑
        两条来源都通过 `executable_path` 显式指定。不能再用 channel="chrome"：
        它只查注册表里已安装的 Chrome，用户没装就直接抛错。
        """
        await self._log("INFO", "正在启动浏览器...")
        mode = app_settings.get("browser_mode", "auto")
        snapshot = describe_browsers(mode)
        candidate = resolve_chrome(mode)
        if not candidate:
            raise RuntimeError(
                "未找到可用的 Chrome 内核：本机未安装 Google Chrome，且软件内置内核缺失。"
                "请在「系统设置 → 浏览器内核」切换来源，或重新安装软件。"
            )
        if snapshot.get("warning"):
            await self._log("WARN", snapshot["warning"])

        self._chrome = candidate
        await self._log(
            "INFO",
            f"浏览器内核：{candidate.product or 'Google Chrome'} "
            f"{candidate.version or '(版本未知)'} · {candidate.source_label}",
        )
        await self._log("INFO", f"内核路径：{candidate.path}")

        # profile 按平台账号隔离：与用户本机 Chrome 的账号数据完全隔离，同平台跨计划复用登录态
        profile_dir = _profile_dir(self.profile_key)
        guard = profile_guard.prepare(profile_dir, candidate)
        if guard["rotated"]:
            await self._log("WARN", guard["reason"])
            clear_login_session(self.profile_key)
            if guard["backup"]:
                await self._log("INFO", f"旧 profile 已备份：{guard['backup']}")

        self._pw = await async_playwright().start()
        try:
            self._ctx = await self._start_context(profile_dir, candidate)
        except Exception as e:
            if not profile_guard.looks_like_profile_version_error(e):
                raise
            # 兜底：旧 profile 没写 .engine 标记，Chrome 自己判定版本不兼容
            await self._log("WARN", f"profile 与当前内核不兼容，自动重建后重试：{e}")
            rotated = profile_guard.force_rotate(profile_dir, candidate)
            clear_login_session(self.profile_key)
            if rotated["backup"]:
                await self._log("INFO", f"旧 profile 已备份：{rotated['backup']}")
            self._ctx = await self._start_context(profile_dir, candidate)

        self._page = self._ctx.pages[0] if self._ctx.pages else await self._ctx.new_page()

        # 内置 Chrome for Testing 的 UA-CH 品牌是 Chromium，和 UA 里的 Chrome/xxx 自相矛盾，
        # 这里校正成 Google Chrome 品牌（本机正式版 Chrome 不需要，也不能重复改）
        if candidate.source == "bundled":
            cached_meta = app_settings.get("ua_meta") or None
            self._brand = ua_brand.BrandAligner(candidate.version, cached_meta=cached_meta)
            await self._brand.attach(self._ctx)
            if await self._brand.apply(self._page):
                await self._log("INFO", "已校正内置内核的 UA-CH 品牌为 Google Chrome")

        try:
            await self._page.goto(self.HOME_URL, wait_until="domcontentloaded", timeout=30_000)
        except Exception as e:
            await self._log("WARN", f"首页加载较慢（{e}），继续等待...")
        # domcontentloaded 只保证 DOM 骨架，SPA（React/Vue）首帧还没渲染：
        # 立刻探测登录态会拿不到任何 DOM 信号，各平台会误判未登录
        #（已登录用户被带去登录页 / 未登录被 cookie 兜底误判成已登录）
        await self._page.wait_for_timeout(1200)
        # 页面进入 https 后可拿到完整高熵值（platformVersion 等），再精确下发一次
        if self._brand:
            await self._brand.apply(self._page)
            meta = self._brand.current_meta
            if meta and meta.get("platformVersion") and meta != app_settings.get("ua_meta"):
                app_settings.save({"ua_meta": meta})  # 供下次启动预热，首个请求就完整
        try:
            await self._page.bring_to_front()
        except Exception:
            pass

    async def _start_context(self, profile_dir: Path, candidate: ChromeCandidate) -> BrowserContext:
        """拉起持久化 context。

        保持 patchright 官方推荐形态：不传 args / user_agent / viewport，
        只用 no_viewport + locale + timezone，避免自定义项本身成为指纹特征。
        """
        return await self._pw.chromium.launch_persistent_context(  # type: ignore[union-attr]
            user_data_dir=str(profile_dir),
            executable_path=candidate.path,
            headless=False,
            no_viewport=True,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )

    def _mark_login_success(self) -> None:
        """登录成功后落 marker，前端用此判断该账号是否可直接开始。"""
        try:
            _login_marker(self.profile_key).touch(exist_ok=True)
        except Exception:
            pass

    async def _wait_for_login(self, timeout_seconds: int = 600) -> None:
        """轮询是否登录成功。最长等 10 分钟。

        每 10 秒打一条「仍在等待 + 当前页面」日志：等待必须可见，不能让用户
        猜测卡没卡；超时前落页面快照，便于排查登录页改版。
        """
        deadline = asyncio.get_event_loop().time() + timeout_seconds
        await self._log("INFO", "请扫码或输入账号密码登录...")
        polls = 0
        while asyncio.get_event_loop().time() < deadline:
            if self._stop_event.is_set(): raise asyncio.CancelledError()
            # 用户手动关掉浏览器窗口 = 放弃登录：立刻报错退出，不傻等超时
            if self._ctx is not None:
                try:
                    pages_now = self._ctx.pages
                except Exception as e:
                    raise RuntimeError(f"浏览器已关闭，登录中断（请重新点击登录）：{e}")
                if not pages_now:
                    raise RuntimeError("浏览器窗口已被手动关闭，登录中断；请重新点击登录")
            if await self._is_logged_in(): return
            polls += 1
            if polls % 5 == 0:
                await self._log("INFO", f"仍在等待登录... 当前页面：{self._current_url_hint()}")
            await asyncio.sleep(2)
        snap = await self.dump_page_snapshot(f"{self.PLATFORM}_login_timeout")
        if snap:
            await self._log("WARN", f"[诊断] 登录超时，已保存页面快照：{snap}")
        raise TimeoutError("登录超时（10 分钟）")

    def _current_url_hint(self) -> str:
        """当前（最后活动）标签页 URL，日志展示用；拿不到就回退占位。"""
        try:
            pages = self._ctx.pages if self._ctx else (
                [self._page] if self._page else []
            )
            if pages:
                return pages[-1].url or "(空)"
        except Exception:
            pass
        return "(未知)"

    # ---------------- 页面改版兜底 ----------------
    async def dump_page_snapshot(self, reason: str) -> Optional[str]:
        """把当前页面 HTML 落到 debug_logs/{platform}/，返回文件路径。

        页面改版导致「抓不到预期结构」时调用：失败必须可见、可排查，不能静默吞掉。
        """
        page = self._page
        if not page:
            return None
        try:
            html = await page.content()
            safe = re.sub(r"[^\w\-]+", "_", reason).strip("_")[:60] or "snapshot"
            out_dir = DEBUG_LOGS_DIR / self.PLATFORM
            out_dir.mkdir(parents=True, exist_ok=True)
            fname = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}_{safe}.html"
            out = out_dir / fname
            out.write_text(html, encoding="utf-8")
            return str(out)
        except Exception:
            return None

    def _already_done_today(self, job_key: str) -> bool:
        """本任务或本平台今日是否已投过该岗位（跨计划防重复投递同一岗位）。"""
        from .. import storage
        if storage.has_greeted_today(self.task_id, job_key):
            return True
        return storage.has_platform_greeted_today(self.PLATFORM, job_key)

    # ---------------- 工具 ----------------
    async def _log(self, level: str, msg: str) -> None:
        entry = self.logger.log(level, msg)
        await self.on_log(entry)

    async def _push_status(self, status: str, payload: Optional[dict] = None) -> None:
        await self.on_status(status, payload or {})

    async def _sleep_with_jitter(self, base: int) -> None:
        """带抖动的等待。打日志让用户看到"在等而不是死了"。支持暂停中断。"""
        import random
        jitter = random.uniform(-2, 4)
        total = max(5.0, base + jitter)
        await self._log("INFO", f"等 {int(total)}s 后处理下一个岗位...")
        end = asyncio.get_event_loop().time() + total
        while asyncio.get_event_loop().time() < end:
            if self._stop_event.is_set(): return
            await self._pause_event.wait()  # 暂停时阻塞在这里
            await asyncio.sleep(0.5)

    async def _cleanup(self) -> None:
        try:
            if self._ctx: await self._ctx.close()
        except Exception:
            pass
        try:
            if self._brand: await self._brand.close()
        except Exception:
            pass
        try:
            if self._pw: await self._pw.stop()
        except Exception:
            pass
