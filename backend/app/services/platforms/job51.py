"""前程无忧 51job 自动化适配器：登录引导 + 搜索筛选 + 勾选批量投递 + 结果弹窗核验。

实现思路（在 BasePlatformAutomator 上独立实现）：
- 登录态：we.51job.com 顶部可见用户锚点（a.uname.e_icon.at / a[href*='/pc/my/myjob']）；
  未登录有可见的「登录」入口；
- 搜索：https://we.51job.com/pc/search?jobArea={6位区域码}&keyword={关键词}
  （jobArea 为空则全国；城市码来自 51job 官方区域字典核实表）；
- 本地二次过滤：黑名单、最低月薪 min_salary_k、工作地城市匹配（防止跨城误投）；
- 投递动作：勾选列表职位复选框（每批最多 20 个）→ 点击页面「投递简历/批量投递」按钮
  → 处理确认/简历选择弹窗（配置了 resume_name 时先匹配简历，匹配不到宁可取消不投）
  → 解析「投递成功 N 个 / 已达今日上限」结果文本并按成功数落库去重；
- 反爬验证兜底：检测到阿里云 WAF / 滑块验证时暂停推进并提示用户在浏览器手动滑动，
  最多等待 3 分钟恢复，不静默乱点；页面改版落 HTML 快照到 debug_logs/job51/。
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import List, Optional
from urllib.parse import quote

from patchright.async_api import TimeoutError as PWTimeoutError

from ...core.config import DEBUG_LOGS_DIR
from ...core.logger import TaskLogger
from ...schemas.task import AIConfig, SubTask
from .. import resume_catalog, storage
from .base import (
    BasePlatformAutomator,
    LogPusher,
    StatusPusher,
)
from .filters import city_text_matches, matches_blacklist, meets_min_salary

JOB51_HOME = "https://www.51job.com/"
JOB51_SEARCH_URL = "https://we.51job.com/pc/search"
JOB51_LOGIN_URL = "https://login.51job.com/login.php"

# 51job jobArea 官方区域码（从 51job 官方区域字典接口核实）
JOB51_CITY_CODES = {
    "全国": "",
    "北京": "010000", "上海": "020000", "广州": "030200", "深圳": "040000",
    "杭州": "080200", "天津": "050000", "重庆": "060000", "南京": "070200",
    "苏州": "070300", "武汉": "180200", "成都": "090200", "西安": "200200",
    "长沙": "190200", "郑州": "170200", "合肥": "150200", "济南": "120200",
    "青岛": "120300", "沈阳": "230200", "大连": "230300", "哈尔滨": "220200",
    "长春": "240200", "石家庄": "160200", "太原": "210200", "南昌": "130200",
    "福州": "110200", "厦门": "110300", "宁波": "080300", "无锡": "070400",
    "佛山": "030600", "东莞": "030800", "珠海": "030500", "惠州": "030300",
    "昆明": "250200", "贵阳": "260200", "南宁": "140200", "海口": "100200",
    "中山": "030700", "常州": "070500", "温州": "080400", "嘉兴": "080700",
    "徐州": "071100",
}
_VALID_51_CODES = {v for v in JOB51_CITY_CODES.values() if v}

_LIMIT_KEYWORDS = ("今日投递太多", "达到上限", "休息一下明天再来", "次数过多", "今日投递已达", "投递次数已达")


def _area_code(city: Optional[str]) -> str:
    if not city:
        return ""
    s = city.strip()
    if s in ("全国", "不限"):
        return ""
    if s.isdigit():
        return s if s in _VALID_51_CODES else ""
    s = s.removesuffix("市")
    return JOB51_CITY_CODES.get(s, "")


class Job51Automator(BasePlatformAutomator):
    PLATFORM = "job51"
    HOME_URL = JOB51_HOME
    RUNNING_MSG = "登录成功，进入 51job 职位投递"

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
        self._last_resume_labels: List[str] = []

    # ---------------- 登录态 ----------------
    async def _is_logged_in(self) -> bool:
        pages = list(self._ctx.pages) if self._ctx else ([self._page] if self._page else [])
        any_login_link = False
        for p in pages:
            try:
                u = (p.url or "").lower()
                if "login.51job.com" in u:
                    any_login_link = True
                    continue
                probe = await p.evaluate(
                    """() => {
                      const vis = (el) => {
                        if (!el) return false;
                        const s = getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
                      };
                      const ua = document.querySelector('a.uname.e_icon.at, a.uname');
                      const uaText = ua ? (ua.innerText || '').trim() : '';
                      const myJob = Array.from(document.querySelectorAll("a[href*='/pc/my/myjob'], a[href*='myresume']"))
                        .some(vis);
                      const loginEntry = Array.from(document.querySelectorAll('a, button, span'))
                        .some(el => {
                          if (!vis(el) || el.children.length > 1) return false;
                          const t = (el.innerText || '').trim();
                          return t === '登录' || t === '登录/注册' || t === '请登录';
                        });
                      // 头像类信号必须有非空短文本且不含「登录/注册」：
                      // 未登录首页也有职位发布者头像等图标节点（class 含 avatar/user-icon），
                      // 纯 class 命中会把未登录误判成已登录，导致登录窗口刚打开就被关闭
                      const avatarEl = Array.from(document.querySelectorAll('[class*="avatar"], [class*="user-icon"], [class*="header-name"]'))
                        .find(el => {
                          if (!vis(el)) return false;
                          const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                          if (!t || t.length > 30) return false;
                          if (/登录|注册/.test(t)) return false;
                          return true;
                        });
                      return { uaText, myJob, hasAvatar: !!avatarEl, loginEntry };
                    }"""
                )
                if not isinstance(probe, dict):
                    continue
                if probe.get("myJob"):
                    return True
                ua_text = probe.get("uaText") or ""
                if probe.get("uaText") and "登录" not in ua_text and len(ua_text) >= 1:
                    return True
                if probe.get("hasAvatar") and not probe.get("loginEntry"):
                    return True
                if probe.get("loginEntry"):
                    any_login_link = True
            except Exception:
                continue
        if any_login_link:
            return False
        # 兜底：51job 登录会话 cookie
        try:
            if self._ctx:
                cookies = await self._ctx.cookies(["https://we.51job.com", "https://www.51job.com"])
                names = {c.get("name", "") for c in cookies}
                if "LOGIN_GLOBAL" in names or "51job_sso" in names:
                    return True
        except Exception:
            pass
        return False

    async def _launch(self) -> None:
        await super()._launch()
        # 未登录时把登录入口亮出来方便扫码，不强制跳转以免用户手动点首页登录被打断
        if not await self._is_logged_in() and self._page:
            try:
                await self._page.goto(JOB51_LOGIN_URL, wait_until="domcontentloaded", timeout=20_000)
            except Exception:
                pass

    async def _on_logged_in(self) -> None:
        try:
            cached = resume_catalog.load_cache(self.PLATFORM, self.profile_key)
            if cached.get("items"):
                return
            res = await self.fetch_resumes()
            if res.get("items"):
                await self._log(
                    "INFO",
                    f"[简历] 已同步 51job 简历 {len(res['items'])} 份："
                    + " / ".join(it["name"] for it in res["items"][:5]),
                )
        except Exception as e:
            await self._log("WARN", f"[简历] 同步 51job 简历列表失败（不影响投递）：{e}")

    async def fetch_resumes(self) -> dict:
        if not self._ctx:
            return {"items": [], "hint": "浏览器尚未启动"}
        return await resume_catalog.fetch_resumes_in_context(
            self._ctx, self.PLATFORM, self.profile_key, self._snap_other,
        )

    async def _snap_other(self, page, reason: str) -> Optional[str]:
        try:
            html = await page.content()
            out_dir = DEBUG_LOGS_DIR / self.PLATFORM
            out_dir.mkdir(parents=True, exist_ok=True)
            fname = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}_{reason[:40]}.html"
            out = out_dir / fname
            out.write_text(html, encoding="utf-8")
            return str(out)
        except Exception:
            return None

    # ---------------- 反爬验证处理 ----------------
    async def _handle_verification_if_any(self) -> bool:
        """遇到 WAF/滑块验证时等用户手动处理；返回 True 表示可以继续，False 表示停止。"""
        page = self._page
        assert page
        for _ in range(2):
            try:
                blocked = await page.evaluate(
                    """() => {
                      const waf = document.querySelector('.waf-nc-title, [class*="aliyunwaf"], #nocaptcha');
                      const text = (document.body ? document.body.innerText : '').slice(0, 800);
                      return !!waf || /访问验证|请按住滑块|拖动滑块/.test(text);
                    }"""
                )
            except Exception:
                return True
            if not blocked:
                return True
            await self._log("WARN", "检测到 51job 滑块/访问验证，请在浏览器中手动完成验证（最长等待 3 分钟）...")
            await self._push_status("paused", {"msg": "请在浏览器完成 51job 滑块验证后自动继续"})
            deadline = asyncio.get_event_loop().time() + 180
            while asyncio.get_event_loop().time() < deadline:
                if self._stop_event.is_set():
                    return False
                await asyncio.sleep(2)
                try:
                    still = await page.evaluate(
                        """() => !!document.querySelector('.waf-nc-title')"""
                    )
                    if not still:
                        break
                except Exception:
                    break
            await self._push_status("running", {"msg": "继续投递"})
            await asyncio.sleep(1)
        return True

    # ---------------- 主循环 ----------------
    async def _run_loop(self) -> None:
        total_sent = storage.count_greeted_today(self.task_id)
        for sub_index, sub in enumerate(self.sub_tasks):
            if self._stop_event.is_set():
                return
            if self._daily_limit_hit or total_sent >= self.daily_limit:
                break
            self._sub_index = sub_index
            self.filter = sub.filter

            code = _area_code(sub.filter.city)
            raw_city = (sub.filter.city or "").strip()
            if raw_city and not code and raw_city not in ("全国", "不限"):
                await self._log("WARN", f"51job 未收录城市「{raw_city}」编码，按全国搜索 + 列表所在地文本过滤")
            area_param = f"&jobArea={code}" if code else ""
            base_url = f"{JOB51_SEARCH_URL}?keyword={quote(sub.filter.keyword)}{area_param}"
            await self._log(
                "INFO",
                f"51job 子任务 #{sub_index + 1}：关键词「{sub.filter.keyword}」城市「{raw_city or '全国'}」，目标 {sub.limit} 个",
            )

            sub_sent = storage.count_greeted_today(self.task_id, sub_index=sub_index)
            max_pages = 30
            for page_num in range(1, max_pages + 1):
                if self._stop_event.is_set():
                    return
                if self._daily_limit_hit or sub_sent >= sub.limit or total_sent >= self.daily_limit:
                    break
                if page_num > 1:
                    ok = await self._goto_page(page_num)
                    if not ok:
                        await self._log("INFO", f"51job 已翻到最后一页（第 {page_num - 1} 页结束）")
                        break
                if not await self._handle_verification_if_any():
                    return

                cards = await self._collect_cards()
                if cards is None:
                    # 页面结构异常：落快照并结束该子任务
                    snap = await self.dump_page_snapshot("job51_list_missing")
                    msg = f"未找到 51job 职位列表容器，已保存页面快照：{snap or '无'}"
                    await self._log("ERROR", msg)
                    await self._push_status("error", {"msg": msg})
                    break
                if not cards:
                    await self._log("INFO", "本页无职位（可能无更多结果），切换下一条搜索条件")
                    break

                picked = self._filter_cards(cards, max(0, sub.limit - sub_sent))
                if not picked:
                    continue

                sub_picked_sent, limit_hit = await self._apply_batch(picked)
                sub_sent += sub_picked_sent
                total_sent += sub_picked_sent
                if limit_hit:
                    self._daily_limit_hit = True
                    break
                await self._sleep_with_jitter(self.interval)

        if self._daily_limit_hit or total_sent >= self.daily_limit:
            await self._log("INFO", f"51job 已完成今日投递目标/服务端上限，今日共 {total_sent} 次")
            await self._push_status("finished", {"sent_today": total_sent, "msg": f"今日已投递 {total_sent} 个"})
        else:
            await self._push_status("finished", {"sent_today": total_sent, "msg": f"搜索条件已跑完，今日投递 {total_sent} 个"})
        await self._log("SUCCESS", f"51job 任务结束，今日共投递 {total_sent} 个岗位")

    async def _goto_page(self, target_page: int) -> bool:
        page = self._page
        assert page
        url = page.url or ""
        try:
            ok = await page.evaluate(
                """(target) => {
                  const vis = (el) => el && el.offsetParent !== null;
                  // 1. el-pagination 页码按钮
                  const nums = Array.from(document.querySelectorAll('.el-pager li.number, .el-pager li'));
                  for (const li of nums) {
                    if (vis(li) && (li.innerText || '').trim() === String(target)) {
                      li.click(); return 'pager-number';
                    }
                  }
                  // 2. 下一页按钮
                  const nexts = Array.from(document.querySelectorAll('.el-pager li.btn-next, button.btn-next, li[title="下一页"]'));
                  for (const b of nexts) {
                    const cls = b.className || '';
                    if (vis(b) && !b.disabled && !/disabled/.test(cls)) { b.click(); return 'next-btn'; }
                  }
                  // 3. 页码跳转输入框
                  const jump = document.querySelector('#jump_page') || document.querySelector('input[placeholder*="页"]');
                  if (jump && vis(jump)) {
                    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                    setter.call(jump, String(target));
                    jump.dispatchEvent(new Event('input', { bubbles: true }));
                    jump.dispatchEvent(new Event('change', { bubbles: true }));
                    jump.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', keyCode: 13, bubbles: true }));
                    jump.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', keyCode: 13, bubbles: true }));
                    return 'jump-input';
                  }
                  return '';
                }""",
                target_page,
            )
            if ok:
                await page.wait_for_timeout(3000)
                return True
        except Exception:
            pass
        # URL 参数兜底：we.51job.com 支持 pageNum
        sep = "&" if "?" in url else "?"
        clean = re.sub(r"[?&]pageNum=\d+", "", url)
        sep = "&" if "?" in clean else "?"
        new_url = f"{clean}{sep}pageNum={target_page}" if sep == "&" else f"{clean}?pageNum={target_page}"
        try:
            await page.goto(new_url, wait_until="domcontentloaded", timeout=25_000)
            await page.wait_for_timeout(3000)
            return True
        except Exception:
            return False

    def _filter_cards(self, cards: List[dict], max_pick: int) -> List[dict]:
        out: List[dict] = []
        target_city = self.filter.city
        # 如果 URL 已带城市码，卡片地区为空时不额外误杀；否则严格匹配所在地文本
        has_url_city = bool(_area_code(target_city))
        for c in cards:
            if max_pick and len(out) >= min(20, max_pick):
                break
            title = c.get("title") or ""
            company = c.get("company") or ""
            salary = c.get("salary") or ""
            area = c.get("area") or ""
            key = self._card_key(c)
            if not key:
                continue
            if c.get("applied"):
                continue
            if self._already_done_today(key):
                continue
            if matches_blacklist(f"{title} {company}", self.filter.exclude_keywords):
                continue
            if not meets_min_salary(salary, self.filter.min_salary_k):
                continue
            if not has_url_city and not city_text_matches(area, target_city):
                continue
            if area and not city_text_matches(area, target_city):
                continue
            c["key"] = key
            out.append(c)
        return out

    @staticmethod
    def _card_key(c: dict) -> str:
        jid = (c.get("jobId") or "").strip()
        if jid:
            return f"job51:{jid}"
        href = (c.get("href") or "").split("?")[0].strip()
        if href:
            return href
        t, comp = c.get("title") or "", c.get("company") or ""
        return f"{t}|{comp}" if (t or comp) else ""

    async def _collect_cards(self) -> Optional[List[dict]]:
        page = self._page
        assert page
        try:
            await page.wait_for_selector(
                "div.ick, [class*='jname'], a[href*='jobdetail'], a[href*='jobs.51job.com/']",
                timeout=12_000,
            )
        except PWTimeoutError:
            try:
                body = await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 500)")
            except Exception:
                body = ""
            if any(k in body for k in ("暂无职位", "没有符合条件", "暂无相关")):
                return []
            return None

        cards = await page.evaluate(
            """() => {
              const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
              const anchors = Array.from(document.querySelectorAll(
                "a[href*='/pc/jobdetail'], a[href*='jobs.51job.com/'], a.jname[href], [class*='jname'] a, a[class*='jname']"
              ));
              const rows = [];
              const seenContainers = new Set();
              for (const a of anchors) {
                const title = clean(a.innerText || a.textContent);
                if (!title || title.length < 2) continue;
                let row = a.closest("div.joblist-item, [class*='joblist-item'], div[class*='job-card'], li") || a.parentElement;
                for (let k = 0; k < 5 && row; k++) {
                  if (row.querySelector && (row.querySelector('div.ick') || row.querySelector("input[type='checkbox']"))) break;
                  row = row.parentElement;
                }
                if (!row || seenContainers.has(row)) continue;
                seenContainers.add(row);
                const pickText = (sels) => {
                  for (const s of sels) {
                    const el = row.querySelector(s);
                    const t = el && clean(el.innerText || el.textContent);
                    if (t) return t;
                  }
                  return '';
                };
                const company = pickText(["[class*='cname']", ".cname"]);
                const salary = pickText(["[class*='salary']", "[class*='sal']", ".sal"]);
                const area = pickText(["[class*='area']", "[class*='location']", ".area"]);
                const href = a.getAttribute('href') || '';
                let jobId = (row.getAttribute('data-jobid') || row.getAttribute('data-job-id') || '');
                const m = href.match(/(\\d{6,})/);
                if (!jobId && m) jobId = m[1];
                const hasIck = !!row.querySelector('div.ick, input[type="checkbox"]');
                const rowText = clean(row.innerText).slice(0, 300);
                rows.push({
                  title, company, salary, area, href, jobId, hasIck,
                  applied: /已投递|已申请/.test(rowText),
                  text: rowText,
                });
              }
              return rows;
            }"""
        )
        cards = cards or []
        await self._log("INFO", f"51job 列表解析到 {len(cards)} 个职位")
        return cards

    # ---------------- 批量投递与弹窗处理 ----------------
    async def _apply_batch(self, picked: List[dict]) -> tuple[int, bool]:
        page = self._page
        assert page

        # 选中这些职位的复选框（按标题+公司匹配定位行，避免翻页 DOM 索引漂移）
        selected = await page.evaluate(
            """(items) => {
              const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
              const out = [];
              for (const it of items) {
                let found = null;
                for (const cb of document.querySelectorAll('div.ick, input[type="checkbox"]')) {
                  if (!cb.offsetParent && cb.tagName !== 'DIV') continue;
                  let row = cb.closest("div.joblist-item, [class*='joblist-item'], div[class*='job-card'], li") || cb.parentElement;
                  for (let k = 0; k < 5 && row; k++) {
                    if (row.querySelector && row.querySelector('[class*="jname"]')) break;
                    row = row.parentElement;
                  }
                  if (!row) continue;
                  const rowTitleEl = row.querySelector('[class*="jname"]');
                  const rt = clean(rowTitleEl ? rowTitleEl.innerText : row.innerText);
                  if (rt.includes(it.title.slice(0, 18))) { found = cb; break; }
                }
                if (!found) continue;
                const inp = found.tagName === 'INPUT' ? found : found.querySelector('input[type="checkbox"]');
                const already = inp ? inp.checked : /on|checked|active/i.test(found.className || '');
                if (!already) found.click();
                out.push(it);
              }
              return out;
            }""",
            picked,
        )
        if not selected:
            await self._log("INFO", "未能勾选到职位复选框，跳过当前批次")
            return 0, False

        await page.wait_for_timeout(600)
        clicked = await page.evaluate(
            """() => {
              const vis = (el) => {
                if (!el) return false;
                const s = getComputedStyle(el);
                return s.display !== 'none' && s.visibility !== 'hidden' && el.getBoundingClientRect().width > 0;
              };
              const btns = Array.from(document.querySelectorAll("div.tabs_in button, button.p_but, button, a"));
              for (const b of btns) {
                if (!vis(b) || b.disabled) continue;
                const t = (b.innerText || '').replace(/\\s+/g, '').trim();
                if (t === '投递简历' || t === '批量投递' || t === '申请职位' || t === '立即投递') {
                  b.click();
                  return t;
                }
              }
              return '';
            }"""
        )
        if not clicked:
            await self._log("WARN", "未找到 51job 投递按钮，跳过当前批次（可先点击列表「清除勾选」后重试）")
            return 0, False

        await page.wait_for_timeout(2000)
        return await self._handle_dialog(selected)

    async def _handle_dialog(self, selected: List[dict]) -> tuple[int, bool]:
        page = self._page
        assert page
        try:
            info = await page.evaluate(
                """() => {
                  const vis = (el) => {
                    if (!el) return false;
                    const s = getComputedStyle(el);
                    return s.display !== 'none' && s.visibility !== 'hidden' && el.getBoundingClientRect().width > 0;
                  };
                  const dialogs = Array.from(document.querySelectorAll(
                    '.el-dialog__wrapper, .el-dialog, .el-message-box__wrapper, .el-message-box, .van-popup, .successContent, [role="dialog"]'
                  )).filter(vis);
                  if (!dialogs.length) return { found: false };
                  const dlg = dialogs[dialogs.length - 1];
                  const text = (dlg.innerText || '').replace(/\\s+/g, ' ').trim();
                  // 简历选项收集：radio 标签 + <select> 下拉 option（排除占位项）
                  const labels = [];
                  const radioEls = dlg.querySelectorAll('.el-radio, label, [class*="resume-item"], [class*="radio-item"]');
                  for (const r of radioEls) {
                    if (!vis(r)) continue;
                    const t = (r.innerText || '').trim().replace(/\\s+/g, ' ');
                    if (t && t.length <= 80 && !/^(确定|确认|取消|关闭)$/.test(t) && !/附件简历|上传|管理简历/.test(t)) {
                      if (!labels.includes(t)) labels.push(t);
                    }
                  }
                  let hasSelect = false;
                  for (const sel of dlg.querySelectorAll('select')) {
                    if (!vis(sel)) continue;
                    hasSelect = true;
                    for (const o of sel.options) {
                      const t = (o.text || '').trim().replace(/\\s+/g, ' ');
                      if (t && !/^请选择|^请选择简历|^--|^[.·]+$/.test(t) && !labels.includes(t)) {
                        labels.push(t);
                      }
                    }
                  }
                  return { found: true, text, labels: labels.slice(0, 30), hasSelect };
                }"""
            )
        except Exception:
            info = {}

        text = (info or {}).get("text") or ""
        labels = (info or {}).get("labels") or []

        # 配置了指定简历：严格匹配并选中；匹配不到或识别不出选项时取消本次，绝不拿默认简历乱投
        if info.get("found") and self.resume_name:
            if labels:
                self._last_resume_labels = labels
                cached = resume_catalog.load_cache(self.PLATFORM, self.profile_key).get("items") or []
                resume_catalog.save_cache(
                    self.PLATFORM, self.profile_key,
                    resume_catalog.merge_labels(cached, labels), "apply_dialog", None,
                )
                idx = resume_catalog.pick_index(labels, self.resume_name)
                if idx == -1:
                    await self._log("WARN", f"[简历] 弹窗中未找到指定简历「{self.resume_name}」，本次已取消不投")
                    await self._close_dialog()
                    return 0, False
                if idx is not None and idx >= 0:
                    chosen_label = labels[idx]
                    clicked = await page.evaluate(
                        """({ label, fallbackIdx }) => {
                          const vis = (el) => el && getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0;
                          const norm = (s) => (s || '').trim().replace(/\\s+/g, ' ');
                          const dlgs = Array.from(document.querySelectorAll('.el-dialog__wrapper, .el-dialog, .van-popup, [role="dialog"]')).filter(vis);
                          const dlg = dlgs[dlgs.length - 1] || document;
                          // 1) 文本精确匹配 radio / 标签
                          const cands = Array.from(dlg.querySelectorAll('.el-radio, label, [class*="resume-item"], [class*="radio-item"]'))
                            .filter(el => {
                              if (!vis(el)) return false;
                              const t = norm(el.innerText);
                              return t && t.length <= 80 && !/^(确定|确认|取消|关闭)$/.test(t) && !/附件简历|上传|管理简历/.test(t);
                            });
                          const uniq = [];
                          const seen = new Set();
                          for (const c of cands) { const t = norm(c.innerText); if (!seen.has(t)) { seen.add(t); uniq.push(c); } }
                          let target = uniq.find(el => norm(el.innerText) === label) || null;
                          if (!target) target = uniq[fallbackIdx] || null;
                          if (target) {
                            const input = target.querySelector('input[type="radio"]');
                            if (input) input.click(); else target.click();
                            return 'radio';
                          }
                          // 2) <select> 下拉设置选中值并触发 change
                          for (const sel of dlg.querySelectorAll('select')) {
                            if (!vis(sel)) continue;
                            for (const opt of sel.options) {
                              const t = norm(opt.text);
                              if (t && (t === label || t.includes(label) || label.includes(t))) {
                                sel.value = opt.value;
                                sel.dispatchEvent(new Event('change', { bubbles: true }));
                                return 'select';
                              }
                            }
                          }
                          return null;
                        }""",
                        {"label": chosen_label, "fallbackIdx": idx},
                    )
                    if clicked == "select" or clicked == "radio":
                        await page.wait_for_timeout(400)
                    elif info.get("hasSelect"):
                        await self._log("WARN", f"[简历] 下拉框未能选中「{chosen_label}」，本次已取消不投")
                        await self._close_dialog()
                        return 0, False
            elif info.get("hasSelect") or re.search(r"选择简历|请选择.{0,6}简历|切换简历|哪份简历|选择要投", text):
                # 弹窗明确要求「选择简历」但未识别出任何可选项：宁可取消防误投（纯“确认投递简历吗”不触发）
                await self._log("WARN", f"[简历] 指定了「{self.resume_name}」，但未能识别弹窗中的简历选项，已取消本次投递防止投错简历")
                await self._close_dialog()
                return 0, False

        # 确认类按钮（初次投递确认弹窗）
        if info.get("found") and text and not re.search(r"投递成功|成功\s*\d+|已投递", text):
            await page.evaluate(
                """() => {
                  const vis = (el) => el && getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0;
                  const dlgs = Array.from(document.querySelectorAll('.el-dialog__wrapper, .el-dialog, .el-message-box, .van-popup, [role="dialog"]')).filter(vis);
                  const dlg = dlgs[dlgs.length - 1];
                  if (!dlg) return;
                  for (const b of dlg.querySelectorAll('button, a')) {
                    if (!vis(b)) continue;
                    const t = (b.innerText || '').replace(/\\s+/g, '').trim();
                    if (['确定', '确认', '确认投递', '立即投递', '继续投递'].includes(t)) {
                      b.click(); return;
                    }
                  }
                }"""
            )
            await page.wait_for_timeout(2000)

        try:
            result_text = await page.evaluate(
                """() => {
                  const vis = (el) => el && getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0;
                  const dlgs = Array.from(document.querySelectorAll('.el-dialog__body, .successContent, .el-message-box__body, .van-popup')).filter(vis);
                  const txt = dlgs.map(d => d.innerText || '').join(' ');
                  if (txt.trim()) return txt.replace(/\\s+/g, ' ').trim();
                  const msgs = Array.from(document.querySelectorAll('.el-message, .el-notification')).map(d => d.innerText || '').join(' ');
                  return msgs.replace(/\\s+/g, ' ').trim();
                }"""
            ) or ""
        except Exception:
            result_text = ""

        combined = f"{text} {result_text}"
        if any(k in combined for k in _LIMIT_KEYWORDS):
            await self._log("WARN", "检测到 51job 今日投递已达服务端上限，停止投递")
            await self._close_dialog()
            return 0, True

        # 解析成功数量：投递成功 5 个 / 成功投递 5 个 / 成功 5 个
        m = re.search(r"投递成功\D*(\d+)", combined) or re.search(r"成功投递\D*(\d+)", combined) or re.search(r"成功\D*(\d+)\s*个", combined)
        ok = bool(m) or ("投递成功" in combined or "申请成功" in combined)
        count = 0
        if ok:
            n = int(m.group(1)) if m else len(selected)
            count = max(0, min(len(selected), n))
            ts = datetime.now().isoformat(timespec="seconds")
            for c in selected[:count]:
                storage.mark_greeted(
                    self.task_id, c.get("key") or self._card_key(c), c.get("title") or "", c.get("company") or "",
                    ts, sub_index=self._sub_index, platform=self.PLATFORM,
                )
            await self._log("SUCCESS", f"51job 本批投递成功 {count} 个（{', '.join(c['title'][:14] for c in selected[:3])}…）")

        await self._close_dialog()
        if not ok and combined:
            await self._log("INFO", f"本批未确认投递成功，弹窗提示：{combined[:120]}")
        return count, False

    async def _close_dialog(self) -> None:
        page = self._page
        assert page
        try:
            await page.evaluate(
                """() => {
                  const vis = (el) => el && getComputedStyle(el).display !== 'none';
                  document.querySelectorAll('.el-dialog__headerbtn, button[aria-label="Close"], .van-popup__close-icon, .van-icon-cross, [class*="popup__close"]')
                    .forEach(b => { if (vis(b)) b.click(); });
                }"""
            )
            await page.wait_for_timeout(500)
            # 若弹窗仍在，尝试点确定/知道了关闭
            await page.evaluate(
                """() => {
                  const vis = (el) => el && el.getBoundingClientRect().width > 0 && getComputedStyle(el).display !== 'none';
                  const dlgs = Array.from(document.querySelectorAll('.el-dialog__wrapper, .el-dialog, .van-popup, [role="dialog"]')).filter(vis);
                  for (const dlg of dlgs) {
                    for (const b of dlg.querySelectorAll('button')) {
                      const t = (b.innerText || '').trim();
                      if (vis(b) && (t === '确定' || t === '知道了' || t === '关闭' || t === '完成')) { b.click(); break; }
                    }
                  }
                }"""
            )
        except Exception:
            pass
