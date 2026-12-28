"""BOSS 直聘自动化：登录引导 + 列表抓取 + 自动打招呼。

设计要点：
- 公共机制（浏览器启动/登录等待/暂停停止/日志推送/失败快照）在 platforms/base.py；
  本模块只保留 BOSS 专有逻辑：搜索 URL 构造、列表抓取、弹窗处理、聊天页发送、图片发送。
- 每个任务一个 user_data_dir（持久化登录态）；账号互不污染，且绝不使用用户本机 Chrome
  的数据目录（用户自己登录的账号完全不受影响）。
- 循环：抓岗位卡片 → 过滤黑名单 → 检查"已沟通"或本地已记录 → 点"立即沟通"→ 在弹窗发送招呼语 → 关闭弹窗 → 等下一轮。
- 反检测：使用持久化 context（非 incognito）+ 真实 Chrome 二进制 + 关闭 webdriver flag（见 base._launch）。
"""
from __future__ import annotations

import asyncio
import random
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable, List, Optional
from urllib.parse import urlencode

from patchright.async_api import (
    Page,
    TimeoutError as PWTimeoutError,
)

from ..core.config import (
    BOSS_CHAT_URL,
    BOSS_HOME,
    BOSS_SEARCH_URL,
    DEFAULT_CLICK_DELAY_SECONDS,
    GREET_IMAGES_DIR,
)
from ..core.logger import TaskLogger
from ..schemas.task import AIConfig, JobFilter, SubTask
from . import storage
from .ai_greeting import generate_greeting
from .platforms.base import (
    BasePlatformAutomator,
    LogPusher,
    StatusPusher,
    clear_login_session,  # noqa: F401 — 兼容老导入路径（task_manager 曾从此模块导入）
    clear_profile,  # noqa: F401
    has_login_session,  # noqa: F401
)


# BOSS 直聘城市名 → 编码映射（兼容前端可能传中文的旧任务）
_CITY_NAME_CODES = {
    "全国": "100010000",
    # 一线 / 新一线
    "北京": "101010100", "上海": "101020100", "广州": "101280100", "深圳": "101280600",
    "杭州": "101210100", "天津": "101030100", "武汉": "101200100", "成都": "101270100",
    "西安": "101110100", "苏州": "101190400", "南京": "101190100", "重庆": "101040100",
    "长沙": "101250100", "郑州": "101180100", "合肥": "101220100", "济南": "101120100",
    "青岛": "101120200", "沈阳": "101070100", "大连": "101070200", "哈尔滨": "101050100",
    "长春": "101060100", "昆明": "101290100", "贵阳": "101260100", "南宁": "101300100",
    "福州": "101230100", "厦门": "101230200", "石家庄": "101090100", "太原": "101100100",
    "南昌": "101240100", "海口": "101310100", "兰州": "101160100", "银川": "101170100",
    "呼和浩特": "101080100", "乌鲁木齐": "101130100", "拉萨": "101140100", "西宁": "101150100",
    # 广东
    "东莞": "101281600", "佛山": "101280800", "珠海": "101280700", "中山": "101281700",
    "惠州": "101280300", "江门": "101281100", "肇庆": "101280900", "湛江": "101281000",
    "汕头": "101280500", "茂名": "101282000", "揭阳": "101281900", "潮州": "101281500",
    "清远": "101281300", "阳江": "101281800", "韶关": "101280200", "河源": "101281200",
    "梅州": "101280400", "汕尾": "101282100", "云浮": "101281400",
    # 广西
    "桂林": "101300500", "柳州": "101300300", "北海": "101301300", "玉林": "101300900",
    "梧州": "101300600", "钦州": "101301100", "贵港": "101300800", "百色": "101301000",
    "防城港": "101301400", "河池": "101301200", "来宾": "101300400", "贺州": "101300700",
    "崇左": "101300200",
    # 其他 GDP 较高城市
    "宁波": "101210400", "温州": "101210700", "无锡": "101190200", "南通": "101190600",
    "常州": "101191100", "绍兴": "101210500", "嘉兴": "101210300", "烟台": "101120500",
    "潍坊": "101120600", "泉州": "101230500", "洛阳": "101180900", "徐州": "101190300",
    "唐山": "101090500", "芜湖": "101220300", "株洲": "101250300", "保定": "101090200",
}


def _normalize_city(city: Optional[str]) -> str:
    """城市标准化：空 / 中文名 → 编码。已经是编码就原样返回。"""
    if not city: return "100010000"
    s = city.strip()
    if s.isdigit(): return s
    return _CITY_NAME_CODES.get(s, "100010000")


def _build_search_url(f: JobFilter) -> str:
    """根据筛选构造 BOSS 搜索 URL。BOSS city 参数必传，缺失/不识别默认全国。"""
    params: dict = {"query": f.keyword, "city": _normalize_city(f.city)}
    if f.salary: params["salary"] = f.salary
    if f.experience: params["experience"] = f.experience
    if f.degree: params["degree"] = f.degree
    if f.scale: params["scale"] = f.scale
    return f"{BOSS_SEARCH_URL}?{urlencode(params)}"


def _job_key(href: str) -> str:
    """提取岗位唯一 key（jobId+lid 或 url 截断）。"""
    if not href: return ""
    return href.split("?")[0].rstrip("/")


def _matches_blacklist(text: str, blacklist: List[str]) -> bool:
    text = (text or "").lower()
    return any(kw.lower() in text for kw in blacklist if kw.strip())


# ── 详情页二次过滤：不活跃 HR / 期望最低薪资 ──

# BOSS 的 activeTimeDesc 取值：在线 / 刚刚活跃 / 今日活跃 / 本周活跃 / 本月活跃 /
# X月内活跃 / 半年内活跃 / X年前活跃 …… 命中「年」「半年」即视为基本不看消息的 HR
DEFAULT_DEAD_HR_KEYWORDS = ("年", "半年")


def is_dead_hr_text(active_text: Optional[str], custom_keywords: Optional[List[str]] = None) -> bool:
    """按 HR 活跃度文案判断是否不活跃。

    - 读不到文案（页面改版/接口未返回）→ 返回 False，宁可不过滤也不误杀；
    - 自定义关键词非空时只用自定义列表，否则用 DEFAULT_DEAD_HR_KEYWORDS；
    - 「在线」「刚刚活跃」等活跃态永不命中默认列表。
    """
    t = (active_text or "").replace(" ", "").strip()
    if not t:
        return False
    kws = [k for k in (custom_keywords or []) if k and k.strip()]
    if not kws:
        kws = list(DEFAULT_DEAD_HR_KEYWORDS)
    return any(k.replace(" ", "") in t for k in kws)


def salary_min_k(salary_desc: Optional[str]) -> Optional[float]:
    """把 BOSS salaryDesc 解析成月薪下限（单位 K）。

    支持：
      "15-25K"        → 15
      "15-25K·13薪"   → 15
      "1.5-2万"       → 15（万→K 需 ×10）
      "1-1.5万·13薪"  → 10
      "200-300元/天"  → 200×22/1000 = 4.4（按 22 个工作日折算月薪）
      "30-50元/时"    → 30×8×22/1000 = 5.28（按 每天 8 小时、每月 22 天折算）
      "面议" / ""     → None（不做判断）
    解析不出数字也返回 None，调用方据此决定「不过滤」而不是误杀。
    """
    import re
    s = (salary_desc or "").replace(" ", "")
    if not s:
        return None
    m = re.match(r"^(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?(K|k|万|元/天|元/时|元/小时|元/日)?", s)
    if not m:
        return None
    try:
        low = float(m.group(1))
    except ValueError:
        return None
    unit = (m.group(3) or "").lower()
    if unit in ("k",):
        return low
    if unit == "万":
        return low * 10
    if unit in ("元/天", "元/日"):
        return low * 22 / 1000
    if unit in ("元/时", "元/小时"):
        return low * 8 * 22 / 1000
    # 无单位：纯数字区间无法判断单位（可能是 K 也可能是元），不参与过滤
    return None


