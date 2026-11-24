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
    DEFAULT_CLICK_DELAY_SECONDS,
    ZHILIAN_HOME,
    ZHILIAN_SOU_URL,
)
from ...core.logger import TaskLogger
from ...schemas.task import AIConfig, SubTask
from .. import storage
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
    """城市标准化：空 / 中文名 → 智联 jl 码。已经是数字码就原样返回；不认识 → 全国。"""
    if not city:
        return ""
    s = city.strip()
    if s.isdigit():
        return s
    return ZHILIAN_CITY_CODES.get(s, "")


def _build_sou_url(city: Optional[str]) -> str:
    code = _normalize_city(city)
    if code:
        return f"{ZHILIAN_SOU_URL}jl{code}/"
    return ZHILIAN_SOU_URL


def _matches_blacklist(text: str, blacklist: List[str]) -> bool:
    text = (text or "").lower()
    return any(kw.lower() in text for kw in blacklist if kw.strip())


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
        )

    # ---------------- 平台契约 ----------------
    async def _is_logged_in(self) -> bool:
        """探测智联登录态：URL 跳到 i.zhaopin.com 视为已登录；
        页面上还有「登录」入口按钮则视为未登录；都没有用户元素时按智联首页行为兜底。"""
        page = self._page
        if not page:
            return False
        try:
            url = page.url or ""
            if "i.zhaopin.com" in url:
                return True
            # 未登录入口（首页右上角「登录/注册」）
            no_login = await page.query_selector(
                "a.home-header__c-no-login, [class*='no-login']"
            )
            if no_login is not None:
                return False
            user = await page.query_selector(
                ".user-info, .user-name, .username-text, [class*='user-info']"
            )
            if user is not None:
                return True
            # 无登录按钮也无用户元素：智联登录后首页常无独立用户节点，按已登录处理
            return "zhaopin.com" in url
        except Exception:
            return False

    async def _on_ready(self) -> None:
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

        # 等列表容器
        try:
            await page.wait_for_selector(
                "div.joblist-box__item, div.positionlist, [class*='joblist-box']", timeout=15_000
            )
        except PWTimeoutError:
            snap = await self.dump_page_snapshot("zhilian_list_timeout")
            if snap:
                await self._log("WARN", f"[诊断] 搜索后未见岗位列表，已保存页面快照：{snap}")
        return True

    # ---------------- 列表抓取与投递 ----------------
    async def _collect_cards(self) -> List[dict]:
        """抓取智联搜索列表的岗位卡片：标题/公司/链接/是否已投递。"""
        page = self._page
        assert page
        try:
            await page.wait_for_selector(
                "div.joblist-box__item, div.positionlist, [class*='joblist-box']", timeout=10_000
            )
        except PWTimeoutError:
            return []

        cards = await page.evaluate(
            """() => {
              const items = Array.from(document.querySelectorAll('div.joblist-box__item'));
              return items.map((el, i) => {
                const link = el.querySelector('a.jobinfo__name, a[class*="jobinfo__name"]');
                const title = (el.querySelector('a.jobinfo__name, [class*="jobinfo__name"]')?.innerText || '').trim();
                const company = (el.querySelector('div.companyinfo__name, [class*="companyinfo__name"]')?.innerText || '').trim();
                const salary = (el.querySelector('p.jobinfo__salary, [class*="jobinfo__salary"]')?.innerText || '').trim();
                const href = link?.getAttribute('href') || '';
                // 投递按钮：立即投递 / 已投递（按钮态）
                const btn = el.querySelector('button.collect-and-apply__btn, [class*="collect-and-apply"]');
                const btnText = (btn?.innerText || '').trim();
                const applied = /已投递|已申请/.test(btnText);
                return { idx: i, title, company, salary, href, btnText, applied };
              }).filter(c => c.title || c.href);
            }"""
        )
        cards = cards or []
        await self._log("INFO", f"列表抓到 {len(cards)} 个岗位")
        return cards

    async def _try_apply_card(self, card: dict) -> bool:
        """对单个岗位：过滤 → 定位卡片「立即投递」按钮 → 点击 → 处理弹窗 → 校验投递成功。"""
        page = self._page
        assert page
        title = card.get("title") or ""
        company = card.get("company") or ""
        href = card.get("href") or ""
        key = (href or title).split("?")[0].rstrip("/")

        if not key:
            return False
        if card.get("applied"):
            await self._log("INFO", f"[跳过-已投递] {title} @ {company}")
            return False
        if storage.has_greeted_today(self.task_id, key):
            await self._log("INFO", f"[跳过-本地已记录] {title} @ {company}")
            return False
        if _matches_blacklist(f"{title} {company}", self.filter.exclude_keywords):
            await self._log("INFO", f"[跳过-黑名单] {title} @ {company}")
            return False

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
        )
        await self._log("SUCCESS", f"[已投递] {title} @ {company}")
        return True

    async def _handle_apply_dialog(self) -> bool:
        """处理点击「立即投递」后的确认弹窗。

        智联已知弹窗形态：
          A. 确认投递弹窗：含「确认投递 / 投递简历 / 确定」按钮 → 点它；
          B. 相似职位推荐弹窗：全选 + 投递按钮 → 只关闭，不自动加投（避免超范围投递）；
          C. 简历选择弹窗（首次投递）：选默认简历 → 确认；
          D. 达到上限提示：含「达到上限」文案 → 置 _daily_limit_hit。
        新开标签页一律关闭。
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

        # 1. 页面内确认弹窗：只点「确认投递/投递简历/立即投递/确定」，跳过「相似职位」类按钮
        try:
            confirmed = await page.evaluate(
                """() => {
                  const SCOPES = ['[role="dialog"]', '.modal', '[class*="modal"]',
                                  '[class*="dialog"]', '[class*="popover"]', '[class*="apply-workflow"]'];
                  const TARGETS = ['确认投递', '投递简历', '确认申请', '确定投递'];
                  for (const sel of SCOPES) {
                    for (const c of document.querySelectorAll(sel)) {
                      for (const el of c.querySelectorAll('button, a, [role="button"]')) {
                        const t = (el.innerText || el.textContent || '').trim();
                        if (TARGETS.includes(t)) {
                          const cls = el.className || '';
                          if (/(disabled|disable)/i.test(cls) || el.disabled) continue;
                          el.scrollIntoView({block: 'center'});
                          el.click();
                          return t;
                        }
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

        # 3. 页面内出现「投递成功」文案 → 成功
        try:
            ok_text = await page.evaluate(
                """() => {
                  const t = (document.body.innerText || '').slice(0, 2000);
                  if (/投递成功|申请成功/.test(t)) return true;
                  return false;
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
        """校验卡片按钮态是否已翻转为「已投递/已申请」。"""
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
        """点「下一页」；按钮不存在或禁用返回 False。"""
        page = self._page
        assert page
        try:
            ok = await page.evaluate(
                """() => {
                  const btns = document.querySelectorAll('a.soupager__btn, [class*="soupager"] a, [class*="pager"] a');
                  for (const b of btns) {
                    const t = (b.innerText || b.textContent || '').trim();
                    if (t !== '下一页' && t !== '>') continue;
                    const cls = b.className || '';
                    if (/disable/i.test(cls) || b.hasAttribute('disabled')) return false;
                    b.scrollIntoView({block: 'center'});
                    b.click();
                    return true;
                  }
                  return false;
                }"""
            )
            if ok:
                await page.wait_for_load_state("domcontentloaded")
                await page.wait_for_timeout(2000)
            return bool(ok)
        except Exception:
            return False
