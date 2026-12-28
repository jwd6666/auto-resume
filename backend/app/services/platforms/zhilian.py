"""智联招聘自动化：登录引导 + 搜索列表 + 一键「立即投递」。

流程（参考开源项目的多平台思路，逻辑独立实现）：
- 登录：打开 zhaopin 首页停在登录页让用户扫码/账密登录，检测到登录态后继续；
- 每个子任务：导航到 sou 搜索页（带城市码）→ 搜索框输入关键词回车 → 等列表加载；
- 逐卡片找「立即投递」按钮 → 点击 → 处理确认弹窗/新开标签页 → 校验按钮态变为已投递；
- 翻页：点「下一页」直到禁用/达到子任务上限；
- 页面改版兜底：连续抓不到列表容器 → 推 error 状态 + dump 页面快照，绝不静默吞掉。

投递记录复用 greeted_jobs 表（job_key = 岗位详情链接），platform 由 task 决定。
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import List, Optional

from patchright.async_api import TimeoutError as PWTimeoutError

from ...core.config import (
    DEBUG_LOGS_DIR,
    DEFAULT_CLICK_DELAY_SECONDS,
    ZHILIAN_HOME,
    ZHILIAN_SOU_URL,
)
from ...core.logger import TaskLogger
from ...schemas.task import AIConfig, SubTask
from .. import storage
from .. import resume_catalog
from .base import (
    BasePlatformAutomator,
    LogPusher,
    StatusPusher,
)

# 智联招聘城市名 → jl 城市码（URL 路径段：/sou/jl{code}/）。
# 空字符串 = 全国（不带 jl 段）。
ZHILIAN_CITY_CODES = {
    "全国": "",
    "北京": "530", "上海": "538", "广州": "763", "深圳": "765",
    "杭州": "653", "天津": "537", "重庆": "545", "南京": "635",
    "苏州": "639", "武汉": "736", "成都": "801", "西安": "854",
    "长沙": "749", "郑州": "690", "合肥": "608", "济南": "656",
    "青岛": "703", "沈阳": "599", "大连": "600", "哈尔滨": "614",
    "长春": "603", "石家庄": "548", "太原": "560", "南昌": "675",
    "福州": "684", "厦门": "681", "宁波": "645", "无锡": "636",
    "佛山": "766", "东莞": "767", "珠海": "764", "惠州": "771",
    "昆明": "725", "贵阳": "717", "南宁": "708",
}


def _normalize_city(city: Optional[str]) -> str:
    """城市标准化：中文名 → 智联 jl 码。

    - 已经是智联合法数字码（3 位，且在码表里）→ 原样返回；
    - 其他平台的数字码（如 BOSS 的 100010000「全国」、101280100「深圳」）→ 按全国处理，
      否则会拼出 jl100010000 这种不存在的城市码，搜索直接空结果；
    - 不认识的中文名 → 全国。
    """
    if not city:
        return ""
    s = city.strip()
    if s.isdigit():
        return s if s in _VALID_CITY_CODES else ""
    if s.endswith("市"):
        s = s[:-1]
    return ZHILIAN_CITY_CODES.get(s, "")


def _build_sou_url(city: Optional[str]) -> str:
    code = _normalize_city(city)
    if code:
        return f"{ZHILIAN_SOU_URL}jl{code}/"
    return ZHILIAN_SOU_URL


# 智联合法城市码（3 位），用于拦截 BOSS 的 9 位城市码
_VALID_CITY_CODES = {v for v in ZHILIAN_CITY_CODES.values() if v}


def _matches_blacklist(text: str, blacklist: List[str]) -> bool:
    text = (text or "").lower()
    return any(kw.lower() in text for kw in blacklist if kw.strip())


# 登录/未登录 DOM 信号探测（返回可见的「登录入口」与「用户元素」）。
# 关键点：一律走 getComputedStyle + getBoundingClientRect 可见性判定——
# 智联登录后页面里仍残留隐藏的 no-login 节点（登录弹窗组件等），
# 只查「节点存在」会把已登录用户误判成未登录。
_LOGIN_PROBE_JS = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    try {
      const s = window.getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return s.display !== 'none' && s.visibility !== 'hidden'
        && parseFloat(s.opacity || '1') > 0.05 && r.width > 0 && r.height > 0;
    } catch (e) { return false; }
  };
  // 未登录标志：可见的「登录/注册」入口（精确匹配文案，避免误伤“招聘者登录”等长文案）
  const LOGIN_TEXTS = ['登录', '登 录', '登录/注册', '登录 / 注册', '注册/登录',
                       '注册 / 登录', '立即登录', '请登录', '点击登录'];
  let loginEntry = '';
  try {
    const el = Array.from(document.querySelectorAll('a, button, span, div, p'))
      .find(el => {
        const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
        return t && t.length <= 12 && LOGIN_TEXTS.includes(t) && vis(el);
      });
    if (el) loginEntry = (el.innerText || '').trim().slice(0, 20);
  } catch (e) {}
  // 已登录标志：可见的「用户名文本」元素。
  // 注意：不能只认 class 含 avatar/user 的元素——未登录首页也有大量
  // 职位发布者头像、APP 二维码等图标节点（class 含 avatar/user），
  // 会把未登录误判成已登录、导致登录窗口刚打开就被关闭。
  // 因此这里要求命中元素必须有非空短文本（用户名），且文本不含「登录/注册」
  // （排除"招聘者登录"等入口按钮误命中）。
  let userHit = '';
  try {
    const sel = "[class*='user-info'], [class*='userInfo'],"
      + " [class*='user-name'], [class*='userName'], [class*='nickname'],"
      + " [class*='header__user'], [class*='header__c-user'], img[src*='avatar']";
    const el = Array.from(document.querySelectorAll(sel)).find(el => {
      if (!vis(el)) return false;
      const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!t || t.length > 30) return false;
      if (/登录|注册/.test(t)) return false;
      return true;
    });
    if (el) userHit = String(el.className || el.tagName).slice(0, 80);
  } catch (e) {}
  return { loginEntry, userHit };
}
"""