class BossAutomator(BasePlatformAutomator):
    """单个 BOSS 任务执行体。一次实例服务一个 task_id。"""

    PLATFORM = "boss"
    HOME_URL = BOSS_HOME
    RUNNING_MSG = "登录成功，进入岗位列表"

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
        super().__init__(
            task_id=task_id,
            name=name,
            sub_tasks=sub_tasks,
            greetings=greetings,
            interval_seconds=interval_seconds,
            daily_limit=daily_limit,
            logger=logger,
            on_log=on_log,
            on_status=on_status,
            click_delay_seconds=click_delay_seconds,
            ai_config=ai_config,
            greet_image=greet_image,
            resume_name=resume_name,
            profile_key=profile_key,
        )

        # 招呼语（AI 或默认）发送成功后自动追加发送的固定图片（存 greet_images 目录，只记文件名）
        self._greet_image_path: Optional[Path] = None
        if self.greet_image:
            _p = GREET_IMAGES_DIR / self.greet_image
            if _p.is_file():
                self._greet_image_path = _p

        # 单条招呼的发图幂等标记：一条招呼只注入一次，防止连发两张
        self._img_sent_this_card = False

    # ---------------- AI 开关判定 ----------------
    @property
    def _ai_available(self) -> bool:
        """是否具备调用 AI 的条件：配置了 provider，且「生成招呼语」或「匹配筛选」至少开一个。

        两个开关相互独立：
          - ai_config.enabled        → 用 AI 文案作为招呼语
          - ai_config.match_enabled  → 用 AI 判断 JD 是否匹配并跳过不匹配岗位
        """
        if not self.ai_config:
            return False
        return bool(
            (self.ai_config.provider or "").strip()
            and (self.ai_config.enabled or self.ai_config.match_enabled)
        )

    # ---------------- 平台契约 ----------------
    async def _is_logged_in(self) -> bool:
        """快速探测：当前页面是否已是登录态。

        必须做可见性判定 + 登录入口优先裁决：BOSS 未登录首页也渲染
        .nav-figure 等头像占位节点，只查「节点存在」会把未登录误判成
        已登录，导致登录窗口刚打开就被关闭（用户以为程序闪退）。
        """
        page = self._page
        if not page: return False
        try:
            probe = await page.evaluate(
                """() => {
                  const vis = (el) => {
                    if (!el) return false;
                    const s = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
                  };
                  const loginEntry = Array.from(document.querySelectorAll('a, button, span'))
                    .some(el => {
                      if (!vis(el) || el.children.length > 1) return false;
                      const t = (el.innerText || '').trim();
                      return t === '登录' || t === '登录/注册' || t === '立即登录' || t === '请登录';
                    });
                  const userEl = document.querySelector('.user-nav .figure, [ka="header-username"]');
                  return { loginEntry, hasUser: !!(userEl && vis(userEl)) };
                }"""
            )
            if probe.get("loginEntry"):
                return False
            return bool(probe.get("hasUser"))
        except Exception:
            return False

    async def _on_ready(self) -> None:
        """登录成功后：记录发图配置状态，并跳转到首个子任务的搜索页。"""
        if self.greet_image and not self._greet_image_path:
            await self._log("WARN", f"[图片] 配置的固定图片不存在，本次不发图：{GREET_IMAGES_DIR / self.greet_image}")
        elif self._greet_image_path:
            await self._log("INFO", f"[图片] 已启用「招呼语后自动发图」：{self._greet_image_path.name}")
        await self._navigate_search()

    # ---------------- 列表抓取与打招呼 ----------------
    async def _navigate_search(self) -> None:
        url = _build_search_url(self.filter)
        await self._log("INFO", f"跳转到搜索页：{url}")
        await self._page.goto(url, wait_until="domcontentloaded")
        await self._page.wait_for_timeout(2000)

    async def _run_loop(self) -> None:
        """主循环：依次执行每个子任务。

        - 每个子任务有独立 limit（今日目标次数）
        - 全局 daily_limit 为兜底总上限：合计触达即整体结束
        - 子任务跑到 limit 或当前搜索条件无可招呼项时跳到下一个
        """
        total_sent = storage.count_greeted_today(self.task_id)
        await self._push_status("running", {"sent_today": total_sent})

        for sub_index, sub in enumerate(self.sub_tasks):
            if self._stop_event.is_set(): return
            if self._daily_limit_hit:
                await self._log("ERROR", "BOSS 服务端已限制今日沟通，停止后续子任务")
                await self._push_status("finished", {"sent_today": total_sent, "reason": "boss_daily_limit"})
                return
            self._sub_index = sub_index
            self.filter = sub.filter  # 让 _navigate_search/_build_search_url 用当前子任务条件

            sub_sent = storage.count_greeted_today(self.task_id, sub_index=sub_index)
            await self._log(
                "INFO",
                f"=== 开始子任务 {sub_index + 1}/{len(self.sub_tasks)}：{sub.filter.keyword} "
                f"(目标 {sub.limit}，今日已 {sub_sent}) ==="
            )
            await self._navigate_search()

            empty_rounds = 0  # 连续空页计数：达到阈值则放弃当前子任务
            all_skipped_rounds = 0  # 连续全部跳过的轮数：达到阈值说明无新岗位

            while not self._stop_event.is_set():
                await self._pause_event.wait()

                # BOSS 服务端硬上限：发完弹窗里出现「明天再来」时由 _dismiss_after_send 置位
                if self._daily_limit_hit:
                    await self._log("ERROR", "BOSS 已达每日沟通上限（150 次封顶），任务终止，明日再试")
                    await self._push_status("finished", {"sent_today": total_sent, "reason": "boss_daily_limit"})
                    return

                if total_sent >= self.daily_limit:
                    await self._log("SUCCESS", f"今日总上限 {self.daily_limit} 已达，任务整体结束")
                    await self._push_status("finished", {"sent_today": total_sent})
                    return
                if sub_sent >= sub.limit:
                    await self._log("SUCCESS", f"子任务 {sub_index + 1} 已达 {sub.limit} 次，进入下一个")
                    break

                cards = await self._collect_cards()
                if not cards:
                    empty_rounds += 1
                    await self._log("WARN", f"本页未发现岗位（{empty_rounds}/3），尝试翻页")
                    if empty_rounds >= 3:
                        await self._log("WARN", f"子任务 {sub_index + 1} 连续 3 轮无岗位，跳过")
                        # 页面改版兜底：连续抓不到卡片，落一份页面快照供排查（不静默吞掉）
                        snap = await self.dump_page_snapshot(f"boss_empty_rounds_{empty_rounds}")
                        if snap:
                            await self._log("WARN", f"[诊断] 已保存页面快照：{snap}")
                        break
                    if not await self._goto_next_page():
                        await self._navigate_search()
                    continue
                empty_rounds = 0

                sent_this_round = 0
                for card in cards:
                    if self._stop_event.is_set(): return
                    await self._pause_event.wait()
                    if self._daily_limit_hit:
                        break  # 由外层 while 顶部统一记日志 + 推送状态
                    if sub_sent >= sub.limit or total_sent >= self.daily_limit:
                        break
                    ok = await self._try_greet_card(card)
                    if ok:
                        sent_this_round += 1
                        sub_sent += 1
                        total_sent += 1
                        await self._push_status("running", {
                            "sent_today": total_sent,
                            "sub_index": sub_index,
                            "sub_sent": sub_sent,
                            "last_msg": card.get("title"),
                        })
                        await self._sleep_with_jitter(self.interval)

                # 本轮有成功招呼 → 重置跳过计数，正常翻页
                if sent_this_round > 0:
                    all_skipped_rounds = 0
                    if not await self._goto_next_page():
                        await self._log("INFO", "已到末页，回到第一页继续")
                        await self._navigate_search()
                else:
                    # 本轮全部跳过 → 尝试滚动列表加载更多
                    all_skipped_rounds += 1
                    if all_skipped_rounds >= 5:
                        await self._log("WARN", f"连续 {all_skipped_rounds} 轮全部跳过，无新岗位，子任务结束")
                        break
                    await self._log("INFO", f"本轮全部跳过，滚动加载更多岗位（第 {all_skipped_rounds} 次）")
                    await self._scroll_list_for_more()

        await self._log("SUCCESS", "所有子任务完成")
        await self._push_status("finished", {"sent_today": total_sent})

    async def _collect_cards(self) -> List[dict]:
        """抓取列表页所有岗位卡片的关键信息。

        BOSS 列表 DOM 结构（截至 2025/2026）：
          .recommend-result-job > .job-list-container > [li | .job-card-wrap | div]
        策略：先找列表容器，再在容器内扫所有候选；类名兜底多套，避免 BOSS 改一次 class 就失效。
        """
        page = self._page
        assert page

        # 等任意一种候选容器/卡片出现即可
        wait_selectors = (
            ".job-list-container, .recommend-job-list, .job-list-box, "
            "li.job-card-wrapper, .job-card-wrap, .job-card-box, [class*='job-card']"
        )
        try:
            await page.wait_for_selector(wait_selectors, timeout=15000)
        except PWTimeoutError:
            return []

        # 让懒加载/虚拟滚动尽可能渲染（短滚一下回到顶部）
        try:
            await page.evaluate(
                "() => { window.scrollTo(0, 600); return new Promise(r => setTimeout(r, 400)); }"
            )
            await page.evaluate("() => window.scrollTo(0, 0)")
        except Exception:
            pass

        cards = await page.evaluate(
            r"""
            () => {
              const containerSel = ['.job-list-container', '.recommend-job-list', '.job-list-box'];
              let container = null;
              for (const s of containerSel) {
                const c = document.querySelector(s);
                if (c) { container = c; break; }
              }
              const root = container || document;
              // 从容器里挑所有可能的卡片节点（按出现频率排）
              const cardSel = [
                'li.job-card-wrapper', '.job-card-wrap', '.job-card-box',
                'li[class*="job-card"]', 'div[class*="job-card-wrap"]',
                'li.job-card', '.recommend-job-card'
              ];
              let items = [];
              for (const s of cardSel) {
                const found = root.querySelectorAll(s);
                if (found.length) { items = Array.from(found); break; }
              }
              // 仍然空：兜底取 a[href*="/job_detail/"] 的最近列表项
              if (!items.length) {
                items = Array.from(root.querySelectorAll('a[href*="/job_detail/"]'))
                  .map(a => a.closest('li, [class*="job-card"]') || a.parentElement)
                  .filter(Boolean);
              }
              // BOSS 用自定义 web font 把薪资数字映射到 PUA 区（U+E000-U+F8FF），
              // innerText 取出来是乱码方框；克隆节点后剥掉薪资/标签子节点，再清掉残留 PUA 字符
              const PUA = /[\uE000-\uF8FF]/g;
              const clean = (s) => (s || '').replace(PUA, '').replace(/\s+/g, ' ').trim();
              const pickClean = (el, sel) => {
                const node = el.querySelector(sel);
                if (!node) return '';
                const c = node.cloneNode(true);
                c.querySelectorAll(
                  '.salary, [class*="salary"], .job-info, [class*="job-info"], '
                  + '.tag-list, [class*="tag-list"], .job-limit'
                ).forEach(n => n.remove());
                return clean(c.innerText || c.textContent || '');
              };
              return items.map((el, i) => {
                const link = el.querySelector('a[href*="/job_detail/"], a.job-card-left');
                const title = pickClean(el, '.job-name, .job-title, [class*="job-name"]');
                const company = pickClean(el, '.company-name, [class*="company-name"], [class*="company"] a');
                const tags = Array.from(el.querySelectorAll('.tag-list li, .job-info .tag, .tag-list span, [class*="tag-list"] *'))
                  .map(t => clean(t.innerText)).filter(Boolean).join(' ');
                const href = link?.getAttribute('href') || '';
                const greeted = !!el.querySelector('.start-chat-btn.greet-disable, [class*="greeted"], [class*="greet-disable"]');
                return { idx: i, title, company, tags, href, greeted };
              }).filter(c => c.title || c.href);
            }
            """
        )
        cards = cards or []
        await self._log("INFO", f"列表抓到 {len(cards)} 个岗位")
        return cards

    async def _try_greet_card(self, card: dict) -> bool:
        """对单个岗位走完整流程：过滤判断 → 点左侧 → 右侧立即沟通 → 发招呼语。"""
        title = card.get("title") or ""
        company = card.get("company") or ""
        href = card.get("href") or ""
        key = _job_key(href)

        if not key:
            return False

        if card.get("greeted"):
            await self._log("INFO", f"[跳过-已沟通] {title} @ {company}")
            return False

        if self._already_done_today(key):
            await self._log("INFO", f"[跳过-本地已记录] {title} @ {company}")
            return False

        # AI 缓存：今日已被 AI 判断过且不匹配的岗位，直接跳过，不点击卡片浪费等待
        # 仅在启用「匹配筛选」(match_enabled) 时才有意义；api_key 可能为空（前端不存密钥，
        # 由后端按 provider 从「模型管理」全局配置解析），密钥缺失会在 generate_greeting 内抛错并回退默认招呼语
        if self.ai_config and self.ai_config.match_enabled and (self.ai_config.provider or "").strip():
            if storage.has_ai_judged_today(self.task_id, key):
                await self._log("INFO", f"[AI-跳过] 今日已判断过，不重复调用：{title} @ {company}")
                return False

        text_blob = f"{title} {company} {card.get('tags','')}"
        if _matches_blacklist(text_blob, self.filter.exclude_keywords):
            await self._log("INFO", f"[跳过-黑名单] {title} @ {company}")
            return False

        ok, jd_text_saved = await self._open_detail_and_greet(card)
        if ok:
            storage.mark_greeted(
                self.task_id, key, title, company,
                datetime.now().isoformat(timespec="seconds"),
                sub_index=self._sub_index,
                jd_text=jd_text_saved or "",
                platform=self.PLATFORM,
            )
            await self._log("SUCCESS", f"[已招呼] {title} @ {company}")
        return ok

    async def _open_detail_and_greet(self, card: dict) -> tuple[bool, str]:
        """点左侧岗位卡片 → 等 N 秒 → 右侧详情页点「立即沟通」→ 弹窗发送 → 关闭弹窗。
        返回 (是否成功, 抓取到的JD文本)。"""
        page = self._page
        assert page
        title = card.get("title", "")
        href = card.get("href", "")

        # 1. 用 href 重新定位左侧卡片并点击（比 idx 抗 DOM 变动）
        #    同时监听详情接口 /wapi/zpgeek/job/detail.json：点击卡片时页面会请求一次，
        #    响应里的 zpData 含结构化的薪资(jobInfo.salaryDesc)与 HR 活跃度(bossInfo.activeTimeDesc)。
        #    列表卡片上的薪资是 BOSS 加密字体（PUA 字符）读不出来，所以这两个过滤只能靠详情接口。
        captured: dict = {}

        def _on_detail_response(resp) -> None:
            if "resp" not in captured and "/wapi/zpgeek/job/detail.json" in resp.url:
                captured["resp"] = resp

        page.on("response", _on_detail_response)
        try:
            await self._log("INFO", f"[查看详情] {title}")
            clicked = await page.evaluate(
                """(href) => {
                  if (!href) return false;
                  const link = document.querySelector(`a[href="${href}"]`)
                            || Array.from(document.querySelectorAll('a[href*="/job_detail/"]'))
                                 .find(a => a.getAttribute('href') === href);
                  if (!link) return false;
                  const card = link.closest('li, [class*="job-card"], .job-card-wrap') || link;
                  card.scrollIntoView({block: 'center'});
                  link.click();
                  return true;
                }""",
                href,
            )
            if not clicked:
                await self._log("WARN", f"未在 DOM 中找到岗位链接：{href}")
                return False, ""
            # 2. 等右侧详情加载（默认 5 秒，模拟真人浏览，可配置）；接口响应通常在这段时间内到达
            await asyncio.sleep(self.click_delay_seconds)
        except Exception as e:
            await self._log("WARN", f"点击卡片失败：{e}")
            return False, ""
        finally:
            page.off("response", _on_detail_response)

        if self._stop_event.is_set(): return False, ""

        # 2.4 详情页二次过滤：不活跃 HR / 期望最低薪资（任一启用才解析，节省开销）
        detail_meta = await self._read_detail_meta(page, captured.get("resp"))
        if self.filter.filter_dead_hr or self.filter.min_salary_k is not None:
            skip_reason = await self._detail_filter_reason(detail_meta)
            if skip_reason:
                await self._log("INFO", f"[跳过-{skip_reason}] {title} @ {card.get('company', '')}")
                return False, ""

        # 2.5 抓取 JD 文本（始终尝试，用于招呼记录保存）
        jd_text = await self._extract_jd_text(page)

        # 2.6 只要「AI 招呼语」或「AI 匹配筛选」任一启用，就调用 AI（两者共用同一次判断调用）
        ai_greeting: Optional[str] = None
        if self._ai_available:
            if jd_text:
                try:
                    keyword = self.filter.keyword or ""
                    await self._log("INFO", f"[AI] 正在根据 JD 判断匹配并生成招呼语...")
                    should_greet, greeting = await generate_greeting(self.ai_config, jd_text, keyword, self.ai_config.resume, self.ai_config.expect_jd)
                    job_key = _job_key(card.get("href", ""))
                    if job_key:
                        storage.mark_ai_judged(self.task_id, job_key, should_greet)
                    # 匹配筛选：仅当启用 match_enabled 时，不匹配就跳过该岗位
                    if self.ai_config.match_enabled and not should_greet:
                        await self._log("INFO", f"[AI-跳过] JD 与求职意向不匹配：{title}")
                        return False, jd_text
                    # 招呼语：仅当启用 enabled 时才采用 AI 文案，否则用默认招呼语
                    if self.ai_config.enabled and greeting:
                        ai_greeting = greeting
                        await self._log("INFO", f"[AI] 生成招呼语：{ai_greeting[:50]}...")
                except Exception as e:
                    await self._log("WARN", f"[AI] 调用失败，回退到默认招呼语且不进行匹配筛选：{e}")
            else:
                await self._log("WARN", "[AI] 未能抓取到 JD 文本，回退到默认招呼语")

        # 3. 严格按文本「立即沟通」定位按钮（避免误点 继续沟通 / 已投递 等）
        # 在 BOSS 详情区域里扫所有候选 op-btn，仅当文本严格等于「立即沟通」才点击
        click_result = await page.evaluate(
            """() => {
              const root = document.querySelector('.job-detail-container, .recommend-result-job, .job-detail-box') || document;
              const candidates = root.querySelectorAll(
                '.job-detail-op a, .job-detail-header a, a.op-btn, a.op-btn-chat, a[ka*="chat"], .btn-startchat'
              );
              for (const el of candidates) {
                const text = (el.innerText || el.textContent || '').trim();
                if (text !== '立即沟通') continue;
                const cls = el.className || '';
                if (/(disabled|disable|btn-disabled|greet-disable)/.test(cls) || el.disabled) continue;
                el.scrollIntoView({block: 'center'});
                el.click();
                return { clicked: true, text };
              }
              const allTexts = Array.from(candidates).map(e => (e.innerText || '').trim()).filter(Boolean);
              return { clicked: false, allTexts };
            }"""
        )

        if not click_result or not click_result.get("clicked"):
            seen = click_result.get("allTexts") if click_result else []
            await self._log("INFO", f"[跳过] 详情无可点的「立即沟通」(候选文本={seen})：{title}")
            return False, jd_text

        await page.wait_for_timeout(1500)

        # 6. 处理弹窗：填招呼语 / 点「留在此页」；兑底跳转到 chat 详情页
        dialog_handled, greeting_sent = await self._send_in_dialog(page, ai_greeting)
        image_sent = False  # 固定图片是否已随招呼语在聊天页发出
        self._img_sent_this_card = False  # 新的一条招呼，允许发一次图
        if not greeting_sent:
            # 弹窗中没找到输入框（form B）→ 已点「继续沟通」跳聊天页，
            # 在聊天页发送招呼语（AI 文案或默认）+ 固定图片，与勾选 AI 招呼语时的流程一致
            await page.wait_for_timeout(2000)  # 等待可能的页面跳转
            chat_sent = False
            pages = self._ctx.pages or []  # type: ignore[union-attr]
            # 「继续沟通」可能新开聊天标签页，也可能 SPA 导航当前页：
            # 优先尝试新标签页（刚打开的目标会话），再尝试当前页；
            # 只处理 URL 含 /chat 的聊天页，避免把招呼语/图片发到岗位页等无关页面
            ordered = [p for p in pages if p is not page] + [page]
            for p in ordered:
                if "/chat" not in p.url:
                    continue  # 跳过非聊天页（仍在岗位页的原页面、无关标签页）
                try:
                    chat_sent = await self._send_in_chat_page(p, ai_greeting)
                    if chat_sent:
                        # 图片（若配置）已随招呼语在聊天页一起发送，无需再走补图流程
                        image_sent = True
                        if p is not page:
                            try: await p.close()
                            except Exception: pass
                        break
                except Exception:
                    continue
            greeting_sent = chat_sent
        
        # 6.5 招呼语已发出且配置了固定图片但未发出 → 进聊天页补发图片
        # 不再要求启用 AI：默认招呼语同样触发发图。覆盖两种发出方式：
        #   - 弹窗内填写并发送招呼语（AI 或默认）→ greeting_sent
        #   - BOSS 确认弹窗自动发出默认招呼语（新版无输入框形态）→ dialog_handled
        # 聊天页发送路径已随招呼语一并发出图片时 image_sent=True，会跳过此处避免连发两张
        sent_ok = dialog_handled or greeting_sent
        if self.greet_image and not image_sent and sent_ok:
            await self._send_image_via_chat_page(page, card.get("company") or "")

        # 7. 如果当前页已导航离开列表页（如点了"继续沟通"跳到聊天页），返回上一页继续
        # 用 go_back 而非 _navigate_search：保持当前分页位置和滚动位置，避免回到第一页从头开始
        # 注意：聊天页 /web/geek/chat 也含 "/geek"，须显式判为离开列表页，否则会卡在聊天页
        try:
            current_url = page.url
            away = ("/job" not in current_url and "/geek" not in current_url) or "/geek/chat" in current_url
            if away:
                await self._log("INFO", f"[返回] 页面已离开列表页，返回上一页继续搜索")
                await page.go_back(wait_until="domcontentloaded")
                await page.wait_for_timeout(1500)
                # 兑底：go_back 后仍不在列表页，才重新导航
                still_away = ("/job" not in page.url and "/geek" not in page.url) or "/geek/chat" in page.url
                if still_away:
                    await self._log("WARN", "[返回] 返回失败，重新导航到搜索页")
                    await self._navigate_search()
        except Exception:
            pass

        # 8. 等 N 秒（默认 5），再交回主循环（不滚动到顶部，保持当前位置继续向下遍历）
        if sent_ok:
            await asyncio.sleep(self.click_delay_seconds)
        return sent_ok, jd_text

    async def _send_in_dialog(self, page: Page, ai_greeting: Optional[str] = None) -> tuple[bool, bool]:
        """点完「立即沟通」后处理弹窗。返回 (弹窗已处理, 招呼语已发送)。

        BOSS 现在两种弹窗形态：
          A. 输入弹窗：textarea + 发送按钮（旧版/部分账号）
          B. 确认弹窗：「已向 BOSS 发送消息」+「留在此页」/「继续沟通」（新版常见）

        形态 A：找到 textarea → 填入招呼语（AI 文案或默认）→ 回车发送 → 关弹窗
        形态 B：无 textarea → 一律点「继续沟通」跳聊天页发送（无论勾不勾 AI 开关，
                统一进入聊天界面发招呼语+图片，与勾选「AI 生成招呼语」时的流程一致）；
                找不到「继续沟通」才点「留在此页」等关弹窗
        """
        greeting_sent = False

        # 形态 A：能找到 textarea 就填字回车
        try:
            box = await page.wait_for_selector(
                ".dialog-container textarea, .chat-input textarea, textarea#chat-input, .greet-content textarea",
                timeout=2500,
            )
            if box:
                msg = ai_greeting or self._pick_greeting()
                if msg:
                    await box.fill(msg)
                await page.keyboard.press("Enter")
                await page.wait_for_timeout(1200)
                greeting_sent = True
        except PWTimeoutError:
            pass  # 没输入框 → form B

        # 形态 B：无 textarea → 无论 AI 招呼语还是默认招呼语，都点「继续沟通」进聊天页发送，
        # 保证勾不勾「AI 生成招呼语」/「AI 匹配筛选」都会进入聊天界面（图片也随招呼语在聊天页发出）
        if not greeting_sent:
            try:
                clicked = await page.evaluate(
                    """() => {
                      const els = document.querySelectorAll('button, a, [role="button"], span, div');
                      for (const el of els) {
                        const t = (el.innerText || el.textContent || '').trim();
                        if (t === '继续沟通') {
                          const target = el.closest('button, a, [role="button"]') || el;
                          target.click();
                          return true;
                        }
                      }
                      return false;
                    }"""
                )
                if clicked:
                    await self._log("INFO", "[沟通] 点击「继续沟通」跳转聊天页发送招呼语")
                    await page.wait_for_timeout(2000)
                    # 不关弹窗，让调用方在聊天页发送
                    return True, False
            except Exception:
                pass

        # 关闭弹窗
        handled = await self._dismiss_after_send(page)
        return handled, greeting_sent

    async def _dismiss_after_send(self, page: Page) -> bool:
        """关闭发送后可能出现的弹窗。

        BOSS 已知的几种弹窗：
          1. 「已向 BOSS 发送消息」→ 点「留在此页」
          2. 「温馨提示：您今天已与 N 位 BOSS 沟通，还剩 M 次沟通机会哦」→ 点「好」
          3. 「无法进行沟通：您今天已与 150 位 BOSS 沟通，休息一下，明天再来吧」→ 点「确定」+ 标记上限触达
          4. 老版输入弹窗 → 点「确定」「知道了」

        策略：先尝试在弹窗容器内匹配按钮（精确），失败再全页扫描兜底。
        如果命中硬上限弹窗（无法进行沟通/明天再来），会设 self._daily_limit_hit = True，
        让 _run_loop 在下次循环时整体结束任务。
        """
        # 0. 优先识别「无法进行沟通 / 明天再来」硬上限弹窗，设 flag（按钮会在下面统一点掉）
        try:
            limit_text = await page.evaluate(
                """() => {
                  const SCOPES = ['[role="dialog"]', '.dialog-container', '.dialog-wrap',
                                  '.greet-dialog', '.boss-popup', '.ant-modal',
                                  '.boss-dialog', '.modal-dialog', '.ui-dialog'];
                  const HIT = /无法进行沟通|明天再来|休息一下|沟通上限|今日已达|达到今日|已达今日/;
                  for (const sel of SCOPES) {
                    for (const c of document.querySelectorAll(sel)) {
                      const t = (c.innerText || c.textContent || '').trim();
                      if (t && HIT.test(t)) return t.replace(/\\s+/g, ' ').slice(0, 120);
                    }
                  }
                  return null;
                }"""
            )
            if limit_text and not self._daily_limit_hit:
                self._daily_limit_hit = True
                await self._log("ERROR", f"BOSS 已达每日沟通上限：{limit_text}")
        except Exception:
            pass

        # 1. 给弹窗 3 秒入场动画时间，间隔重试
        for _ in range(6):
            clicked = await page.evaluate(
                """() => {
                  const TARGETS = ['留在此页', '好', '知道了', '我知道了', '确定'];
                  // 候选弹窗容器：优先在弹窗作用域内点击，避免误点页面其他位置的同名按钮
                  const SCOPES = [
                    '[role="dialog"]', '.dialog-container', '.dialog-wrap',
                    '.greet-dialog', '.boss-popup', '.ant-modal',
                    '.boss-dialog', '.modal-dialog', '.ui-dialog',
                  ];
                  const tryClick = (root) => {
                    const els = root.querySelectorAll('button, a, [role="button"], span, div, p');
                    for (const el of els) {
                      const t = (el.innerText || el.textContent || '').trim();
                      if (TARGETS.includes(t)) {
                        const tag = el.tagName;
                        // 短文本「好」「确定」要求自身就是 button 类元素，避免误点纯文本
                        const strict = t.length <= 2;
                        if (strict && tag !== 'BUTTON' && tag !== 'A' && el.getAttribute('role') !== 'button') {
                          const btnAncestor = el.closest('button, a, [role="button"]');
                          if (!btnAncestor) continue;
                          btnAncestor.click();
                          return t;
                        }
                        const target = el.closest('button, a, [role="button"]') || el;
                        target.click();
                        return t;
                      }
                    }
                    return null;
                  };
                  // 1) 弹窗 scope 内匹配
                  for (const sel of SCOPES) {
                    const containers = document.querySelectorAll(sel);
                    for (const c of containers) {
                      const r = tryClick(c);
                      if (r) return r;
                    }
                  }
                  // 2) 全页兜底（仅严格匹配 button/a，避免误伤）
                  const all = document.body.querySelectorAll('button, a, [role="button"]');
                  for (const el of all) {
                    const t = (el.innerText || el.textContent || '').trim();
                    if (TARGETS.includes(t)) { el.click(); return t; }
                  }
                  return null;
                }"""
            )
            if clicked:
                if clicked != "留在此页":
                    await self._log("INFO", f"已关闭弹窗：{clicked}")
                return True
            await page.wait_for_timeout(500)

        # 兜底：点弹窗的关闭 X
        try:
            await page.evaluate(
                """() => {
                  const close = document.querySelector(
                    '.dialog-container .icon-close, .dialog-wrap .close, '
                    + '.greet-dialog .close, [role="dialog"] .close, '
                    + '.boss-popup .close, .ant-modal-close'
                  );
                  if (close) close.click();
                }"""
            )
        except Exception:
            pass
        return False

    async def _send_in_chat_page(self, page: Page, ai_greeting: Optional[str] = None) -> bool:
        """在聊天页发送招呼语（AI 文案或默认）+ 固定图片。用 keyboard.type 模拟真实键盘输入。

        无招呼语文本时（未配置自定义招呼语，「立即沟通」弹窗已自动发过默认招呼），
        不视为失败：仍在当前已打开的会话直接补发固定图片，否则图片永远发不出去。
        """
        try:
            msg = ai_greeting or self._pick_greeting()
            if not msg:
                if self.greet_image:
                    await self._log("INFO", f"[沟通] 无自定义招呼语文本，直接在当前会话发送固定图片，URL: {page.url}")
                    return await self._send_image_in_chat(page)
                return False

            await self._log("INFO", f"[沟通] 尝试在聊天页发送招呼语")

            # 找到输入元素并让它可见、聚焦
            found = await page.evaluate(
                """() => {
                  // 1. 尝试 textarea
                  let tas = Array.from(document.querySelectorAll('textarea'));
                  // 2. 尝试 contenteditable
                  let ces = Array.from(document.querySelectorAll('[contenteditable="true"]'));

                  // 优先选 class/placeholder 含 chat/input/message/edit 的
                  const isChatEl = (el) => /chat|input|message|edit|greet|send/i.test(
                    (el.className || '') + (el.placeholder || '') + (el.id || '')
                  );
                  tas.sort((a, b) => (isChatEl(b) ? 1 : 0) - (isChatEl(a) ? 1 : 0));

                  if (tas.length) {
                    const ta = tas[0];
                    // 强制可见
                    ta.style.cssText += ';display:block !important;visibility:visible !important;opacity:1 !important;';
                    ta.focus();
                    return { type: 'textarea', cls: ta.className || '', placeholder: ta.placeholder || '' };
                  }
                  if (ces.length) {
                    const ce = ces[0];
                    ce.focus();
                    return { type: 'contenteditable', cls: ce.className || '' };
                  }
                  return null;
                }"""
            )

            if not found:
                await self._log("WARN", "[沟通] 页面上未找到任何输入元素")
                return False

            # 用真实键盘输入（React/Vue 都能识别）
            await page.wait_for_timeout(300)
            await page.keyboard.type(msg, delay=30)
            await page.wait_for_timeout(500)

            # 尝试点发送按钮
            sent = await page.evaluate(
                """() => {
                  const candidates = document.querySelectorAll(
                    'button, a, [role="button"], span, div'
                  );
                  for (const el of candidates) {
                    const t = (el.innerText || el.textContent || '').trim();
                    if (t === '发送' || t === 'Send') {
                      const target = el.closest('button, a, [role="button"]') || el;
                      target.click();
                      return 'button';
                    }
                  }
                  return null;
                }"""
            )
            if not sent:
                await page.keyboard.press("Enter")
                sent = "Enter"

            await page.wait_for_timeout(1500)
            await self._log("INFO", f"[沟通] 已在聊天页发送招呼语（方式: {sent}）")

            # 招呼语发送成功 → 若配置了固定图片，在同一会话页自动补发（全程不弹系统文件框）
            if self.greet_image:
                await self._send_image_in_chat(page)
            return True
        except Exception as e:
            await self._log("WARN", f"[沟通] 聊天页发送失败：{e}")
        return False

    async def _send_image_in_chat(self, page: Page) -> bool:
        """在当前聊天会话页发送固定图片（全程不弹系统文件选择框）。

        幂等：一条招呼只注入一次（self._img_sent_this_card）。注入后即检测不到
        页面变化也不重复注入 —— 检测失败往往只是渲染慢或非 <img> 呈现，重试会连发两张。

        状态机（自适应 BOSS 聊天页的几种行为）：
        - 选图即发送：注入后页面出现新图片（http 消息图）→ 完成；
        - 待发送预览：注入后出现 blob:/data: 本地缩略图（输入区挂起或预览弹窗）
          → 自动点「发送」/回车触发 → 完成；
        - 注入无反应：只告警，不再补注入；仅当页面里一个可用的 file input 都没找到时，
          才走点按钮 + expect_file_chooser 拦截注入（同样不弹系统文件框）。

        注入优先级：「发送图片」按钮内的 file input（div.btn-sendimg[aria-label='发送图片']
        input[type='file'][accept*='image']）→ 页面通用隐藏 input → 点按钮后用
        expect_file_chooser 拦截注入（两种都不会弹系统文件框）。

        校验用全页 <img> src 快照对比（比固定容器计数更抗 DOM 改版）。
        失败只记 WARN，不影响招呼主流程与计数。
        """
        img = self._greet_image_path
        if not img:
            return False
        if not img.is_file():
            await self._log("WARN", f"[图片] 固定图片文件不存在：{img}")
            return False
        if self._img_sent_this_card:
            return False

        srcs_before = await self._snapshot_img_srcs(page)

        injected = False
        # 1. 精准注入：聊天工具栏「发送图片」按钮内的 file input（等同用户选完图点打开，文件框不会出现）
        for sel, label in (
            ("div.btn-sendimg[aria-label='发送图片'] input[type='file'][accept*='image']", "精准"),
            ("div.btn-sendimg input[type='file']", "精准（宽松）"),
        ):
            try:
                el = await page.query_selector(sel)
                if el is not None:
                    await el.set_input_files(str(img))
                    injected = True
                    break
            except Exception as e:
                await self._log("WARN", f"[图片] {label}注入文件输入框失败：{e}")

        # 1.2 通用注入：页面里 accept 含 image 的隐藏 input[type=file]
        if not injected:
            try:
                idx = await page.evaluate(
                    """() => {
                      const inputs = Array.from(document.querySelectorAll('input[type=file]'));
                      if (!inputs.length) return -1;
                      // 优先 accept 含 image 的（即「图片」按钮对应的 input）；只有一个时大概率也是它
                      let i = inputs.findIndex(inp => /image/i.test(inp.getAttribute('accept') || ''));
                      if (i < 0) i = 0;
                      return i;
                    }"""
                )
                if idx is not None and idx >= 0:
                    await page.locator("input[type=file]").nth(idx).set_input_files(str(img))
                    injected = True
            except Exception as e:
                await self._log("WARN", f"[图片] 通用注入文件输入框失败：{e}")

        if injected:
            # 已把文件交给页面 → 本条招呼不再重复注入（连发两张比漏发更糟）
            self._img_sent_this_card = True
            # 1.5 轮询观察页面反应，区分「选图即发送 / 待发送预览 / 无反应」
            reaction = await self._wait_image_reaction(page, srcs_before)
            if reaction == "sent":
                await self._log("SUCCESS", "[图片] 固定图片已发送到当前会话（选图后直接发送）")
                return True
            if reaction == "silent":
                # 检测不到新增图片 ≠ 没发出去：可能是渲染慢或图片消息非 <img> 呈现，
                # 此处不再补注入，否则会连发两张
                await self._log("WARN", "[图片] 注入后未检测到新增图片（可能已发出），不重复注入以免连发两张")
            # reaction == "pending" → 图片挂起待发送，落到下面统一触发

        # 2. 兑底：点「图片」按钮并用 expect_file_chooser 拦截文件选择框后直接 set_files，
        #    避免卡在系统窗口（拦截模式下原生文件框不会真弹出）
        if not injected:
            try:
                async with page.expect_file_chooser(timeout=5000) as fc_info:
                    clicked = await page.evaluate(
                        """() => {
                          // 2.1 精准：聊天工具栏「发送图片」按钮
                          const btn = document.querySelector("div.btn-sendimg[aria-label='发送图片']")
                                   || document.querySelector('div.btn-sendimg');
                          if (btn) {
                            btn.scrollIntoView({block: 'center'});
                            btn.click();
                            return '精准';
                          }
                          // 2.2 通用候选兑底：在聊天输入区附近找图片按钮
                          const scopes = ['.chat-input', '[class*="chat-input"]', '[class*="input-area"]',
                                          '[class*="chat-op"]', '[class*="toolbar"]'];
                          let root = null;
                          for (const s of scopes) {
                            const el = document.querySelector(s);
                            if (el) { root = el; break; }
                          }
                          const area = root || document;
                          const cands = area.querySelectorAll(
                            '[ka*="image"], [ka*="img"], [ka*="pic"], '
                            + '[class*="image-btn"], [class*="icon-image"], [class*="btn-image"]'
                          );
                          for (const el of cands) {
                            const cls = String(el.className || '');
                            if (/(message|content|bubble|avatar)/i.test(cls)) continue;  // 跳过消息区内容
                            el.scrollIntoView({block: 'center'});
                            el.click();
                            return '通用';
                          }
                          return '';
                        }"""
                    )
                    if not clicked:
                        raise RuntimeError("未在聊天输入栏找到「图片」按钮")
                chooser = await fc_info.value
                await chooser.set_files(str(img))
                self._img_sent_this_card = True
                await self._wait_image_reaction(page, srcs_before)
            except Exception as e:
                await self._log("WARN", f"[图片] 兑底点击图片按钮失败：{e}")

        # 3. 挂起状态只触发一次发送：预览确认框点过「发送」后就不再点输入区的发送，
        #    否则同一张图会被连发两次
        if not await self._confirm_image_preview_dialog(page):
            srcs_mid = await self._snapshot_img_srcs(page)
            if any(s.startswith(("blob:", "data:")) for s in srcs_mid - srcs_before):
                await self._trigger_image_send(page)

        # 4. 终态校验：全页新增图片 src（消息图通常是 http URL；仍挂 blob 说明没发出去）
        await page.wait_for_timeout(1800)
        srcs_after = await self._snapshot_img_srcs(page)
        new_srcs = srcs_after - srcs_before
        new_remote = [s for s in new_srcs if s.startswith("http")]
        new_local = [s for s in new_srcs if s.startswith(("blob:", "data:"))]
        if new_remote:
            await self._log("SUCCESS", "[图片] 固定图片已发送到当前会话")
            return True
        if new_local:
            await self._log("WARN", "[图片] 图片仍挂在输入区未发出（自动点发送未生效），本次跳过")
            return False
        if not new_srcs:
            await self._log("WARN", "[图片] 页面未见任何新增图片，疑似未发出，请人工核对一次聊天记录")
            return False
        return True

    async def _snapshot_img_srcs(self, page: Page) -> set:
        """全页 <img> src 快照（发图校验基准；异常返回空集）。"""
        try:
            srcs = await page.evaluate(
                "() => Array.from(document.images).map(im => im.src).filter(Boolean)"
            )
            return set(srcs or [])
        except Exception:
            return set()

    async def _check_image_reaction(self, page: Page, srcs_before: set) -> str:
        """观察注入后的页面反应：sent（出现新消息图）/ pending（本地缩略图挂起）/ silent（无变化）。"""
        srcs = await self._snapshot_img_srcs(page)
        new = srcs - srcs_before
        if any(s.startswith(("blob:", "data:")) for s in new):
            return "pending"
        if any(s.startswith("http") for s in new):
            return "sent"
        return "silent"

    async def _wait_image_reaction(self, page: Page, srcs_before: set, timeout_ms: int = 4000) -> str:
        """轮询等注入后的页面反应（最多 timeout_ms），提前命中 sent/pending 即返回。

        固定 wait 太短会误判为 silent（实际已发出），进而诱发重复注入，所以改成轮询。
        """
        step, waited, reaction = 500, 0, "silent"
        while waited < timeout_ms:
            await page.wait_for_timeout(step)
            waited += step
            reaction = await self._check_image_reaction(page, srcs_before)
            if reaction != "silent":
                return reaction
        return reaction

    async def _confirm_image_preview_dialog(self, page: Page) -> bool:
        """若 BOSS 弹出本地图片预览确认框（含 blob:/data: 图 + 发送按钮）→ 点发送，返回是否点过。"""
        try:
            confirmed = await page.evaluate(
                """() => {
                  const SCOPES = ['[role="dialog"]', '.dialog-container', '.dialog-wrap', '.boss-popup',
                                  '.ant-modal', '.modal-dialog', '[class*="preview"]', '[class*="image-upload"]'];
                  const TARGETS = ['发送', '发送图片', '确定'];
                  for (const sel of SCOPES) {
                    for (const c of document.querySelectorAll(sel)) {
                      // 必须是本地图片预览框（blob:/data: 协议），排除普通弹窗与聊天历史里的网络图
                      const imgs = Array.from(c.querySelectorAll('img'));
                      if (!imgs.some(im => /^(blob:|data:)/i.test(im.src || ''))) continue;
                      for (const el of c.querySelectorAll('button, a, [role="button"], span, div')) {
                        const t = (el.innerText || el.textContent || '').trim();
                        if (TARGETS.includes(t)) {
                          const target = el.closest('button, a, [role="button"]') || el;
                          target.click();
                          return t;
                        }
                      }
                    }
                  }
                  return null;
                }"""
            )
            if confirmed:
                await page.wait_for_timeout(1200)
                return True
        except Exception:
            pass
        return False

    async def _trigger_image_send(self, page: Page) -> None:
        """输入栏挂起待发送图片时触发发送：优先点「发送」按钮，找不到则回车。"""
        try:
            sent = await page.evaluate(
                """() => {
                  // 优先在输入区/预览区附近找「发送」，再全页兑底
                  const scopes = ['.chat-input', '[class*="chat-input"]', '[class*="input-area"]',
                                  '[class*="chat-op"]', '[class*="toolbar"]', '[class*="preview"]'];
                  const tryClick = (root) => {
                    for (const el of root.querySelectorAll('button, a, [role="button"], span, div')) {
                      const t = (el.innerText || el.textContent || '').trim();
                      if (t === '发送' || t === '发送图片') {
                        const target = el.closest('button, a, [role="button"]') || el;
                        target.click();
                        return t;
                      }
                    }
                    return null;
                  };
                  for (const s of scopes) {
                    for (const c of document.querySelectorAll(s)) {
                      const r = tryClick(c);
                      if (r) return r;
                    }
                  }
                  for (const el of document.body.querySelectorAll('button, a, [role="button"]')) {
                    const t = (el.innerText || el.textContent || '').trim();
                    if (t === '发送' || t === '发送图片') { el.click(); return t; }
                  }
                  return null;
                }"""
            )
            if sent:
                pass
            else:
                await page.keyboard.press("Enter")
            await page.wait_for_timeout(1500)
        except Exception as e:
            await self._log("WARN", f"[图片] 触发发送失败：{e}")

    async def _send_image_via_chat_page(self, page: Page, company: str = "") -> None:
        """招呼语已在「立即沟通」弹窗内发送（未进聊天页）时的补图路径。

        打开聊天页 → 在左侧会话列表定位刚招呼的会话（优先按公司名匹配，兑底取置顶
        ——刚发完招呼语的会话通常置顶）→ 发送固定图片 → 返回岗位列表页继续海投。
        """
        if not self._greet_image_path:
            return
        await self._log("INFO", "[图片] 招呼语已在弹窗发送，进入聊天页补发固定图片")
        try:
            await page.goto(BOSS_CHAT_URL, wait_until="domcontentloaded", timeout=20_000)
            await page.wait_for_timeout(2500)
        except Exception as e:
            await self._log("WARN", f"[图片] 打开聊天页失败：{e}")
            return

        opened = await page.evaluate(
            """
            (company) => {
              const SELS = ['.item-box', '.chat-list li', '[class*="conversation"] li',
                            '[class*="chat-item"]', '[class*="session-item"]'];
              let items = [];
              for (const s of SELS) {
                const found = document.querySelectorAll(s);
                if (found.length) { items = Array.from(found); break; }
              }
              if (!items.length) {
                const list = document.querySelector('.chat-list, [class*="conversation-list"], [class*="session-list"], [class*="chat-list"]');
                if (list) items = Array.from(list.querySelectorAll('li, [class*="item"]'));
              }
              if (!items.length) return null;
              if (company) {
                const hit = items.find(it => ((it.innerText || '') + '').includes(company));
                if (hit) { hit.scrollIntoView({block: 'center'}); hit.click(); return '公司匹配：' + company; }
              }
              const first = items[0];
              first.scrollIntoView({block: 'center'});
              first.click();
              return '置顶会话';
            }
            """,
            (company or "").strip(),
        )
        if opened:
            await self._log("INFO", f"[图片] 已在会话列表定位会话（{opened}）")
            await page.wait_for_timeout(1800)
        else:
            # 列表选择器均未命中：仅当页面确实已打开会话（存在聊天输入区/发图按钮）才直接发送；
            # 否则盲注通用 file input 会把图片发到错误位置或凭空消失，宁可跳过也不误发
            has_chat_input = False
            try:
                has_chat_input = await page.evaluate(
                    """() => !!document.querySelector(
                        "div.btn-sendimg[aria-label='发送图片'], div.btn-sendimg, "
                        + "textarea.input, .chat-input textarea, [contenteditable='true']"
                    )"""
                )
            except Exception:
                pass
            if not has_chat_input:
                await self._log(
                    "WARN", "[图片] 未定位到会话列表且无已打开的会话，跳过补图以免误发"
                )
                return  # 导航恢复交给调用方第 7 步的 go_back 兜底
            await self._log("INFO", "[图片] 会话列表未命中，但检测到聊天输入区，直接在当前会话发送")
        await self._send_image_in_chat(page)

        # 回到岗位列表页继续海投（保持分页位置）
        try:
            await page.go_back(wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)
        except Exception:
            pass
        if "/job" not in page.url or "/geek/chat" in page.url:
            await self._log("INFO", "[图片] 返回列表页失败，重新导航到搜索页")
            await self._navigate_search()

    async def _read_detail_meta(self, page: Page, resp) -> dict:
        """读取详情页的结构化元信息：薪资 / HR 活跃度 / 公司名 / JD。

        优先级：① 点击卡片时拦截到的 detail.json 响应（最可靠）；
                ② 右侧详情 DOM 兜底（接口改路径时仍能读到活跃度文案）。
        读不到的字段为 None，由调用方决定是否过滤。
        """
        meta: dict = {"salary": None, "active": None, "brand": None, "jd": None}
        # ① 接口响应
        if resp is not None:
            try:
                data = await resp.json()
                zp = (data or {}).get("zpData") or {}
                job_info = zp.get("jobInfo") or {}
                boss_info = zp.get("bossInfo") or {}
                brand = zp.get("brandComInfo") or {}
                meta["salary"] = job_info.get("salaryDesc") or None
                meta["active"] = boss_info.get("activeTimeDesc") or boss_info.get("activeTime") or None
                meta["brand"] = brand.get("brandName") or None
                meta["jd"] = job_info.get("postDescription") or None
            except Exception:
                pass
        # ② DOM 兜底（仅补缺）
        if not meta["active"] or not meta["salary"]:
            try:
                dom = await page.evaluate(
                    """() => {
                      const root = document.querySelector('.job-detail-container, .recommend-result-job, .job-detail-box') || document;
                      const txt = (sel) => {
                        const n = root.querySelector(sel);
                        return n ? (n.innerText || n.textContent || '').replace(/[\\uE000-\\uF8FF]/g, '').replace(/\\s+/g, ' ').trim() : '';
                      };
                      const active = txt('.job-boss-info .boss-active-time') || txt('.boss-active-time')
                        || txt('[class*="boss-active-time"]') || txt('[class*="active-time"]');
                      const salary = txt('.job-detail .salary') || txt('.info-primary .salary') || txt('.job-salary');
                      return { active, salary };
                    }"""
                )
                if dom:
                    if not meta["active"] and dom.get("active"):
                        meta["active"] = dom["active"]
                    if not meta["salary"] and dom.get("salary"):
                        meta["salary"] = dom["salary"]
            except Exception:
                pass
        return meta

    async def _detail_filter_reason(self, meta: dict) -> Optional[str]:
        """详情页二次过滤：返回跳过原因，None 表示通过。读不到数据时不误杀，只提示一次。"""
        f = self.filter
        if f.filter_dead_hr:
            if not meta.get("active"):
                if not getattr(self, "_warned_no_active", False):
                    self._warned_no_active = True
                    await self._log("WARN", "未读到 HR 活跃度（接口或页面改版？），本任务后续不再按活跃度过滤")
                return None
            if is_dead_hr_text(meta["active"], f.dead_hr_keywords):
                return f"HR不活跃({meta['active']})"
        if f.min_salary_k is not None:
            k = salary_min_k(meta.get("salary"))
            if k is None:
                if not getattr(self, "_warned_no_salary", False):
                    self._warned_no_salary = True
                    await self._log("WARN", f"未解析到岗位薪资（面议或页面改版？），该岗位不按薪资过滤：{meta.get('salary')!r}")
                return None
            if k < f.min_salary_k:
                return f"薪资不达标({meta.get('salary') or str(k) + 'K'} < {f.min_salary_k}K)"
        return None

    async def _extract_jd_text(self, page: Page) -> str:
        """从右侧岗位详情区域抓取 JD 文本，清理反爬干扰元素。"""
        try:
            text = await page.evaluate(
                """() => {
                  const containers = [
                    '.job-detail-content', '.job-sec-text', '.job-detail',
                    '.recommend-result-job .job-detail', '.job-detail-box'
                  ];
                  let el = null;
                  for (const sel of containers) {
                    el = document.querySelector(sel);
                    if (el) break;
                  }
                  if (!el) {
                    el = document.querySelector('.job-detail-container, .recommend-result-job');
                  }
                  if (!el) return '';
                  const clone = el.cloneNode(true);
                  clone.querySelectorAll('style').forEach(s => s.remove());
                  clone.querySelectorAll('[style*="display:none"],[style*="display: none"],[style*="visibility:hidden"],[style*="visibility: hidden"]').forEach(s => s.remove());
                  clone.querySelectorAll('[class]').forEach(s => {
                    const cls = s.className;
                    if (/(\\b(display-none|hidden|invisible)\\b)/i.test(cls)) s.remove();
                  });
                  const boseNoise = clone.querySelectorAll('span');
                  boseNoise.forEach(s => {
                    const t = (s.innerText || '').trim();
                    if (/^(boss|BOSS直聘|来自BOSS直聘)$/i.test(t)) s.remove();
                  });
                  clone.querySelectorAll('.job-address, .job-boss-info, .job-search-scan, .more-job-btn, .job-detail-operate, .op-btn-like, .op-btn-chat').forEach(s => s.remove());
                  return (clone.innerText || clone.textContent || '').slice(0, 3000);
                }"""
            )
            import re
            text = re.sub(r'[\uE000-\uF8FF]', '', text or '')
            text = re.sub(r'\s+', ' ', text).strip()
            return text
        except Exception:
            return ""

    async def _goto_next_page(self) -> bool:
        page = self._page
        assert page
        try:
            ok = await page.evaluate(
                """() => {
                  const next = document.querySelector('.options-pages a:last-child, .pager .next:not(.disabled)');
                  if (next && !next.classList.contains('disabled')) { next.click(); return true; }
                  return false;
                }"""
            )
            if ok:
                await page.wait_for_load_state("domcontentloaded")
                await page.wait_for_timeout(1500)
            return bool(ok)
        except Exception:
            return False

    async def _scroll_list_for_more(self) -> None:
        """向下滚动列表容器，触发 BOSS 懒加载/无限滚动加载更多岗位。"""
        page = self._page
        assert page
        try:
            await page.evaluate(
                """() => {
                  const list = document.querySelector('.job-list-container, .recommend-job-list, .job-list-box');
                  if (list) list.scrollTo({top: list.scrollHeight, behavior: 'smooth'});
                  window.scrollTo({top: document.body.scrollHeight, behavior: 'smooth'});
                }"""
            )
            await page.wait_for_timeout(2000)
        except Exception:
            pass

    def _pick_greeting(self) -> Optional[str]:
        if not self.greetings: return None
        return random.choice(self.greetings)
