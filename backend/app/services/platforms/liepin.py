"""猎聘自动化适配器：扫码登录引导 + 搜索筛选 + 简历投递（详情页「立即投递」优先，聊一聊兜底）。

在 BasePlatformAutomator 上独立实现：
- 登录：www.liepin.com/login（优先自动点出二维码）；已登录看用户头像
  `img.header-quick-menu-user-photo`，未登录看 `#header-quick-menu-login` / 「登录/注册」；
- 搜索：`https://www.liepin.com/zhaopin/?key={keyword}&currentPage=0`
  已核实城市码直接放 URL `city`/`dq`；未收录编码的城市按列表工作地文本严格本地过滤，避免投错城市；
- 投递简历：卡片点进详情页（新标签页）→ 点「立即投递」→ 处理确认弹窗
  （配置了 resume_name 时优先按简历名选择，找不到宁可取消也不乱投默认简历）
  → 校验「已投递 / 投递成功」；
  若详情页没有「立即投递」（部分猎头岗只支持在线沟通），回退到列表卡片「聊一聊」并关闭聊天窗口。
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Dict, List, Optional
from urllib.parse import quote

from patchright.async_api import TimeoutError as PWTimeoutError

from ...core.logger import TaskLogger
from ...schemas.task import AIConfig, SubTask
from .. import resume_catalog, storage
from .base import (
    BasePlatformAutomator,
    LogPusher,
    StatusPusher,
)
from .filters import matches_blacklist, meets_min_salary

LIEPIN_HOME = "https://www.liepin.com/"
LIEPIN_LOGIN_URL = "https://www.liepin.com/login"
LIEPIN_SEARCH_URL = "https://www.liepin.com/zhaopin/"

# 猎聘城市编码（36 城全部取自猎聘官方城市落地页 https://www.liepin.com/city-<slug>/ 的 $CONFIG.dqCode，
# 并与搜索页城市筛选器 DOM 的 data-code 交叉核对一致；直辖市 3 位、地级市 6 位）
LIEPIN_CITY_CODES = {
    "全国": "",
    "北京": "010",
    "上海": "020",
    "天津": "030",
    "重庆": "040",
    "广州": "050020",
    "深圳": "050090",
    "杭州": "070020",
    "苏州": "060080",
    "南京": "060020",
    "大连": "210040",
    "成都": "280020",
    "武汉": "170020",
    "西安": "270020",
    "长沙": "180020",
    "郑州": "150020",
    "合肥": "080020",
    "济南": "250020",
    "青岛": "250070",
    "沈阳": "210020",
    "哈尔滨": "160020",
    "长春": "190020",
    "昆明": "310020",
    "贵阳": "120020",
    "南宁": "110020",
    "福州": "090020",
    "厦门": "090040",
    "石家庄": "140020",
    "太原": "260020",
    "南昌": "200020",
    "海口": "130020",
    "宁波": "070030",
    "无锡": "060100",
    "佛山": "050050",
    "东莞": "050040",
    "珠海": "050140",
    "惠州": "050060",
}


def _city_code(city: Optional[str]) -> str:
    if not city:
        return ""
    s = city.strip().removesuffix("市")
    return LIEPIN_CITY_CODES.get(s, "")


class LiepinAutomator(BasePlatformAutomator):
    PLATFORM = "liepin"
    HOME_URL = LIEPIN_HOME
    RUNNING_MSG = "登录成功，进入猎聘职位投递"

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
        click_delay_seconds: int = 5,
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

    # ---------------- 登录 ----------------
    async def _launch(self) -> None:
        await super()._launch()
        if not await self._is_logged_in() and self._page:
            try:
                await self._page.goto(LIEPIN_LOGIN_URL, wait_until="domcontentloaded", timeout=20_000)
                await self._page.wait_for_timeout(1200)
                await self._page.evaluate(
                    """() => {
                      const qr = document.querySelector('.switch-type-mask-img-box, img[src*="qrcode-btn"]');
                      if (qr) qr.click();
                    }"""
                )
            except Exception:
                pass

    async def _is_logged_in(self) -> bool:
        pages = list(self._ctx.pages) if self._ctx else ([self._page] if self._page else [])
        for p in pages:
            try:
                url = (p.url or "").lower()
                if "/login" in url:
                    continue
                probe = await p.evaluate(
                    """() => {
                      const vis = (el) => {
                        if (!el) return false;
                        const s = getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
                      };
                      // 登录入口优先探测：页面上有可见「登录」入口时一律判未登录，
                      // 不能再被头像类元素覆盖（未登录首页也有 user-photo 类图片）
                      const entry = document.querySelector('#header-quick-menu-login');
                      const loginText = Array.from(document.querySelectorAll('a, span, button'))
                        .some(el => {
                          if (!vis(el) || el.children.length > 1) return false;
                          const t = (el.innerText || '').trim();
                          return t === '登录/注册' || t === '登录';
                        });
                      if ((entry && vis(entry)) || loginText) return 'login_entry';
                      const photo = document.querySelector('img.header-quick-menu-user-photo, [class*="header-quick-menu"] img, [class*="user-photo"]');
                      if (photo && vis(photo)) return 'avatar';
                      if (location.hostname.endsWith('liepin.com') && location.hostname.startsWith('c.')) return 'personal_center';
                      return '';
                    }"""
                )
                if probe in ("avatar", "personal_center"):
                    return True
            except Exception:
                continue
        return False

    async def _on_logged_in(self) -> None:
        try:
            cached = resume_catalog.load_cache(self.PLATFORM, self.profile_key)
            if cached.get("items"):
                return
            res = await self.fetch_resumes()
            if res.get("items"):
                await self._log(
                    "INFO",
                    f"[简历] 已同步猎聘简历 {len(res['items'])} 份："
                    + " / ".join(it["name"] for it in res["items"][:5]),
                )
        except Exception as e:
            await self._log("WARN", f"[简历] 同步猎聘简历列表失败（不影响投递）：{e}")

    async def fetch_resumes(self) -> dict:
        if not self._ctx:
            return {"items": [], "hint": "浏览器尚未启动"}
        return await resume_catalog.fetch_resumes_in_context(
            self._ctx, self.PLATFORM, self.profile_key, self._snap_other,
        )

    # ---------------- 主循环 ----------------
    async def _run_loop(self) -> None:
        total_sent = storage.count_greeted_today(self.task_id)
        for sub_index, sub in enumerate(self.sub_tasks):
            if self._stop_event.is_set():
                return
            if total_sent >= self.daily_limit:
                break
            self._sub_index = sub_index
            self.filter = sub.filter
            code = _city_code(sub.filter.city)
            raw_city = (sub.filter.city or "").strip()

            sub_sent = storage.count_greeted_today(self.task_id, sub_index=sub_index)
            max_pages = 30
            for page_num in range(max_pages):
                if self._stop_event.is_set() or total_sent >= self.daily_limit or sub_sent >= sub.limit:
                    break
                url = f"{LIEPIN_SEARCH_URL}?key={quote(sub.filter.keyword)}&currentPage={page_num}"
                if code:
                    url += f"&city={code}&dq={code}"
                try:
                    await self._page.goto(url, wait_until="domcontentloaded", timeout=25_000)
                except Exception as e:
                    await self._log("WARN", f"猎聘搜索页加载异常（第 {page_num + 1} 页）：{e}")
                    break
                await self._page.wait_for_timeout(2800)

                cards = await self._collect_cards()
                if cards is None:
                    snap = await self.dump_page_snapshot("liepin_list_missing")
                    msg = f"猎聘第 {page_num + 1} 页未解析到职位卡片，已保存快照：{snap or '无'}"
                    await self._log("ERROR", msg)
                    await self._push_status("error", {"msg": msg})
                    break
                if not cards:
                    await self._log("INFO", f"猎聘关键词「{sub.filter.keyword}」无更多职位结果")
                    break

                sent_here = 0
                for card in cards:
                    if self._stop_event.is_set() or total_sent >= self.daily_limit or sub_sent >= sub.limit:
                        break
                    if card.get("applied"):
                        continue
                    key = self._card_key(card)
                    if self._already_done_today(key):
                        continue
                    title, company = card.get("title") or "", card.get("company") or ""
                    if matches_blacklist(f"{title} {company}", sub.filter.exclude_keywords):
                        continue
                    if not meets_min_salary(card.get("salary") or "", sub.filter.min_salary_k):
                        continue
                    if raw_city and raw_city not in ("全国", "不限") and not code:
                        area = card.get("area") or ""
                        # 未使用 URL 城市码时，用卡片工作地文本严格匹配
                        t = raw_city.removesuffix("市")
                        if not area or (t not in area and f"【{t}" not in card.get("text", "") and f"{t}" not in title):
                            continue
                    ok = await self._apply_card(card, has_url_city=bool(code), target_city=raw_city)
                    if ok:
                        sub_sent += 1
                        total_sent += 1
                        sent_here += 1
                        await self._sleep_with_jitter(self.interval)
                    else:
                        await self._sleep_with_jitter(max(2, min(5, self.interval // 2)))

                # 连续一页颗粒无收不急于翻 30 页：若整页都是已投或过滤不匹配，再多试 2 页后切下一个关键词
                if sent_here == 0 and page_num >= 2:
                    await self._log("INFO", f"猎聘「{sub.filter.keyword}」连续多页无新可投职位，切换下一条条件")
                    break

        await self._push_status("finished", {"sent_today": total_sent, "msg": f"猎聘任务结束，今日投递 {total_sent} 个"})
        await self._log("SUCCESS", f"猎聘任务结束，今日共投递/沟通 {total_sent} 个岗位")

    @staticmethod
    def _card_key(c: dict) -> str:
        href = (c.get("href") or "").split("?")[0].strip()
        if href:
            return href
        t, comp = c.get("title") or "", c.get("company") or ""
        return f"liepin:{t}|{comp}" if (t or comp) else ""

    async def _collect_cards(self) -> Optional[List[Dict]]:
        page = self._page
        assert page
        try:
            await page.wait_for_selector(
                "div.job-card-pc-container, [class*='job-card-pc-container'], [class*='job-card-box']",
                timeout=12_000,
            )
        except PWTimeoutError:
            try:
                body = await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 600)")
            except Exception:
                body = ""
            if any(k in body for k in ("暂无职位", "没有找到", "无相关职位", "暂未找到")):
                return []
            return None

        cards = await page.evaluate(
            """() => {
              const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
              const boxes = Array.from(document.querySelectorAll("div.job-card-pc-container, div[class*='job-card-pc-container'], div[class*='job-card-box']"));
              const out = [];
              const seen = new Set();
              for (const box of boxes) {
                if (seen.has(box)) continue;
                seen.add(box);
                const titleEl = box.querySelector("[class*='job-title-box'] [class*='title'], [class*='job-title'], h3");
                const title = titleEl ? clean(titleEl.innerText || titleEl.textContent) : '';
                const companyEl = box.querySelector("[class*='company-name'], [class*='comp-name']");
                const company = companyEl ? clean(companyEl.innerText || companyEl.textContent) : '';
                const salaryEl = box.querySelector("[class*='job-salary'], [class*='salary']");
                const salary = salaryEl ? clean(salaryEl.innerText || salaryEl.textContent) : '';
                const areaEl = box.querySelector("[class*='job-area'], [class*='job-area-tag'], [class*='job-dq']");
                const area = areaEl ? clean(areaEl.innerText || areaEl.textContent) : '';
                const a = box.querySelector("a[href*='/job/'], a[href*='/a/']") || box.querySelector('a[href]');
                const href = a ? a.href : '';
                const btn = Array.from(box.querySelectorAll('button, a, div, span')).find(el => {
                  const t = clean(el.innerText);
                  return t === '聊一聊' || t === '继续聊' || t === '立即投递';
                });
                const btnText = btn ? clean(btn.innerText) : '';
                const cardText = clean(box.innerText).slice(0, 300);
                out.push({ title, company, salary, area, href, btnText, applied: btnText === '继续聊', text: cardText });
              }
              return out;
            }"""
        )
        return cards or []

    # ---------------- 单卡投递 ----------------
    async def _apply_card(self, card: Dict, has_url_city: bool, target_city: str) -> bool:
        href = (card.get("href") or "").strip()
        title, company = card.get("title") or "", card.get("company") or ""

        # 1) 优先走详情页「立即投递」真正投简历
        if href and self._ctx:
            detail_page = None
            try:
                detail_page = await self._ctx.new_page()
                await detail_page.goto(href, wait_until="domcontentloaded", timeout=20_000)
                await detail_page.wait_for_timeout(1500)
                durl = (detail_page.url or "").lower()
                if "login" in durl:
                    await self._log("WARN", f"详情页跳转登录页（{title}），跳过本条")
                    return False

                clicked = await detail_page.evaluate(
                    """() => {
                      const vis = (el) => {
                        if (!el) return false;
                        const s = getComputedStyle(el);
                        return s.display !== 'none' && s.visibility !== 'hidden' && el.getBoundingClientRect().width > 0;
                      };
                      const cands = Array.from(document.querySelectorAll('button, a, [class*="btn"], span'));
                      for (const el of cands) {
                        if (!vis(el) || el.children.length > 1) continue;
                        const t = (el.innerText || '').trim();
                        if (t === '立即投递' || t === '投递简历' || t === '马上投递') {
                          if (el.className && /disabled/.test(el.className)) continue;
                          el.click();
                          return t;
                        }
                      }
                      return '';
                    }"""
                )
                if clicked:
                    await detail_page.wait_for_timeout(1800)
                    result = await self._handle_detail_dialog(detail_page, title)
                    if result == "applied":
                        storage.mark_greeted(
                            self.task_id, self._card_key(card), title, company,
                            datetime.now().isoformat(timespec="seconds"),
                            sub_index=self._sub_index, platform=self.PLATFORM,
                        )
                        await self._log("SUCCESS", f"[已投递] {title} @ {company}")
                        return True
                    if result == "missing_resume":
                        return False
                    # 结果不明确时不重复乱点，回到列表尝试聊一聊兜底
            except Exception as e:
                await self._log("INFO", f"[详情页异常] {title}：{str(e)[:80]}，尝试列表沟通")
            finally:
                if detail_page:
                    try:
                        await detail_page.close()
                    except Exception:
                        pass

        # 2) 兜底：列表卡片「聊一聊」（猎聘会自动发系统招呼并弹聊天窗，随后关闭）
        return await self._apply_via_chat_card(card)

    async def _handle_detail_dialog(self, detail_page, title: str) -> str:
        """返回 applied / missing_resume / unknown。"""
        # 若弹窗内有多份简历选择，优先选 resume_name
        try:
            labels_info = await detail_page.evaluate(
                """() => {
                  const vis = (el) => el && el.getBoundingClientRect().width > 0;
                  const mods = Array.from(document.querySelectorAll('.ant-modal, .el-dialog, [role="dialog"], [class*="modal"]')).filter(vis);
                  const mod = mods[mods.length - 1];
                  if (!mod) return { open: false, labels: [] };
                  const labels = [];
                  for (const r of mod.querySelectorAll('label, .ant-radio-wrapper, [class*="resume-item"]')) {
                    const t = (r.innerText || '').trim();
                    if (t && t.length < 80) labels.push(t);
                  }
                  return { open: true, labels: Array.from(new Set(labels)) };
                }"""
            )
        except Exception:
            labels_info = {}

        if labels_info.get("open") and self.resume_name and labels_info.get("labels"):
            labels = labels_info["labels"]
            cached = resume_catalog.load_cache(self.PLATFORM, self.profile_key).get("items") or []
            resume_catalog.save_cache(
                self.PLATFORM, self.profile_key,
                resume_catalog.merge_labels(cached, labels), "liepin_dialog", None,
            )
            idx = resume_catalog.pick_index(labels, self.resume_name)
            if idx == -1:
                await self._log("WARN", f"[简历] 猎聘弹窗中未找到指定简历「{self.resume_name}」，本条取消不投")
                await detail_page.keyboard.press("Escape")
                return "missing_resume"
            if idx is not None and idx >= 0:
                await detail_page.evaluate(
                    """(i) => {
                      const vis = (el) => el && el.getBoundingClientRect().width > 0;
                      const mods = Array.from(document.querySelectorAll('.ant-modal, .el-dialog, [role="dialog"], [class*="modal"]')).filter(vis);
                      const mod = mods[mods.length - 1];
                      if (!mod) return;
                      const els = Array.from(mod.querySelectorAll('label, .ant-radio-wrapper, [class*="resume-item"]'))
                        .filter(el => { const t = (el.innerText || '').trim(); return t && t.length < 80; });
                      const uniq = []; const seen = new Set();
                      for (const c of els) { const t = c.innerText.trim(); if (!seen.has(t)) { seen.add(t); uniq.push(c); } }
                      if (uniq[i]) uniq[i].click();
                    }""",
                    idx,
                )
                await detail_page.wait_for_timeout(400)

        # 点击弹窗内确认投递按钮
        await detail_page.evaluate(
            """() => {
              const vis = (el) => el && el.getBoundingClientRect().width > 0;
              const mods = Array.from(document.querySelectorAll('.ant-modal, .el-dialog, [role="dialog"]')).filter(vis);
              for (const mod of mods) {
                for (const b of mod.querySelectorAll('button, a')) {
                  if (!vis(b)) continue;
                  const t = (b.innerText || '').trim();
                  if (['确认投递', '确定', '立即投递', '投递'].includes(t)) { b.click(); return; }
                }
              }
            }"""
        )
        await detail_page.wait_for_timeout(1800)
        try:
            state = await detail_page.evaluate(
                """() => {
                  const body = (document.body ? document.body.innerText : '').slice(0, 3000);
                  const buttons = Array.from(document.querySelectorAll('button, a, [class*="btn"]'))
                    .map(el => (el.innerText || '').trim());
                  const toast = Array.from(document.querySelectorAll('[class*="message"], [class*="toast"]'))
                    .map(el => el.innerText || '').join(' ');
                  return { hasAppliedBtn: buttons.some(t => t === '已投递'), text: (body.slice(-1200) + ' ' + toast).replace(/\\s+/g, ' ') };
                }"""
            )
        except Exception:
            state = {}
        txt = (state or {}).get("text") or ""
        if state.get("hasAppliedBtn") or "投递成功" in txt:
            return "applied"
        if "简历投递已达上限" in txt or "今日投递次数已用完" in txt:
            await self._log("WARN", "猎聘提示今日投递已达上限")
        return "unknown"

    async def _apply_via_chat_card(self, card: Dict) -> bool:
        page = self._page
        assert page
        title, company = card.get("title") or "", card.get("company") or ""
        key = self._card_key(card)
        if card.get("btnText") == "继续聊":
            return False
        try:
            # 在列表页重新定位到该职位卡片的「聊一聊」按钮
            clicked = page.locator(
                "div.job-card-pc-container, div[class*='job-card-pc-container']"
            ).filter(has_text=(title[:15] or company[:15]))
            cnt = await clicked.count()
            target = clicked.first
            for i in range(min(cnt, 6)):
                t = (await clicked.nth(i).inner_text() or "").strip()
                if (title[:12] and title[:12] in t) or (company[:10] and company[:10] in t):
                    target = clicked.nth(i)
                    break
            btn = target.get_by_text("聊一聊", exact=True).first
            if not await btn.count():
                btn = target.locator("button", has_text="聊一聊").first
            if not await btn.count():
                return False
            await target.scroll_into_view_if_needed(timeout=5000)
            await target.hover(timeout=4000)
            await page.wait_for_timeout(300)
            await btn.click(timeout=5000)
            await page.wait_for_timeout(2000)

            # 关闭弹出的 IM 聊天窗口（猎聘会自动发首条招呼）
            for _ in range(3):
                closed = await page.evaluate(
                    """() => {
                      const closeSels = [
                        'div.__im_basic__contacts-title svg', '[class*="im_basic"] [class*="close"]',
                        '[class*="im-dialog"] [class*="close"]', '[class*="chat-header"] [class*="close"]',
                      ];
                      for (const s of closeSels) {
                        const el = document.querySelector(s);
                        if (el) { el.click(); return s; }
                      }
                      // 兜底：可见的 × 关闭按钮
                      const xs = Array.from(document.querySelectorAll('div, span, svg, button'))
                        .filter(el => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().width < 36);
                      for (const x of xs) {
                        if ((x.innerText || '').trim() === '×') { x.click(); return 'x'; }
                      }
                      return '';
                    }"""
                )
                if closed:
                    break
                await page.wait_for_timeout(800)

            storage.mark_greeted(
                self.task_id, key, title, company,
                datetime.now().isoformat(timespec="seconds"),
                sub_index=self._sub_index, platform=self.PLATFORM,
            )
            await self._log("SUCCESS", f"[已沟通] {title} @ {company}")
            return True
        except Exception as e:
            await self._log("WARN", f"聊一聊失败：{title} @ {company}（{str(e)[:80]}）")
            return False