# 投递工作流的「简历选择」区域——读取可选简历名称。
# 实测新版结构（jobs 详情投递弹窗）：
#   .a-modal.a-job-apply-workflow--attachment-select
#     .a-job-apply-workflow > .a-attachment-select
#       .a-attachment-select__item  (在线简历/附件简历，各含 .attachment-name)
#       .a-attachment-select__action-btn__default  (「每次投递默认发送该简历」复选框，不能点)
#       a.a-attachment-select__action-btn__delivery (「投递简历」确认按钮)
# 旧/其他形态兜底：.a-job-apply-resume-selection-panel 里的 .a-selector label。
_RESUME_ITEM_SEL = (
    ".a-attachment-select__item, .a-selector__content > label, .a-selector label, [class*='resume-item']"
)

_RESUME_LABELS_JS = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    try {
      const s = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
    } catch (e) { return false; }
  };
  const PANELS = ['[class*="attachment-select"]',
                  '[class*="apply-resume-selection-panel"]', '[class*="resume-selection"]'];
  const ITEM_SEL = ".a-attachment-select__item, .a-selector__content > label, .a-selector label, [class*='resume-item']";
  for (const psel of PANELS) {
    for (const panel of document.querySelectorAll(psel)) {
      if (!vis(panel)) continue;
      const nodes = Array.from(panel.querySelectorAll(ITEM_SEL))
        .filter(vis)
        // 排除「设为默认 / 每次投递默认发送」等复选框行，它们不是简历项
        .filter(n => !n.closest('[class*="__default"]'))
        .filter(n => !n.closest('[class*="action-btn"]'))
        .filter(n => !n.querySelector('input[type="checkbox"]'))
        .filter(n => !/设为默认|默认发送/.test(n.innerText || n.textContent || ''));
      const names = [];
      for (const n of nodes) {
        const nameEl = n.querySelector('.attachment-name, [class*="item__name"], [class*="resume-name"]');
        const t = ((nameEl && (nameEl.innerText || nameEl.textContent)) || n.innerText || '')
          .replace(/\s+/g, ' ').trim();
        if (!t || t.length > 80) continue;
        if (!names.includes(t)) names.push(t);
      }
      if (names.length) return names;
    }
  }
  return [];
}
"""

# 点击第 idx 个简历项，并回读是否真的被选中
_CLICK_RESUME_LABEL_JS = r"""
(idx) => {
  const vis = (el) => {
    if (!el) return false;
    try {
      const s = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
    } catch (e) { return false; }
  };
  const PANELS = ['[class*="attachment-select"]',
                  '[class*="apply-resume-selection-panel"]', '[class*="resume-selection"]'];
  const ITEM_SEL = ".a-attachment-select__item, .a-selector__content > label, .a-selector label, [class*='resume-item']";
  for (const psel of PANELS) {
    for (const panel of document.querySelectorAll(psel)) {
      if (!vis(panel)) continue;
      const nodes = Array.from(panel.querySelectorAll(ITEM_SEL))
        .filter(vis)
        .filter(n => !n.closest('[class*="__default"]'))
        .filter(n => !n.closest('[class*="action-btn"]'))
        .filter(n => !n.querySelector('input[type="checkbox"]'))
        .filter(n => !/设为默认|默认发送/.test(n.innerText || n.textContent || ''));
      const el = nodes[idx];
      if (!el) continue;
      el.scrollIntoView({block: 'center'});
      el.click();
      const input = el.querySelector('input');
      const active = !!(input && input.checked)
        || /is-active|checked|active|selected/i.test(el.className || '')
        || !!el.querySelector('.radio-checked, input:checked');
      return { ok: true, active, text: (el.innerText || '').replace(/\\s+/g, ' ').trim() };
    }
  }
  return { ok: false };
}
"""

# 点完等一会儿再回读选中态（Vue 的 class 更新有一帧延迟）
_RESUME_STATE_JS = r"""
(idx) => {
  const vis = (el) => {
    if (!el) return false;
    try {
      const s = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
    } catch (e) { return false; }
  };
  const PANELS = ['[class*="attachment-select"]',
                  '[class*="apply-resume-selection-panel"]', '[class*="resume-selection"]'];
  const ITEM_SEL = ".a-attachment-select__item, .a-selector__content > label, .a-selector label, [class*='resume-item']";
  for (const psel of PANELS) {
    for (const panel of document.querySelectorAll(psel)) {
      if (!vis(panel)) continue;
      const nodes = Array.from(panel.querySelectorAll(ITEM_SEL))
        .filter(vis)
        .filter(n => !n.closest('[class*="__default"]'))
        .filter(n => !n.closest('[class*="action-btn"]'))
        .filter(n => !n.querySelector('input[type="checkbox"]'))
        .filter(n => !/设为默认|默认发送/.test(n.innerText || n.textContent || ''));
      const el = nodes[idx];
      if (!el) return null;
      return {
        text: (el.innerText || '').replace(/\\s+/g, ' ').trim(),
        active: /is-active|checked|active|selected/i.test(el.className || '')
                || !!el.querySelector('.radio-checked, input:checked'),
        // 当前处于选中态的所有项，便于日志核对
        actives: nodes
          .filter(n => /is-active|checked|active|selected/i.test(n.className || '') || !!n.querySelector('.radio-checked, input:checked'))
          .map(n => (n.innerText || '').replace(/\\s+/g, ' ').trim()),
      };
    }
  }
  return null;
}
"""

# 关闭投递工作流弹窗（找不到目标简历时用，避免弹窗卡住后续岗位）
_CLOSE_WORKFLOW_JS = r"""
() => {
  const vis = (el) => {
    if (!el) return false;
    try {
      const s = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
    } catch (e) { return false; }
  };
  const SCOPES = ['[class*="apply-workflow"]', '[role="dialog"]', '[class*="modal"]'];
  for (const sel of SCOPES) {
    for (const c of document.querySelectorAll(sel)) {
      if (!vis(c)) continue;
      for (const el of c.querySelectorAll('button, a, [role="button"], [class*="close"]')) {
        const t = (el.innerText || el.textContent || '').trim();
        if (t !== '取消' && t !== '关闭' && t !== '暂不投递') continue;
        if (!vis(el)) continue;
        el.click();
        return t;
      }
    }
  }
  return '';
}
"""


class ZhilianAutomator(BasePlatformAutomator):
    """单个智联任务执行体。一次实例服务一个 task_id。"""

    PLATFORM = "zhilian"
    HOME_URL = ZHILIAN_HOME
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
        # 最近一次在弹窗里实际看到的简历标签（调试/日志用）
        self._last_resume_labels: List[str] = []
        # 已提示过「找不到配置的简历」的岗位键，避免每个岗位重复刷同一条错误
        self._resume_missing_logged: set = set()

    # ---------------- 平台契约 ----------------
    async def _is_logged_in(self) -> bool:
        """探测智联登录态（多信号 + 可见性判定，跨所有已打开标签页）。

        判定顺序（信号收集后统一裁决，避免单页残留节点一票否决）：
        1. 任一页面在 i.zhaopin.com（个人中心域名）→ 已登录；
        2. 任一页面探到可见用户元素（头像/用户名）→ 已登录；
        3. 任一页面探到可见「登录/注册」入口 → 未登录；
        4. DOM 无信号（骨架屏/改版）：cookie 里存在 token/userid 类会话 → 已登录；
        5. 全部探不到 → 未登录（宁可让用户多点一次登录，不误判已登录）。
        """
        pages = list(self._ctx.pages) if self._ctx else (
            [self._page] if self._page else []
        )

        # 信号收集后统一裁决：宁可多等用户一次登录，也不能误判已登录
        # （误判会导致登录窗口刚打开就被关闭，用户以为程序闪退）。
        # 同一页面同时出现「登录入口」和「用户元素」时，以登录入口为准。
        any_login_entry = False
        any_user_hit = False
        for page in pages:
            try:
                if "i.zhaopin.com" in (page.url or ""):
                    return True
                probe = await page.evaluate(_LOGIN_PROBE_JS)
            except Exception:
                continue
            if not isinstance(probe, dict):
                continue
            if probe.get("userHit"):
                any_user_hit = True
            if probe.get("loginEntry"):
                any_login_entry = True

        if any_login_entry:
            return False
        if any_user_hit:
            return True

        # DOM 全无信号：cookie 兜底（登录后智联会写会话 cookie）。
        # 必须排除 stoken：__zp_stoken__ 是风控/设备 token，未登录也会种下，
        # 按 "token" 模糊匹配会把它误判成登录态。
        try:
            if self._ctx:
                cookies = await self._ctx.cookies(
                    ["https://www.zhaopin.com", "https://i.zhaopin.com"]
                )
                for c in cookies:
                    name = (c.get("name") or "").lower()
                    if "stoken" in name:
                        continue
                    if "token" in name or "userid" in name or name == "zp_user":
                        return True
        except Exception:
            pass
        return False

    async def _on_ready(self) -> None:
        return None

    # ---------------- 简历目录 ----------------
    async def _on_logged_in(self) -> None:
        """登录成功后同步简历列表：已有缓存就不再重复跳转简历页。

        用户要求：自己的有了就行了 —— 缓存里有简历就直接用；没有（或上次抓到空）
        才去简历页抓一次。需要强制更新时在任务编辑页点「刷新简历列表」。
        """
        try:
            cached = resume_catalog.load_cache(self.PLATFORM, self.profile_key)
            if cached.get("items"):
                return
            res = await self.fetch_resumes()
            if res.get("items"):
                await self._log(
                    "INFO",
                    f"[简历] 已同步账号简历 {len(res['items'])} 份："
                    + " / ".join(it["name"] for it in res["items"][:5]),
                )
            elif res.get("hint"):
                await self._log("WARN", f"[简历] 未抓到简历列表：{res['hint']}")
        except Exception as e:
            await self._log("WARN", f"[简历] 同步简历列表失败（不影响投递）：{e}")

    async def fetch_resumes(self) -> dict:
        """用当前浏览器会话打开「我的简历」页，读出简历列表并写缓存。

        返回 ``{"items": [...], "fetched_at":..., "source": "browser", "hint": ...}``
        """
        ctx = self._ctx
        if not ctx:
            return {"items": [], "hint": "浏览器尚未启动"}
        page = await ctx.new_page()
        try:
            await page.goto(
                resume_catalog.ZHILIAN_RESUME_URL,
                wait_until="domcontentloaded",
                timeout=30_000,
            )
            await page.wait_for_timeout(2500)
            # 复用同一 profile 时有可能落到别的标签页/首页，确认真的在简历页再解析
            for _ in range(2):
                if "/resume" in (page.url or ""):
                    break
                await page.goto(
                    resume_catalog.ZHILIAN_RESUME_URL,
                    wait_until="domcontentloaded",
                    timeout=30_000,
                )
                await page.wait_for_timeout(2500)
            if "passport.zhaopin.com" in (page.url or ""):
                return {"items": [], "hint": "简历页被重定向到登录页，请重新登录后再刷新"}
            if "/resume" not in (page.url or ""):
                snap = await self._dump_other_page(page, "zhilian_resume_page_wrong_url")
                hint = f"简历页没打开（当前 {page.url}）"
                if snap:
                    hint += f"，已保存快照：{snap}"
                return resume_catalog.save_cache(self.PLATFORM, self.profile_key, [], "browser", hint)
            parsed = await resume_catalog.parse_resumes_from_page(page)
            items = parsed.get("items") or []
            hint = None if items else "简历页未解析到简历，已保存页面快照"
            if not items:
                snap = await self._dump_other_page(page, "zhilian_resume_page")
                if snap:
                    hint = f"简历页未解析到简历，已保存页面快照：{snap}"
            data = resume_catalog.save_cache(self.PLATFORM, self.profile_key, items, "browser", hint)
            return data
        finally:
            try:
                await page.close()
            except Exception:
                pass

    async def _dump_other_page(self, page, reason: str) -> Optional[str]:
        """把指定页面（非主页面）的 HTML 落盘，失败排查用。"""
        try:
            html = await page.content()
            out_dir = DEBUG_LOGS_DIR / self.PLATFORM
            out_dir.mkdir(parents=True, exist_ok=True)
            safe = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in reason)[:50] or "snapshot"
            fname = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}_{safe}.html"
            out = out_dir / fname
            out.write_text(html, encoding="utf-8")
            return str(out)
        except Exception:
            return None

    # ---------------- 主循环 ----------------
    async def _run_loop(self) -> None:
        """主循环：依次执行每个子任务（每条搜索条件独立次数）。"""
        total_sent = storage.count_greeted_today(self.task_id)
        await self._push_status("running", {"sent_today": total_sent})

        for sub_index, sub in enumerate(self.sub_tasks):
            if self._stop_event.is_set():
                return
            if self._daily_limit_hit:
                await self._log("ERROR", "智联服务端已限制今日投递，停止后续子任务")
                await self._push_status("finished", {"sent_today": total_sent, "reason": "zhilian_daily_limit"})
                return
            self._sub_index = sub_index
            self.filter = sub.filter

            sub_sent = storage.count_greeted_today(self.task_id, sub_index=sub_index)
            await self._log(
                "INFO",
                f"=== 开始子任务 {sub_index + 1}/{len(self.sub_tasks)}：{sub.filter.keyword} "
                f"(目标 {sub.limit}，今日已 {sub_sent}) ==="
            )

            # 进入搜索页并输入关键词
            if not await self._search_keyword(sub.filter.keyword, sub.filter.city):
                continue

            empty_rounds = 0
            page_no = 1
            while not self._stop_event.is_set():
                await self._pause_event.wait()

                if self._daily_limit_hit:
                    await self._log("ERROR", "智联已达投递上限，任务终止，明日再试")
                    await self._push_status("finished", {"sent_today": total_sent, "reason": "zhilian_daily_limit"})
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
                    await self._log("WARN", f"本页未发现岗位卡片（{empty_rounds}/3）")
                    # 页面改版兜底：连续抓不到列表，落快照 + 明确报错，不静默吞掉
                    if empty_rounds == 1:
                        snap = await self.dump_page_snapshot("zhilian_list_missing")
                        if snap:
                            await self._log("WARN", f"[诊断] 已保存页面快照：{snap}")
                    if empty_rounds >= 3:
                        await self._log(
                            "ERROR",
                            f"连续 {empty_rounds} 轮未找到智联岗位列表（页面可能改版或触发风控），子任务终止",
                        )
                        await self._push_status("error", {
                            "msg": "未找到智联岗位列表（可能页面改版/风控），已保存页面快照",
                        })
                        return
                    if not await self._goto_next_page():
                        break
                    page_no += 1
                    continue
                empty_rounds = 0

                sent_this_round = 0
                for card in cards:
                    if self._stop_event.is_set():
                        return
                    await self._pause_event.wait()
                    if self._daily_limit_hit:
                        break
                    if sub_sent >= sub.limit or total_sent >= self.daily_limit:
                        break
                    ok = await self._try_apply_card(card)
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

                if sent_this_round > 0:
                    if not await self._goto_next_page():
                        await self._log("INFO", "已到末页，子任务结束")
                        break
                    page_no += 1
                else:
                    # 本页全部跳过（已投递/黑名单）：翻下一页找新岗位，翻不动就结束
                    if not await self._goto_next_page():
                        await self._log("INFO", "本页无新岗位且已到末页，子任务结束")
                        break
                    page_no += 1
                if page_no > 50:
                    await self._log("INFO", "已达 50 页上限，子任务结束")
                    break

        await self._log("SUCCESS", "所有子任务完成")
        await self._push_status("finished", {"sent_today": total_sent})

    # ---------------- 搜索 ----------------
    async def _search_keyword(self, keyword: str, city: Optional[str]) -> bool:
        """进入搜索页 → 输入关键词 → 回车 → 等列表容器出现。"""
        page = self._page
        assert page
        url = _build_sou_url(city)
        # 跨平台城市码（BOSS 9 位码）会被当作全国：日志说清楚，避免用户以为城市没生效
        raw = (city or "").strip()
        if raw.isdigit() and not _normalize_city(city):
            await self._log(
                "WARN", f"城市码 {raw} 不是智联城市码（多为 BOSS 的城市码），本次按全国搜索"
            )
        await self._log("INFO", f"跳转到智联搜索页：{url}")
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        except Exception as e:
            await self._log("WARN", f"搜索页加载较慢（{e}），继续等待...")
        await page.wait_for_timeout(2000)

        # 未登录会被重定向到登录页：明确提示，别在登录页里硬找搜索框
        if "passport.zhaopin.com" in (page.url or "") or "login" in (page.url or ""):
            await self._log("WARN", "检测到搜索页被重定向到登录页，请先完成登录")
            await self._push_status("awaiting_login", {"msg": "请在浏览器中完成智联登录"})
            await self._wait_for_login()
            self._mark_login_success()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            except Exception:
                pass
            await page.wait_for_timeout(2000)

        # 搜索框输入关键词（多候选选择器）
        filled = await page.evaluate(
            """(kw) => {
              const SELS = [
                "input[placeholder*='职位']", "input[placeholder*='岗位']",
                "input[name='kw']", "input[class*='search']", "input[class*='sou']", "input[type='text']",
              ];
              for (const sel of SELS) {
                const inp = document.querySelector(sel);
                if (inp && !inp.disabled && inp.offsetParent !== null) {
                  inp.scrollIntoView({block: 'center'});
                  inp.focus();
                  // 原生 setter 触发 React 受控组件更新
                  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                  setter.call(inp, kw);
                  inp.dispatchEvent(new Event('input', {bubbles: true}));
                  return sel;
                }
              }
              return null;
            }""",
            keyword,
        )
        if not filled:
            await self._log("ERROR", f"未找到智联搜索输入框，无法搜索「{keyword}」")
            snap = await self.dump_page_snapshot("zhilian_search_input_missing")
            if snap:
                await self._log("WARN", f"[诊断] 已保存页面快照：{snap}")
            return False
        await page.wait_for_timeout(500)
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(2500)

        # 等列表容器（新版 .job-card / 旧版 .joblist-box__item / 列表面板）
        try:
            await page.wait_for_selector(
                "div.job-card, div.joblist-box__item, div.job-list-panel",
                timeout=15_000,
            )
        except PWTimeoutError:
            snap = await self.dump_page_snapshot("zhilian_list_timeout")
            if snap:
                await self._log("WARN", f"[诊断] 搜索后未见岗位列表，已保存页面快照：{snap}")
        return True

    # ---------------- 列表抓取与投递 ----------------
    async def _collect_cards(self) -> List[dict]:
        """抓取智联搜索列表的岗位卡片。

        新版列表（jobs-split-page）：左侧 .job-card 卡片，无独立「立即投递」按钮，
        点击卡片 → 右侧详情面板出现「立即投递」；
        旧版列表：.joblist-box__item 卡片自带投递按钮。两种布局都支持。
        """
        page = self._page
        assert page
        try:
            await page.wait_for_selector(
                "div.job-card, div.joblist-box__item, div.job-list-panel",
                timeout=10_000,
            )
        except PWTimeoutError:
            return []

        cards = await page.evaluate(
            """() => {
              // 新版：job-card 卡片 + 右侧详情
              const newItems = Array.from(document.querySelectorAll('div.job-card'));
              if (newItems.length) {
                return newItems.map((el, i) => {
                  const title = (el.querySelector('.job-card__title-main')?.innerText || '').trim();
                  const company = (el.querySelector('.job-card__company-name')?.innerText || '').trim();
                  const salary = (el.querySelector('.job-card__salary')?.innerText || '').trim();
                  const text = (el.innerText || '').replace(/\\s+/g, ' ');
                  const applied = /已投递|已申请/.test(text);
                  return { idx: i, title, company, salary, href: '', btnText: '', applied, layout: 'card' };
                }).filter(c => c.title);
              }

              // 旧版：joblist-box__item
              const oldItems = Array.from(document.querySelectorAll('div.joblist-box__item'));
              return oldItems.map((el, i) => {
                const link = el.querySelector('a.jobinfo__name, a[class*="jobinfo__name"]');
                const title = (el.querySelector('a.jobinfo__name, [class*="jobinfo__name"]')?.innerText || '').trim();
                const company = (el.querySelector('div.companyinfo__name, [class*="companyinfo__name"]')?.innerText || '').trim();
                const salary = (el.querySelector('p.jobinfo__salary, [class*="jobinfo__salary"]')?.innerText || '').trim();
                const href = link?.getAttribute('href') || '';
                const btn = el.querySelector('button.collect-and-apply__btn, [class*="collect-and-apply"]');
                const btnText = (btn?.innerText || '').trim();
                const applied = /已投递|已申请/.test(btnText);
                return { idx: i, title, company, salary, href, btnText, applied, layout: 'old' };
              }).filter(c => c.title || c.href);
            }"""
        )
        cards = cards or []
        await self._log("INFO", f"列表抓到 {len(cards)} 个岗位")
        return cards

    async def _try_apply_card(self, card: dict) -> bool:
        """对单个岗位：过滤 → 点击投递 → 处理弹窗 → 校验投递成功。

        新版分栏布局走 _apply_card_layout（点卡片 → 右侧详情「立即投递」），
        旧版列表走卡片内的「立即投递」按钮。
        """
        page = self._page
        assert page
        title = card.get("title") or ""
        company = card.get("company") or ""
        href = card.get("href") or ""
        # 新版列表卡片没有链接，用「标题|公司」做稳定键
        key = (href.split("?")[0].rstrip("/") if href else f"{title}|{company}".strip("|"))
        if not key:
            return False
        if card.get("applied"):
            await self._log("INFO", f"[跳过-已投递] {title} @ {company}")
            return False
        if self._already_done_today(key):
            await self._log("INFO", f"[跳过-本地已记录] {title} @ {company}")
            return False
        if _matches_blacklist(f"{title} {company}", self.filter.exclude_keywords):
            await self._log("INFO", f"[跳过-黑名单] {title} @ {company}")
            return False

        # 新版分栏布局：点卡片 → 右侧详情 → 点详情里的「立即投递」
        if card.get("layout") == "card":
            return await self._apply_card_layout(card, key, title, company)

        # 1. 定位该卡片的「立即投递」按钮并点击
        clicked = await page.evaluate(
            """(idx) => {
              const items = document.querySelectorAll('div.joblist-box__item');
              const el = items[idx];
              if (!el) return { ok: false, reason: 'card-missing' };
              const btns = el.querySelectorAll('button, a, [role="button"]');
              for (const b of btns) {
                const t = (b.innerText || b.textContent || '').trim();
                if (t === '立即投递' || t === '投递简历') {
                  const cls = b.className || '';
                  if (/(disabled|disable)/i.test(cls) || b.disabled) return { ok: false, reason: 'btn-disabled' };
                  b.scrollIntoView({block: 'center'});
                  b.click();
                  return { ok: true, text: t };
                }
              }
              return { ok: false, reason: 'btn-missing' };
            }""",
            card.get("idx", -1),
        )
        if not clicked or not clicked.get("ok"):
            reason = clicked.get("reason") if clicked else "?"
            await self._log("INFO", f"[跳过] 未找到可点的「立即投递」（{reason}）：{title} @ {company}")
            return False

        await self._log("INFO", f"[投递] 点击「{clicked.get('text')}」：{title} @ {company}")
        await page.wait_for_timeout(1500)

        # 2. 处理投递确认弹窗（选择简历/确认投递/相似职位推荐）
        applied = await self._handle_apply_dialog()
        if not applied:
            # 弹窗没确认成功：校验按钮态是否已翻转为「已投递」
            applied = await self._check_card_applied(card)

        if not applied:
            await self._log("WARN", f"[投递失败] 未能确认投递结果：{title} @ {company}（可能需要先在智联上传简历）")
            return False

        storage.mark_greeted(
            self.task_id, key, title, company,
            datetime.now().isoformat(timespec="seconds"),
            sub_index=self._sub_index,
            jd_text="",
            platform=self.PLATFORM,
        )
        await self._log("SUCCESS", f"[已投递] {title} @ {company}")
        return True

    async def _detail_state(self) -> dict:
        """读取右侧详情面板状态：岗位标题 / 投递按钮文案与禁用态。"""
        page = self._page
        assert page
        try:
            return await page.evaluate(
                """() => {
                  const tt = document.querySelector('.job-detail-summary__title-text');
                  let t = '';
                  if (tt) {
                    t = (tt.innerText || '').trim();
                  } else {
                    const wrap = document.querySelector('.job-detail-summary__title');
                    if (wrap) t = (wrap.innerText || '').trim();
                  }
                  // 标题容器偶尔会把薪资一起带出来，清掉再比对
                  t = t.replace(/\\s*\\d[\\d.]*\\s*-\\s*\\d[\\d.]*(万|千|元)[^\\s]*.*$/, '').trim();
                  const btn = document.querySelector('.job-detail-summary__apply, .job-apply-button');
                  const btnText = (btn?.innerText || '').trim();
                  const cls = (btn?.className || '');
                  const disabled = !!btn && (btn.disabled === true || /disabled|a--disabled/i.test(cls));
                  return { title: t, btnText, disabled, hasBtn: !!btn };
                }"""
            ) or {}
        except Exception:
            return {}

    async def _apply_card_layout(self, card: dict, key: str, title: str, company: str) -> bool:
        """新版分栏布局投递：点卡片选中 → 校验右侧详情 → 点详情「立即投递」→ 处理工作流弹窗。"""
        page = self._page
        assert page
        idx = card.get("idx", -1)
        before_url = page.url or ""

        clicked = await page.evaluate(
            """(idx) => {
              const items = document.querySelectorAll('div.job-card');
              const el = items[idx];
              if (!el) return false;
              const target = el.querySelector('.job-card__title-main') || el;
              target.scrollIntoView({block: 'center'});
              // 优先点标题区（点击监听通常挂在标题/卡片根上），事件冒泡到卡片
              target.dispatchEvent(new MouseEvent('click', {bubbles: true}));
              if (!el.classList.contains('job-card--active')) el.click();
              return true;
            }""",
            idx,
        )
        if not clicked:
            await self._log("INFO", f"[跳过] 岗位卡片已不存在：{title} @ {company}")
            return False
        await page.wait_for_timeout(1500)

        # 个别情况下点卡片会跳去独立详情页：退回列表，避免后续操作错位
        if before_url and page.url != before_url and "/sou" not in (page.url or ""):
            await self._log("INFO", f"[跳过] 点击岗位跳转到详情页，已返回列表：{title}")
            try:
                await page.go_back(wait_until="domcontentloaded", timeout=15_000)
            except Exception:
                pass
            await page.wait_for_timeout(1500)
            return False

        state = await self._detail_state()
        if not state.get("hasBtn"):
            await self._log("INFO", f"[跳过] 右侧详情未出现投递按钮：{title} @ {company}")
            return False

        # 详情标题与卡片标题不一致 → 详情没切换成功，宁可不投也不投错岗位
        detail_title = (state.get("title") or "").replace(" ", "")
        card_title = (title or "").replace(" ", "")
        if detail_title and card_title and detail_title not in card_title and card_title not in detail_title:
            await self._log(
                "WARN", f"[跳过] 详情岗位与卡片不匹配（{detail_title} ≠ {card_title}），避免投错"
            )
            return False

        btn_text = state.get("btnText") or ""
        if "已投递" in btn_text or "已申请" in btn_text:
            await self._log("INFO", f"[跳过-已投递] {title} @ {company}")
            return False
        if state.get("disabled"):
            await self._log("INFO", f"[跳过] 详情「{btn_text or '立即投递'}」按钮不可点：{title} @ {company}")
            return False

        clicked = await page.evaluate(
            """() => {
              const btn = document.querySelector('.job-detail-summary__apply, .job-apply-button');
              if (!btn) return { ok: false, reason: 'btn-missing' };
              const t = (btn.innerText || '').trim();
              if (/已投递|已申请/.test(t)) return { ok: false, reason: 'already' };
              btn.scrollIntoView({block: 'center'});
              btn.click();
              return { ok: true, text: t };
            }"""
        )
        if not clicked or not clicked.get("ok"):
            reason = (clicked or {}).get("reason", "?")
            await self._log("INFO", f"[跳过] 详情「立即投递」不可点（{reason}）：{title} @ {company}")
            return False

        await self._log("INFO", f"[投递] 点击「{clicked.get('text') or '立即投递'}」：{title} @ {company}")
        await page.wait_for_timeout(1500)

        applied = await self._handle_apply_dialog()
        if not applied and not self.resume_name:
            # 再确认一次：部分弹窗需要先选简历再点确认，第二次能点中
            # （指定了简历时不重试：没命中应直接跳过该岗位，不能来回点确认）
            applied = await self._handle_apply_dialog()
        if not applied:
            st = await self._detail_state()
            t = st.get("btnText") or ""
            applied = "已投递" in t or "已申请" in t

        if not applied:
            await self._log("WARN", f"[投递失败] 未能确认投递结果：{title} @ {company}（可能需要先在智联上传简历）")
            return False

        storage.mark_greeted(
            self.task_id, key, title, company,
            datetime.now().isoformat(timespec="seconds"),
            sub_index=self._sub_index,
            jd_text="",
            platform=self.PLATFORM,
        )
        await self._log("SUCCESS", f"[已投递] {title} @ {company}")
        return True

    async def _handle_apply_dialog(self) -> bool:
        """处理点击「立即投递」后的确认弹窗。

        实测新版投递弹窗（社会招聘）：
          .a-modal.a-job-apply-workflow--attachment-select
            header「请选择要投递的简历」
            .a-attachment-select__item（在线简历 / 附件简历，单选，选中态 is-active + radio-checked）
            「每次投递默认发送该简历」复选框（绝不点）
            a__delivery「投递简历」确认按钮
        旧版/其他形态：.a-job-apply-resume-selection-panel 的 .a-selector label。
        规则：选不中指定简历就关弹窗跳过，绝不确认；相似职位一律不投；新开标签页一律关闭。
        """
        page = self._page
        assert page
        applied = False

        # 0. 上限检测（页面内提示容器）
        try:
            limited = await page.evaluate(
                """() => {
                  const el = document.querySelector('div.a-job-apply-workflow, [class*="apply-workflow"]');
                  if (!el) return null;
                  const t = (el.innerText || '').trim();
                  if (t && t.includes('达到上限')) return t.replace(/\\s+/g, ' ').slice(0, 120);
                  return null;
                }"""
            )
            if limited and not self._daily_limit_hit:
                self._daily_limit_hit = True
                await self._log("ERROR", f"智联已达每日投递上限：{limited}")
                return False
        except Exception:
            pass

        # 1. 工作流弹窗：按任务配置选简历（空配置=沿用第一份）；绝不勾「设为默认简历」
        try:
            labels = await page.evaluate(_RESUME_LABELS_JS) or []
            self._last_resume_labels = [str(x) for x in labels]
            if self._last_resume_labels:
                # 弹窗里的标签才是投递时真正可选的简历：写回缓存，任务编辑页就能选到准确名称
                try:
                    cached = resume_catalog.load_cache(self.PLATFORM, self.profile_key).get("items") or []
                    merged = resume_catalog.merge_labels(cached, self._last_resume_labels)
                    if merged != cached:
                        resume_catalog.save_cache(self.PLATFORM, self.profile_key, merged, "apply_dialog", None)
                except Exception:
                    pass

                idx = resume_catalog.pick_index(self._last_resume_labels, self.resume_name)
                if idx is None:
                    idx = 0
                    await self._log(
                        "INFO",
                        f"[简历] 任务未指定简历，使用弹窗第一份：{self._last_resume_labels[0]}",
                    )
                elif idx < 0 and len(self._last_resume_labels) == 1:
                    # 只有一份简历：不存在投错风险，直接用
                    idx = 0
                    await self._log(
                        "WARN",
                        f"[简历] 未匹配到「{self.resume_name}」，账号只有一份简历，直接使用：{self._last_resume_labels[0]}",
                    )
                elif idx < 0:
                    await self._log(
                        "ERROR",
                        f"[简历] 弹窗里没有任务指定的简历「{self.resume_name}」，"
                        f"可选：{' / '.join(self._last_resume_labels[:8])}；本岗位跳过（不回落默认简历）",
                    )
                    try:
                        closed = await page.evaluate(_CLOSE_WORKFLOW_JS)
                        if closed:
                            await page.wait_for_timeout(600)
                    except Exception:
                        pass
                    return False
                else:
                    await self._log(
                        "INFO",
                        f"[简历] 使用指定简历：{self._last_resume_labels[idx]}",
                    )

                picked = await page.evaluate(_CLICK_RESUME_LABEL_JS, idx)
                if not picked or not picked.get("ok"):
                    await self._log("WARN", "[简历] 简历项点选失败")
                    if self.resume_name:
                        # 指定了简历却没点上：宁可不投，绝不用站点默认简历投出去
                        try:
                            closed = await page.evaluate(_CLOSE_WORKFLOW_JS)
                            if closed:
                                await page.wait_for_timeout(600)
                        except Exception:
                            pass
                        await self._log("ERROR", "[简历] 因无法选中指定简历，本岗位跳过（不确认投递）")
                        return False
                else:
                    # class 更新有一帧延迟，等一会儿再回读真实选中态
                    await page.wait_for_timeout(700)
                    st = await page.evaluate(_RESUME_STATE_JS, idx) or {}
                    if not st.get("active"):
                        retry = await page.evaluate(_CLICK_RESUME_LABEL_JS, idx)
                        await page.wait_for_timeout(700)
                        st = await page.evaluate(_RESUME_STATE_JS, idx) or {}
                    if st.get("active"):
                        await self._log("INFO", f"[简历] 已选中：{st.get('text') or self._last_resume_labels[idx]}")
                    else:
                        await self._log(
                            "WARN",
                            f"[简历] 点选「{self._last_resume_labels[idx]}」后选中态未生效"
                            f"（当前选中：{' / '.join(st.get('actives') or []) or '未知'}）",
                        )
                        if self.resume_name:
                            try:
                                closed = await page.evaluate(_CLOSE_WORKFLOW_JS)
                                if closed:
                                    await page.wait_for_timeout(600)
                            except Exception:
                                pass
                            await self._log("ERROR", "[简历] 选中态没切换成功，本岗位跳过（不确认投递）")
                            return False
        except Exception as e:
            await self._log("WARN", f"[简历] 选择简历时出错（继续尝试确认）：{e}")

        # 2. 人机验证/未登录：明确提示，别继续硬点
        try:
            blocked = await page.evaluate(
                """() => {
                  const t = (document.body.innerText || '');
                  if (/请完成验证|拖动滑块|安全验证|访问过于频繁/.test(t)) return 'verify';
                  if (/请先登录|登录后即可投递/.test(t)) return 'login';
                  return '';
                }"""
            )
            if blocked == "verify":
                await self._log("ERROR", "智联触发人机验证，请在浏览器中手动完成后再继续")
                return False
            if blocked == "login":
                await self._log("WARN", "智联提示未登录，请在浏览器中完成登录")
                return False
        except Exception:
            pass

        # 3. 确认投递：只点确认类按钮，绝不点「相似职位/取消/关闭」
        try:
            confirmed = await page.evaluate(
                """() => {
                  const SCOPES = ['[class*="apply-workflow"]', '[role="dialog"]',
                                  '[class*="modal"]', '[class*="dialog"]', '[class*="popover"]'];
                  const TARGETS = ['确认投递', '立即投递', '确认申请', '确定投递',
                                    '投递简历', '继续投递', '确认', '确定'];
                  for (const sel of SCOPES) {
                    for (const c of document.querySelectorAll(sel)) {
                      for (const el of c.querySelectorAll('button, a, [role="button"]')) {
                        const t = (el.innerText || el.textContent || '').trim();
                        if (!t || /取消|关闭|相似职位|再看看/.test(t)) continue;
                        if (!TARGETS.includes(t)) continue;
                        const cls = el.className || '';
                        if (/(disabled|disable)/i.test(cls) || el.disabled) continue;
                        el.scrollIntoView({block: 'center'});
                        el.click();
                        return t;
                      }
                    }
                  }
                  return null;
                }"""
            )
            if confirmed:
                await self._log("INFO", f"[投递] 已点击确认弹窗：「{confirmed}」")
                await page.wait_for_timeout(1500)
                applied = True
            elif self._last_resume_labels:
                # 弹窗开着却没有确认按钮：多半是改版或需要额外步骤，必须留下痕迹
                await self._log(
                    "WARN",
                    "[投递] 投递弹窗已打开但未找到确认按钮，可能界面改版（已选简历，未确认）",
                )
        except Exception:
            pass

        # 2. 新开标签页（投递结果页/相似职位页）：读结果后关闭，绝不在新页里点「投递」加投
        ctx = self._ctx
        if ctx:
            for p in list(ctx.pages):
                if p is page:
                    continue
                try:
                    if "zhaopin.com" not in (p.url or ""):
                        continue
                    text = await p.evaluate(
                        "() => (document.body.innerText || '').slice(0, 800)"
                    )
                    if "达到上限" in text and not self._daily_limit_hit:
                        self._daily_limit_hit = True
                        await self._log("ERROR", f"智联已达每日投递上限（投递弹窗页）：{text[:80]}")
                    if "投递成功" in text or "申请成功" in text:
                        applied = True
                    await p.close()
                    await page.wait_for_timeout(500)
                except Exception:
                    continue

        # 3. 页面内出现「投递成功」类文案 → 成功
        try:
            ok_text = await page.evaluate(
                """() => {
                  const SCOPES = ['[class*="apply-success"]', '[class*="success-message"]',
                                  '[class*="apply-workflow"]'];
                  for (const s of SCOPES) {
                    for (const el of document.querySelectorAll(s)) {
                      const t = (el.innerText || '').trim();
                      if (/投递成功|申请成功|投递完成|已投递/.test(t)) return true;
                    }
                  }
                  const t = (document.body.innerText || '').slice(0, 3000);
                  return /投递成功|申请成功|投递完成/.test(t);
                }"""
            )
            if ok_text:
                applied = True
        except Exception:
            pass

        # 4. 关闭可能的推荐弹窗（相似职位）：点关闭按钮，不投相似职位
        try:
            closed = await page.evaluate(
                """() => {
                  const SELS = ['[class*="close"]', '[aria-label="Close"]', '[title="close-icon"]',
                                'img[title="close-icon"]'];
                  // 只在弹窗层里找关闭按钮，避免误点页面元素
                  const SCOPES = ['[role="dialog"]', '[class*="modal"]', '[class*="dialog"]'];
                  for (const s of SCOPES) {
                    for (const c of document.querySelectorAll(s)) {
                      for (const sel of SELS) {
                        const el = c.querySelector(sel);
                        if (el) { el.click(); return true; }
                      }
                    }
                  }
                  return false;
                }"""
            )
            if closed:
                await page.wait_for_timeout(800)
        except Exception:
            pass

        return applied

    async def _check_card_applied(self, card: dict) -> bool:
        """校验投递状态：新版看右侧详情按钮，旧版看卡片按钮。"""
        if card.get("layout") == "card":
            state = await self._detail_state()
            t = state.get("btnText") or ""
            return "已投递" in t or "已申请" in t
        page = self._page
        assert page
        try:
            state = await page.evaluate(
                """(idx) => {
                  const items = document.querySelectorAll('div.joblist-box__item');
                  const el = items[idx];
                  if (!el) return null;
                  const btn = el.querySelector('button.collect-and-apply__btn, [class*="collect-and-apply"]');
                  if (!btn) return null;
                  const t = (btn.innerText || btn.textContent || '').trim();
                  const cls = btn.className || '';
                  return { text: t, appliedClass: /applied|delivered|已投递|已申请/.test(t + ' ' + cls) };
                }""",
                card.get("idx", -1),
            )
            return bool(state and state.get("appliedClass"))
        except Exception:
            return False

    # ---------------- 翻页 ----------------
    async def _goto_next_page(self) -> bool:
        """翻页：iView 分页器 / 旧版 soupager / 列表滚动加载，任一成功即 True。"""
        page = self._page
        assert page

        # 1) 分页按钮（新版智联用 iView：.ivu-page-next，禁用态在 li 上）
        try:
            ok = await page.evaluate(
                """() => {
                  // iView 下一页
                  for (const b of document.querySelectorAll('.ivu-page-next, .ivu-page-prev + .ivu-page-next')) {
                    const cls = (b.className || '') + ' ' + ((b.parentElement && b.parentElement.className) || '');
                    if (/disabled/i.test(cls)) continue;
                    b.scrollIntoView({block: 'center'});
                    b.dispatchEvent(new MouseEvent('click', {bubbles: true}));
                    return true;
                  }
                  // 旧版 soupager / 通用「下一页」
                  for (const b of document.querySelectorAll('a.soupager__btn, [class*="soupager"] a, [class*="pager"] a, button')) {
                    const t = (b.innerText || b.textContent || '').trim();
                    if (t !== '下一页' && t !== '>') continue;
                    const cls = b.className || '';
                    if (/disable/i.test(cls) || b.hasAttribute('disabled')) continue;
                    b.scrollIntoView({block: 'center'});
                    b.click();
                    return true;
                  }
                  return false;
                }"""
            )
            if ok:
                await page.wait_for_timeout(2500)
                return True
        except Exception:
            pass

        # 2) 无分页按钮：滚动左侧列表触发加载更多，卡片变多就算翻页成功
        try:
            before = await page.evaluate("() => document.querySelectorAll('div.job-card').length")
            await page.evaluate(
                """() => {
                  const box = document.querySelector('.jobs-list-sort-scroll, .job-list-panel');
                  if (box) box.scrollTop = box.scrollHeight;
                  window.scrollTo(0, document.body.scrollHeight);
                }"""
            )
            await page.wait_for_timeout(2000)
            after = await page.evaluate("() => document.querySelectorAll('div.job-card').length")
            if after and before and after > before:
                return True
        except Exception:
            pass
        return False
