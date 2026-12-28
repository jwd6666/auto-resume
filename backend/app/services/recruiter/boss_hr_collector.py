"""BOSS 招聘者端候选人采集：推荐牛人、搜索牛人（iframe）、新招呼三条业务线。

关键实现原则（结合 Snseam/boss-zhipin-mcp MIT 与 boss-agent-cli MIT 的实证细节）：
1. 只读 GET 请求优先在真实页面里用 XMLHttpRequest 发出（页面安全 SDK 挂钩的是 XHR，
   自动带 Cookie / UA / TLS / __zp_stoken__ 等风控上下文，不伪造 Referer 或浏览器指纹）。
2. 接口返回列表与 DOM 卡片按 expectId（或 encryptGeekId）合并；列表薪资若含 BOSS 私有区字体字符
   （PUA U+E000–F8FF）则用接口 salaryDesc 回填，避免乱码进入粗筛。
3. 搜索输入后核对 input.input_value() == keywords，防止旧关键词结果串线；滚动加载到列表
   连续多轮无新增为止（不能只看首屏）。
4. 新招呼模式下默认「不点开未读会话」（因为点开触发 session/bossEnter 写动作会把候选人标成已读），
   改用只读 historyMsg 接口拼全全部留言；只有显式 allow_mark_read_in_greeting=True 才走 UI 打开会话。
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import time
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlencode, urlsplit

from patchright.async_api import Frame, Page

from ...schemas.recruit import RecruitTaskCreate
from . import recruit_store as store
from .boss_hr_pages import (
    API_CHAT_GEEK_INFO,
    API_CHAT_HISTORY,
    API_GREET_SORT_LIST,
    API_JOB_LIST,
    API_NEW_GREETING_HISTORY,
    API_RECOMMEND_GEEKS,
    API_SEARCH_GEEKS,
    BOSS_CHAT_PAGE,
    CHAT_LIST_ITEM,
    MSG_CARD_TITLE_SELECTOR,
    MSG_FRIEND_SELECTOR,
    PANEL_ACTIVE_TIME_SELECTOR,
    PANEL_BASE_INFO_SELECTOR,
    PANEL_EXPECT_SELECTOR,
    PANEL_NAME_SELECTOR,
    PANEL_POSITION_SELECTOR,
    PANEL_TIMELINE_SELECTOR,
    PANEL_WORK_SELECTOR,
    SEARCH_CARD_SELECTOR,
    SEARCH_INPUT_SELECTOR,
    RiskControlError,
    assert_page_ok,
    check_business_payload,
    ensure_recruiter_page_ready,
    extract_history_messages,
    extract_list_records,
    unwrap_zpdata,
)
from .screener import normalize_geek_card

LogFn = Optional[Callable[[str, str], Awaitable[None]]]


def has_pua(text: Any) -> bool:
    """是否含 Unicode 私有使用区字符（BOSS 加密字体混淆薪资常用）。"""
    s = str(text or "")
    return any(0xE000 <= ord(ch) <= 0xF8FF for ch in s)


async def _emit(log: LogFn, level: str, msg: str) -> None:
    if log:
        try:
            await log(level, msg)
        except Exception:
            pass


# ── 页面内只读 XHR GET（复用页面安全脚本环境与 Cookie 上下文） ──────────────────


async def page_xhr_json(page: Page, path: str, params: Optional[dict] = None, referer: str = "") -> dict:
    """在页面上下文发只读 GET XHR。

    - 硬限制 method 只能是 GET（写动作一律走官方 UI 点击，不在此发起）；
    - 使用 XMLHttpRequest 而非裸 fetch：BOSS 前端 axios/XHR 拦截链可正常挂载风控上下文；
    - 相对 URL 自动拼当前页面 origin（必须 https://www.zhipin.com 或同源招聘域名）。
    """
    clean_path = path if path.startswith("http") else ("https://www.zhipin.com" + path)
    u = urlsplit(clean_path)
    if u.scheme != "https" or (u.hostname or "") not in ("www.zhipin.com", "zhipin.com"):
        raise ValueError(f"拒绝向非 BOSS 域名发请求: {clean_path}")
    qs = {k: v for k, v in (params or {}).items() if v is not None}
    full_url = clean_path + (("&" if "?" in clean_path else "?") + urlencode(qs, doseq=True) if qs else "")

    res = await page.evaluate(
        """async ({url, referer}) => {
            return await new Promise((resolve) => {
                try {
                    const xhr = new XMLHttpRequest();
                    xhr.open('GET', url, true);
                    xhr.withCredentials = true;
                    xhr.timeout = 15000;
                    xhr.setRequestHeader('Accept', 'application/json, text/plain, */*');
                    xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
                    if (referer) {
                        // Referer 属于浏览器禁设头，XHR 由浏览器自动设置，这里通过自定义头由后端容错（不发送 Referer 本身）
                    }
                    xhr.onreadystatechange = () => {
                        if (xhr.readyState === 4) {
                            resolve({status: xhr.status, text: xhr.responseText || ''});
                        }
                    };
                    xhr.onerror = () => resolve({status: -1, text: 'network_error'});
                    xhr.ontimeout = () => resolve({status: -2, text: 'timeout'});
                    xhr.send();
                } catch (e) {
                    resolve({status: -3, text: String(e)});
                }
            });
        }""",
        {"url": full_url, "referer": referer},
    )
    status = int(res.get("status") or 0)
    raw_text = str(res.get("text") or "")
    if status in (401, 403):
        from .boss_hr_pages import LoginRequiredError

        raise LoginRequiredError(f"接口返回 HTTP {status}，招聘端登录态可能已失效")
    if status == 429:
        raise RiskControlError(f"接口返回 HTTP 429 触发限流：{path}", code=429)
    try:
        data = json.loads(raw_text) if raw_text else {}
    except Exception:
        return {"code": -999, "message": f"非 JSON 响应（HTTP {status}）", "raw_preview": raw_text[:120]}
    if isinstance(data, dict):
        check_business_payload(data)
    return data


class ResponseCollector:
    """收集当前页（含 iframe 子帧）匹配 URL 的 JSON 响应，用于与 DOM 列表合并。"""

    def __init__(self, page: Page, url_tokens: list[str]):
        self.page = page
        self.tokens = url_tokens
        self.records: list[dict] = []
        self._pending: set[asyncio.Task] = set()

    def _on_response(self, resp) -> None:
        try:
            url = resp.url or ""
        except Exception:
            return
        if not any(t in url for t in self.tokens):
            return
        if getattr(resp, "status", 200) >= 400:
            return

        async def _read():
            try:
                data = await resp.json()
                if isinstance(data, dict):
                    try:
                        check_business_payload(data)
                    except (RiskControlError, Exception) as exc:
                        # 风控异常单独存成标记，由主流程 drain 时抛出，避免后台 task 静默吞掉
                        if isinstance(exc, RiskControlError):
                            self.records.append({"__risk_error__": str(exc), "__code__": getattr(exc, "code", None)})
                            return
                    self.records.extend(self._extract_from_payload(data))
            except Exception:
                pass

        try:
            task = asyncio.get_running_loop().create_task(_read())
            self._pending.add(task)
            task.add_done_callback(lambda t: self._pending.discard(t))
        except RuntimeError:
            pass

    @staticmethod
    def _extract_from_payload(data: dict) -> list[dict]:
        recs = extract_list_records(data)
        if recs:
            return recs
        zp = unwrap_zpdata(data)
        if isinstance(zp, dict) and ("geekBaseInfo" in zp or "geekName" in zp or "name" in zp):
            return [zp]
        return []

    async def __aenter__(self):
        self.page.on("response", self._on_response)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.page.remove_listener("response", self._on_response)
        if self._pending:
            try:
                await asyncio.wait(list(self._pending), timeout=3.0)
            except Exception:
                pass
        for r in list(self.records):
            if isinstance(r, dict) and r.get("__risk_error__"):
                raise RiskControlError(str(r["__risk_error__"]), code=r.get("__code__"))

    def drain_risk(self) -> None:
        for r in list(self.records):
            if isinstance(r, dict) and r.get("__risk_error__"):
                raise RiskControlError(str(r["__risk_error__"]), code=r.get("__code__"))


# ── 卡片字段与合并（参考 Snseam _merge_details，扩展字段与 PUA 薪资清洗） ─────────


def merge_cards_with_api(rows: list[dict], api_records: list[dict]) -> list[dict]:
    """将 DOM 行与接口 geek 记录合并，并额外保留纯接口记录。

    - 匹配键：expectId / expect_id（优先），否则 encryptGeekId / geekId；
    - DOM 已读到的非空字段不覆盖（除了含 PUA 乱码的薪资）；
    - 接口补充 DOM 拿不到的 encryptGeekId、securityId、salaryDesc、positionName 等；
    - 纯接口独有记录（DOM 还没滚出来）也并入结果，避免接口分页拿到的候选人漏掉。
    """
    by_expect: dict[str, dict] = {}
    by_geek: dict[str, dict] = {}
    for r in api_records:
        if not isinstance(r, dict):
            continue
        exp = str(r.get("expectId") or r.get("expect_id") or r.get("encryptExpectId") or "").strip()
        geek = str(r.get("encryptGeekId") or r.get("geekId") or r.get("encrypt_geek_id") or "").strip()
        if exp and exp not in by_expect:
            by_expect[exp] = r
        if geek and geek not in by_geek:
            by_geek[geek] = r

    out: list[dict] = []
    seen: set[str] = set()

    def _key_of(c: dict) -> str:
        return (
            str(c.get("expect_id") or c.get("expectId") or "").strip()
            or str(c.get("encrypt_geek_id") or c.get("encryptGeekId") or c.get("geekId") or "").strip()
        )

    def _merge_one(dom: dict, api: dict) -> dict:
        norm = normalize_geek_card(dom)
        api_norm = normalize_geek_card(api)
        merged = dict(norm)
        for k, v in api_norm.items():
            if k in ("already_contacted",):
                if v:
                    merged[k] = True
                continue
            cur = merged.get(k)
            if (cur in (None, "", [], {})) and v not in (None, "", [], {}):
                merged[k] = v
        # 加密字体薪资修正
        if (not merged.get("salary") or has_pua(merged.get("salary"))) and api.get("salaryDesc"):
            merged["salary"] = api.get("salaryDesc")
        if has_pua(merged.get("salary")):
            merged["salary"] = ""
        # 会话与接口身份字段强保留
        for raw_k, norm_k in (
            ("securityId", "security_id"),
            ("encryptJid", "job_id"),
            ("jid", "jid"),
            ("lid", "lid"),
            ("friendId", "friend_id"),
            ("encryptJobId", "job_id"),
        ):
            if api.get(raw_k) and not merged.get(norm_k):
                merged[norm_k] = str(api.get(raw_k))
        if dom.get("btn_text"):
            merged["btn_text"] = dom.get("btn_text")
        return merged

    for row in rows:
        exp = str(row.get("expect_id") or row.get("expectId") or "").strip()
        geek = str(row.get("encrypt_geek_id") or row.get("encryptGeekId") or row.get("geekId") or "").strip()
        api = (by_expect.get(exp) if exp else None) or (by_geek.get(geek) if geek else None) or {}
        merged = _merge_one(row, api) if api else normalize_geek_card(row)
        if has_pua(merged.get("salary")):
            merged["salary"] = ""
        k = _key_of(merged)
        if k and k not in seen:
            seen.add(k)
            out.append(merged)

    # 并入接口分页拿到的额外候选人
    for api in api_records:
        m = normalize_geek_card(api)
        if (not m.get("salary") or has_pua(m.get("salary"))) and api.get("salaryDesc"):
            m["salary"] = str(api.get("salaryDesc") or "")
        if has_pua(m.get("salary")):
            m["salary"] = ""
        k = _key_of(m)
        if k and k not in seen:
            seen.add(k)
            out.append(m)
    return out


# DOM 卡片提取（参考 Snseam EXTRACT_CARDS_JS，MIT，针对 li.geek-info-card 与 data-contact 链接）
_EXTRACT_CARDS_JS = """() => {
    const cards = Array.from(document.querySelectorAll('li.geek-info-card, .geek-info-card'));
    const out = [];
    const seen = new Set();
    const reNum = (re, t) => { const m = t.match(re); return m ? m[0] : ''; };
    for (const el of cards) {
        const link = el.querySelector('a[data-contact]') || el.querySelector('[data-expect]');
        const exp = (link && link.getAttribute('data-expect')) || el.getAttribute('data-expectid') || el.getAttribute('data-expect') || '';
        const lid = (link && link.getAttribute('data-lid')) || el.getAttribute('data-lid') || '';
        const jid = (link && link.getAttribute('data-jid')) || el.getAttribute('data-jid') || '';
        const key = exp || (lid + '|' + jid + '|' + (el.innerText || '').slice(0, 40));
        if (seen.has(key)) continue;
        seen.add(key);
        const text = (el.innerText || '').replace(/\\s+/g, ' ').trim();
        const nameEl = el.querySelector('.geek-name, .name, [class*="name"]');
        const btnEl = Array.from(el.querySelectorAll('button, a, span')).find(b => {
            const bt = (b.innerText || '').trim();
            return bt === '打招呼' || bt === '立即沟通' || bt === '继续沟通' || bt === '已沟通' || bt === '沟通';
        });
        const degreeM = text.match(/博士|硕士|本科|大专|专科|高中|中专/);
        const expM = text.match(/\\d+\\s*[-~]\\s*\\d+\\s*年|\\d+\\s*年经验|\\d+\\s*年|应届|在校生|在校/);
        const ageM = text.match(/\\d{2}\\s*岁/);
        const salaryM = text.match(/\\d+\\s*[-~]\\s*\\d+\\s*[Kk万](?:\\s*·\\s*\\d+薪)?|\\d+\\s*[-~]\\s*\\d+\\s*元|面议/);
        const actM = text.match(/刚刚活跃|今日活跃|3日内活跃|本周活跃|本月活跃|近半年活跃|在职[^\\s]{0,6}|离职[^\\s]{0,6}|暂不考虑/);
        out.push({
            expectId: exp,
            lid: lid,
            jid: jid,
            name: nameEl ? (nameEl.innerText || '').trim() : '',
            degree: degreeM ? degreeM[0] : '',
            experience_text: expM ? expM[0].replace(/\\s+/g, '') : '',
            age_text: ageM ? ageM[0].replace(/\\s+/g, '') : '',
            salary: salaryM ? salaryM[0].replace(/\\s+/g, '') : '',
            job_status: actM ? actM[0] : '',
            btn_text: btnEl ? (btnEl.innerText || '').trim() : '',
            already_contacted: !!(btnEl && /已沟通|继续沟通/.test(btnEl.innerText || '')),
            full_text: text.slice(0, 500),
        });
    }
    return out;
}"""


async def extract_dom_cards(frame: Frame) -> list[dict]:
    try:
        rows = await frame.evaluate(_EXTRACT_CARDS_JS)
        return [r for r in (rows or []) if isinstance(r, dict)]
    except Exception:
        return []


# ── 在招职位同步 ──────────────────────────────────────────────────────────────


def extract_jobs_from_payload(payload: Any) -> list[dict]:
    zp = unwrap_zpdata(payload)
    raw_list: list = []
    if isinstance(zp, list):
        raw_list = zp
    elif isinstance(zp, dict):
        for k in ("jobList", "list", "jobs", "items", "result", "positions", "geekJobList"):
            if isinstance(zp.get(k), list):
                raw_list = zp[k]
                break
    out: list[dict] = []
    for j in raw_list:
        if not isinstance(j, dict):
            continue
        boss_id = str(j.get("encryptId") or j.get("encryptJobId") or j.get("jobIdStr") or j.get("jobId") or "").strip()
        name = str(j.get("jobName") or j.get("positionName") or j.get("title") or j.get("name") or "").strip()
        if not name and not boss_id:
            continue
        city = str(j.get("cityName") or j.get("locationName") or j.get("city") or "").strip()
        salary = str(j.get("salaryDesc") or j.get("salary") or "").strip()
        deg = str(j.get("degreeName") or j.get("degreeDesc") or j.get("degree") or "").strip()
        exp = str(j.get("experienceName") or j.get("experienceDesc") or j.get("experience") or "").strip()
        jd = str(j.get("postDescription") or j.get("description") or j.get("jobDesc") or j.get("jd") or "").strip()
        jd_text = "\n".join(x for x in [f"职位：{name}", f"工作城市：{city}" if city else "", f"薪资：{salary}" if salary else "", f"学历要求：{deg}" if deg else "", f"经验要求：{exp}" if exp else "", jd] if x)
        out.append(
            {
                "boss_job_id": boss_id,
                "name": name or f"职位 {boss_id}",
                "city": city,
                "salary_desc": salary,
                "jd_text": jd_text,
                "job_status": str(j.get("jobStatusDesc") or j.get("statusDesc") or j.get("jobStatus") or ""),
                "encrypt_boss_id": str(j.get("encryptJobId") or (boss_id if not boss_id.isdigit() else "")),
            }
        )
    return out


async def sync_boss_jobs(page: Page, log: LogFn = None) -> list[dict]:
    """同步企业账号在招职位列表（只读）。XHR 失败时导航到职位管理页拦截真实响应兜底。"""
    jobs: list[dict] = []
    try:
        for page_no in range(1, 4):
            data = await page_xhr_json(page, API_JOB_LIST, {"page": page_no})
            rows = extract_jobs_from_payload(data)
            if not rows:
                break
            jobs.extend(rows)
            if len(rows) < 10:
                break
    except Exception as e:
        await _emit(log, "WARN", f"接口方式拉取职位列表未成功（{str(e)[:80]}），尝试页面导航拦截")

    if not jobs:
        async with ResponseCollector(page, ["job/data/list", "zpjob/job/list"]) as rc:
            try:
                await page.goto("https://www.zhipin.com/web/frame/job_v2/list", wait_until="domcontentloaded", timeout=30000)
            except Exception:
                pass
            for _ in range(12):
                await assert_page_ok(page)
                await asyncio.sleep(1)
                for r in rc.records:
                    jobs.extend(extract_jobs_from_payload(r))
                if jobs:
                    break
            # 尝试从主聊天页左侧菜单「职位管理」进入再抓
            if not jobs:
                try:
                    await page.goto(BOSS_CHAT_PAGE, wait_until="domcontentloaded", timeout=30000)
                    await asyncio.sleep(3)
                    await page.evaluate(
                        """() => {
                            const els = Array.from(document.querySelectorAll('a, li, span, div'));
                            const t = els.find(el => (el.textContent || '').trim() === '职位管理' && el.getBoundingClientRect().width > 0);
                            if (t) t.click();
                        }"""
                    )
                    await asyncio.sleep(4)
                    for r in rc.records:
                        jobs.extend(extract_jobs_from_payload(r))
                except Exception:
                    pass

    # 按 encryptJobId 去重（优先保留非纯数字 encryptId 作为 BOSS 页面使用的 encryptJobId）
    dedup: dict[str, dict] = {}
    for j in jobs:
        key = j.get("boss_job_id") or j.get("name", "")
        if key not in dedup:
            dedup[key] = j
        else:
            old = dedup[key]
            # 合并更完整的 JD
            if len(j.get("jd_text") or "") > len(old.get("jd_text") or ""):
                old["jd_text"] = j["jd_text"]
            if not old.get("city") and j.get("city"):
                old["city"] = j["city"]
            if not old.get("salary_desc") and j.get("salary_desc"):
                old["salary_desc"] = j["salary_desc"]
            if str(j.get("boss_job_id", "")).isdigit() and str(old.get("boss_job_id", "")) and not str(old.get("boss_job_id", "")).isdigit():
                pass
            elif j.get("encrypt_boss_id"):
                old["boss_job_id"] = j["encrypt_boss_id"]
    result = list(dedup.values())
    await _emit(log, "INFO", f"同步到 {len(result)} 个 BOSS 在招/历史职位")
    return result


# ── 推荐牛人采集 ──────────────────────────────────────────────────────────────


async def _frame_scroll_step(frame: Frame) -> None:
    """在 iframe 内滚动加载（window 与可滚动列表容器都尝试，避免单点失效）。"""
    try:
        await frame.evaluate(
            """() => {
                window.scrollBy(0, 800);
                const sels = ['.geek-list', '.recommend-list', '.candidate-list', '[class*="geek-list"]'];
                for (const s of sels) {
                    for (const el of document.querySelectorAll(s)) {
                        if (el.scrollHeight > el.clientHeight + 50) {
                            el.scrollTop = el.scrollTop + Math.min(800, el.clientHeight * 0.8);
                        }
                    }
                }
            }"""
        )
    except Exception:
        pass


async def _select_recommend_job(page: Page, frame: Frame, job: dict, log: LogFn) -> None:
    boss_jid = str(job.get("boss_job_id") or "").strip()
    name = str(job.get("name") or "").strip()
    if not boss_jid and not name:
        return
    # 1. 若当前 frame URL 的 jobid 与目标不同，尝试在推荐页下拉框选择目标职位（更像真人）
    cur_jobid = ""
    try:
        q = parse_qs(urlsplit(frame.url).query)
        cur_jobid = (q.get("jobid") or [""])[0]
    except Exception:
        pass

    if boss_jid and cur_jobid and cur_jobid == boss_jid:
        return

    if name:
        try:
            # 只点击一个最匹配的职位选择器入口，绝不连续乱点多个候选元素
            clicked = bool(
                await frame.evaluate(
                    """() => {
                        const sels = ['.job-select', '.position-select', '[class*="job-select"]', '[class*="position-select"]', '.select-box'];
                        for (const s of sels) {
                            const el = document.querySelector(s);
                            if (el) {
                                const r = el.getBoundingClientRect();
                                if (r.width > 40 && r.height > 10 && r.height < 80) { el.click(); return true; }
                            }
                        }
                        return false;
                    }"""
                )
            )
            if not clicked:
                raise RuntimeError("no job selector trigger")
            await asyncio.sleep(0.8)
            clicked_opt = bool(
                await frame.evaluate(
                    """(jobName) => {
                        const opts = Array.from(document.querySelectorAll('li, .option, .select-item, [class*="option"], [class*="item"]'));
                        const match = opts.filter(el => {
                            const t = (el.textContent || '').trim();
                            const r = el.getBoundingClientRect();
                            return r.width > 40 && r.height > 15 && r.height < 80 && t.includes(jobName) && t.length < jobName.length + 40;
                        });
                        if (!match.length) return false;
                        match.sort((a, b) => (a.textContent || '').length - (b.textContent || '').length);
                        match[0].click();
                        return true;
                    }""",
                    name,
                )
            )
            if clicked_opt:
                await asyncio.sleep(2.5)
                await _emit(log, "INFO", f"已在推荐牛人页切换职位：{name}")
                return
        except Exception:
            pass

    # 2. 直接改推荐 iframe URL 的 jobid（官方路由参数）
    if boss_jid:
        try:
            await frame.evaluate(
                """(jid) => {
                    const u = new URL(window.location.href);
                    u.searchParams.set('jobid', jid);
                    window.location.href = u.toString();
                }""",
                boss_jid,
            )
            await asyncio.sleep(3)
            await _emit(log, "INFO", f"已通过推荐页参数切换职位 jobid={boss_jid}")
        except Exception as e:
            await _emit(log, "WARN", f"切换推荐职位未完成，将按页面当前职位采集（{str(e)[:60]}）")


async def collect_recommend(
    page: Page,
    job: dict,
    cfg: RecruitTaskCreate,
    log: LogFn = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> list[dict]:
    frame = await ensure_recruiter_page_ready(page, "recommend")
    await _emit(log, "INFO", "已进入 BOSS「推荐牛人」页面，准备采集列表")
    await _select_recommend_job(page, frame, job, log)

    collected: dict[str, dict] = {}
    api_pool: list[dict] = []
    stagnant = 0

    async with ResponseCollector(page, ["rec/geek/list", "geek/recommend"]) as rc:
        for round_no in range(25):
            if should_stop and should_stop():
                break
            await assert_page_ok(page)
            rc.drain_risk()
            api_pool.extend(rc.records)
            rc.records.clear()

            # 页面滚动 2 轮拿更多卡片
            for _ in range(2):
                await _frame_scroll_step(frame)
                await asyncio.sleep(random.uniform(1.8, 2.8))

            dom_rows = await extract_dom_cards(frame)
            merged = merge_cards_with_api(dom_rows, api_pool)

            # 若前 2 页通过只读接口分页补齐（接口字段比 DOM 更全，含 securityId / encryptGeekId）
            boss_jid = str(job.get("boss_job_id") or job.get("boss_job_id") or "")
            for page_no in (1, 2):
                if not boss_jid or len(merged) >= cfg.max_list_count:
                    break
                try:
                    data = await page_xhr_json(
                        page,
                        API_RECOMMEND_GEEKS,
                        {
                            "jobId": boss_jid,
                            "page": page_no,
                            "age": "16,-1",
                            "school": "0",
                            "activation": str(cfg.activeness or 0),
                            "recentNotView": "0",
                            "gender": "0",
                            "exchangeResumeWithColleague": "0",
                            "major": "0",
                            "switchJobFrequency": "0",
                            "keyword1": "-1",
                            "degree": "0",
                            "experience": "0",
                            "intention": "0",
                            "salary": "0",
                            "coverScreenMemory": "0",
                            "cardType": "0",
                        },
                    )
                    api_pool.extend(extract_list_records(data))
                except Exception as e:
                    await _emit(log, "WARN", f"推荐列表接口第 {page_no} 页读取未成功（{str(e)[:60]}），继续使用页面卡片")
                    break

            merged = merge_cards_with_api(dom_rows, api_pool)
            prev_n = len(collected)
            for c in merged:
                key = c.get("expect_id") or c.get("encrypt_geek_id")
                if key and key not in collected:
                    collected[key] = c
            added = len(collected) - prev_n
            await _emit(log, "INFO", f"推荐列表第 {round_no + 1} 轮：累计采集 {len(collected)} 人（本轮新增 {added}）")

            if len(collected) >= cfg.max_list_count:
                break
            if added == 0:
                stagnant += 1
                if stagnant >= 3:
                    await _emit(log, "INFO", "连续 3 轮滚动无新候选人加载，推荐列表采集结束")
                    break
            else:
                stagnant = 0

    result = list(collected.values())[: cfg.max_list_count]
    return result


# ── 搜索牛人采集 ──────────────────────────────────────────────────────────────


def build_search_params(cfg: RecruitTaskCreate, boss_job_id: str = "", page_no: int = 1) -> dict:
    """构造与官方搜索页一致的查询参数（参考 boss-agent-cli search_geeks 实证参数）。"""
    city_code = cfg.city_code or "-2"
    filter_params = json.dumps(
        {
            "sortType": 1,
            "region": {"cityCode": city_code, "cityName": "", "areas": []},
            "overSeaWorkExperience": 0,
            "overSeaWorkLanguage": 0,
            "overSeaWorkWill": 0,
            "manageExperience": 0,
        },
        separators=(",", ":"),
    )
    params = {
        "page": page_no,
        "keywords": cfg.keywords or "",
        "tag": "",
        "city": city_code,
        "gender": "-1",  # 不启用性别筛选
        "experience": cfg.experience or "-1,-1",
        "salary": cfg.salary or "-1,-1",
        "age": "-1,-1",  # 不启用年龄筛选
        "applyStatus": "-1",
        "degree": cfg.degree or "-1,-1",
        "switchFreq": 0,
        "manageExperience": 0,
        "geekJobRequirements": 0,
        "exchangeResume": 0,
        "viewResume": 0,
        "firstDegree": 0,
        "queryAnd": 0,
        "source": 4,
        "activeness": cfg.activeness or 0,
        "defaultCondition": 2,
        "hasRcd": 0,
        "filterParams": filter_params,
    }
    if boss_job_id:
        params["jobId"] = boss_job_id
    return params


def check_search_throttle(daily_limit: int) -> None:
    """搜索限流硬检查（持久化日计数 + 两次关键词搜索最小间隔）。"""
    used = store.get_daily_counter("search")
    if used >= daily_limit:
        raise RiskControlError(f"今日搜索次数已达设定上限（{used}/{daily_limit}），请明日再搜或调大上限")
    st = store.kv_get_json("search_throttle_state", {}) or {}
    last_ts = float(st.get("last_ts", 0) or 0)
    elapsed = time.time() - last_ts
    min_interval = 20.0
    if last_ts and elapsed < min_interval:
        # 不抛错，交给调用方 sleep 等待
        return


async def wait_search_throttle(daily_limit: int, log: LogFn = None) -> None:
    check_search_throttle(daily_limit)
    st = store.kv_get_json("search_throttle_state", {}) or {}
    last_ts = float(st.get("last_ts", 0) or 0)
    if last_ts:
        elapsed = time.time() - last_ts
        wait_s = 20.0 - elapsed + random.uniform(0, 5)
        if wait_s > 0:
            await _emit(log, "INFO", f"搜索限流保护：距离上次关键词搜索间隔较近，等待 {wait_s:.0f} 秒")
            for _ in range(int(wait_s)):
                await asyncio.sleep(1)


def record_search_submission() -> None:
    store.incr_daily_counter("search", 1)
    store.kv_set_json("search_throttle_state", {"last_ts": time.time()})


async def collect_search(
    page: Page,
    job: dict,
    cfg: RecruitTaskCreate,
    log: LogFn = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> list[dict]:
    keywords = (cfg.keywords or "").strip() or str(job.get("name") or "").strip()
    if not keywords:
        raise ValueError("搜索牛人模式必须填写搜索关键词（或在职位档案中填写职位名）")

    frame = await ensure_recruiter_page_ready(page, "search")
    await _emit(log, "INFO", f"已进入 BOSS「搜索」牛人页，准备搜索关键词：{keywords}")

    used_today = store.get_daily_counter("search")
    await _emit(log, "INFO", f"今日已发起关键词搜索 {used_today}/{cfg.daily_search_limit} 次（持久化计数）")
    await wait_search_throttle(cfg.daily_search_limit, log)
    await assert_page_ok(page)

    # 在搜索 iframe 输入关键词并回车（参考 Snseam：必须核对 input_value 与关键词一致）
    input_loc = frame.locator(SEARCH_INPUT_SELECTOR).first
    try:
        await input_loc.click(timeout=5000)
        await input_loc.fill("")
        await input_loc.fill(keywords)
        await asyncio.sleep(random.uniform(0.4, 0.9))
        await input_loc.press("Enter")
        record_search_submission()
    except Exception as e:
        raise RiskControlError(f"搜索输入框操作失败（可能页面结构变更或触发风控）：{str(e)[:100]}")

    await asyncio.sleep(random.uniform(2.5, 4.0))
    try:
        cur_val = await input_loc.input_value(timeout=3000)
        if cur_val.strip() != keywords:
            await _emit(log, "WARN", f"搜索框当前值为「{cur_val}」，与目标「{keywords}」不一致，重新输入")
            await input_loc.fill("")
            await input_loc.fill(keywords)
            await input_loc.press("Enter")
            record_search_submission()
            await asyncio.sleep(3)
    except Exception:
        pass

    collected: dict[str, dict] = {}
    api_pool: list[dict] = []
    stagnant = 0

    async with ResponseCollector(page, ["search/geeks", "geeks.json"]) as rc:
        for round_no in range(20):
            if should_stop and should_stop():
                break
            await assert_page_ok(page)
            rc.drain_risk()
            api_pool.extend(rc.records)
            rc.records.clear()

            for _ in range(2):
                await _frame_scroll_step(frame)
                await asyncio.sleep(random.uniform(2.0, 3.0))

            dom_rows = await extract_dom_cards(frame)
            boss_jid = str(job.get("boss_job_id") or "")
            # 接口分页补齐（官方搜索分页接口字段完整）
            for page_no in (round_no * 2 + 1, round_no * 2 + 2):
                if page_no > 6 or len(collected) >= cfg.max_list_count:
                    break
                try:
                    data = await page_xhr_json(
                        page,
                        API_SEARCH_GEEKS,
                        build_search_params(cfg, boss_jid, page_no),
                        referer="https://www.zhipin.com/web/frame/search/",
                    )
                    recs = extract_list_records(data)
                    if not recs:
                        break
                    api_pool.extend(recs)
                except RiskControlError:
                    raise
                except Exception as e:
                    await _emit(log, "WARN", f"搜索接口第 {page_no} 页未成功（{str(e)[:60]}），仅使用页面已加载卡片")
                    break

            merged = merge_cards_with_api(dom_rows, api_pool)
            prev_n = len(collected)
            for c in merged:
                key = c.get("expect_id") or c.get("encrypt_geek_id")
                if key and key not in collected:
                    collected[key] = c
            added = len(collected) - prev_n
            await _emit(log, "INFO", f"搜索第 {round_no + 1} 轮：累计采集 {len(collected)} 人（本轮新增 {added}）")
            if len(collected) >= cfg.max_list_count:
                break
            if added == 0:
                stagnant += 1
                if stagnant >= 3:
                    await _emit(log, "INFO", "搜索列表连续无新增，采集结束")
                    break
            else:
                stagnant = 0

    return list(collected.values())[: cfg.max_list_count]


# ── 新招呼 / 主动投递采集 ─────────────────────────────────────────────────────


def _pick_job_id_field(raw: dict) -> str:
    return str(
        raw.get("encryptJobId")
        or raw.get("encJobId")
        or (raw.get("jobId") if str(raw.get("jobId") or "") and not str(raw.get("jobId")).isdigit() else "")
        or ""
    ).strip()


async def _click_new_greeting_tab(page: Page) -> bool:
    """点击沟通页的「新招呼」标签（只点短文本可见节点，避免误点外层大容器）。"""
    return bool(
        await page.evaluate(
            """() => {
                const all = Array.from(document.querySelectorAll('li, a, div, span, button'));
                const cand = all.filter(el => {
                    const t = (el.textContent || '').replace(/\\s+/g, '');
                    const r = el.getBoundingClientRect();
                    return r.width > 10 && r.height > 10 && t.startsWith('新招呼') && t.length <= 10;
                });
                if (!cand.length) return false;
                cand.sort((a, b) => (a.textContent || '').length - (b.textContent || '').length);
                cand[0].click();
                return true;
            }"""
        )
    )


async def _read_panel_dom_texts(page: Page, selector: str) -> list[str]:
    try:
        return await page.evaluate(
            """(sel) => Array.from(document.querySelectorAll(sel))
                .map(el => (el.innerText || el.textContent || '').trim()).filter(Boolean)""",
            selector,
        )
    except Exception:
        return []


async def read_open_conversation_fields(page: Page) -> dict:
    """读取当前已打开会话的面板字段与全部留言（用户显式允许点开已读时使用）。"""
    name_list = await _read_panel_dom_texts(page, PANEL_NAME_SELECTOR)
    base_list = await _read_panel_dom_texts(page, PANEL_BASE_INFO_SELECTOR)
    pos_list = await _read_panel_dom_texts(page, PANEL_POSITION_SELECTOR)
    exp_list = await _read_panel_dom_texts(page, PANEL_EXPECT_SELECTOR)
    act_list = await _read_panel_dom_texts(page, PANEL_ACTIVE_TIME_SELECTOR)
    work_list = await _read_panel_dom_texts(page, PANEL_WORK_SELECTOR)
    friend_msgs = await _read_panel_dom_texts(page, MSG_FRIEND_SELECTOR)
    sys_cards = await _read_panel_dom_texts(page, MSG_CARD_TITLE_SELECTOR)
    base_join = " ".join(base_list)
    exp_join = " ".join(exp_list)
    return {
        "panel_name": name_list[0] if name_list else "",
        "base_info_text": base_join,
        "active_text": act_list[0] if act_list else "",
        "position_text": pos_list[0] if pos_list else "",
        "expect_text": exp_join,
        "work_list_text": "\n".join(work_list),
        "messages": list(dict.fromkeys(friend_msgs)),
        "system_cards": list(dict.fromkeys(sys_cards)),
        "combined_summary": "\n".join(x for x in [base_join, " | ".join(exp_list), "\n".join(work_list)] if x),
    }


async def _read_readonly_chat_context(page: Page, raw: dict, card: dict, log: LogFn = None) -> tuple[str, str]:
    """不点开会话、不触发已读的只读上下文读取：historyMsg(gid) + chat/geek/info。

    返回 (greeting_all_text, extra_summary)。
    """
    friend_id = str(card.get("friend_id") or raw.get("friendId") or raw.get("gid") or "")
    texts: list[str] = []
    extra_parts: list[str] = []

    if friend_id and friend_id.isdigit():
        try:
            hist = await page_xhr_json(page, API_CHAT_HISTORY, {"gid": int(friend_id), "c": 50, "src": 0})
            msgs = extract_history_messages(hist)
            for m in msgs:
                if m.get("is_self"):
                    continue
                t = (m.get("text") or "").strip()
                if t and not t.startswith("[卡片动作") and t not in texts:
                    texts.append(t)
        except Exception as e:
            await _emit(log, "WARN", f"只读读取会话历史未成功（{str(e)[:50]}），仅使用列表摘要")

    # 卡片自带的最近一条招呼/摘要也拼进来（防止 historyMsg 权限受限时丢信息）
    last_msg = str(raw.get("lastMsgContent") or raw.get("lastMessage") or raw.get("msg") or raw.get("greeting") or raw.get("summary") or "").strip()
    if last_msg and last_msg not in texts:
        texts.append(last_msg)

    geek_id = card.get("encrypt_geek_id") or ""
    if geek_id:
        try:
            info = await page_xhr_json(page, API_CHAT_GEEK_INFO, {"uid": geek_id, "encryptGeekId": geek_id})
            zp = unwrap_zpdata(info)
            if isinstance(zp, dict):
                for k in ("geekCard", "geekInfo", "geekBaseInfo", "baseInfo"):
                    if isinstance(zp.get(k), dict):
                        extra_parts.append(json.dumps(zp[k], ensure_ascii=False)[:800])
        except Exception:
            pass

    return "\n".join(texts).strip(), "\n".join(extra_parts).strip()


async def collect_greetings(
    page: Page,
    job: dict,
    cfg: RecruitTaskCreate,
    log: LogFn = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> list[dict]:
    """采集「沟通 → 新招呼」列表及每位候选人的招呼全文与卡片信息。

    默认不点击会话行（不触发 bossEnter 已读写动作）；若 allow_mark_read_in_greeting=True，
    则逐个点开会话并校验面板姓名一致后读取完整留言与侧栏履历。
    """
    try:
        await page.goto(BOSS_CHAT_PAGE, wait_until="domcontentloaded", timeout=30000)
    except Exception:
        pass
    await asyncio.sleep(3)
    await assert_page_ok(page)

    api_raw_records: list[dict] = []
    async with ResponseCollector(page, ["greetSort/getList", "newgreeting/getHistoryList", "filterByLabel"]) as rc:
        clicked_tab = await _click_new_greeting_tab(page)
        if not clicked_tab:
            await _emit(log, "WARN", "未在页面顶部找到「新招呼」标签，尝试读取默认沟通列表并按未读标记过滤")
        else:
            await _emit(log, "INFO", "已切换到「新招呼」标签，等待列表加载")
        await asyncio.sleep(4)
        rc.drain_risk()

        # 补充只读 GET：打招呼/新招呼排序列表接口
        for ep_path in (API_GREET_SORT_LIST, API_NEW_GREETING_HISTORY):
            try:
                params: dict[str, Any] = {"page": 1}
                if job.get("boss_job_id"):
                    params["encJobId"] = job["boss_job_id"]
                data = await page_xhr_json(page, ep_path, params)
                recs = extract_list_records(data)
                api_raw_records.extend(recs)
                await _emit(log, "INFO", f"只读接口 {ep_path.split('/')[-1]} 返回 {len(recs)} 条记录")
            except RiskControlError:
                raise
            except Exception as e:
                await _emit(log, "WARN", f"只读接口 {ep_path.split('/')[-1]} 读取失败（{str(e)[:50]}）")

        for _ in range(3):
            if should_stop and should_stop():
                break
            try:
                await page.evaluate(
                    """() => {
                        const c = document.querySelector('.user-list, .chat-user-list');
                        if (c) c.scrollTop = c.scrollTop + 600;
                    }"""
                )
                await asyncio.sleep(1.5)
            except Exception:
                pass
        rc.drain_risk()
        api_raw_records.extend(rc.records)
        rc.records.clear()

    # 归一化接口记录并去重
    norm_map: dict[str, dict] = {}
    for raw in api_raw_records:
        if not isinstance(raw, dict):
            continue
        # 新招呼列表里候选人信息可能嵌在 geek 字段，已在外层 unwrap_geek_item 展开；保留会话关键字段
        card = normalize_geek_card(raw)
        card["friend_id"] = str(card.get("friend_id") or raw.get("friendId") or raw.get("gid") or "")
        card["_raw_job_id"] = _pick_job_id_field(raw) or str(card.get("job_id") or "")
        card["_job_name_from_chat"] = str(raw.get("jobName") or raw.get("positionName") or raw.get("jobTitle") or "")
        unread_cnt = raw.get("unReadCount", raw.get("unreadCount", raw.get("unread", 0)))
        try:
            card["_unread"] = int(unread_cnt or 0) > 0
        except (TypeError, ValueError):
            card["_unread"] = bool(unread_cnt)
        key = card.get("encrypt_geek_id") or card.get("expect_id") or card.get("friend_id") or card.get("name")
        if key and (key not in norm_map or card["_unread"]):
            norm_map[key] = card

    # 合并聊天 DOM 行（补未读红点与姓名）
    try:
        dom_items = await page.evaluate(
            """(itemSel) => Array.from(document.querySelectorAll(itemSel)).map((el, idx) => {
                const nameEl = el.querySelector('.geek-name');
                const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                const hasBadge = !!(el.querySelector('[class*="unread"], [class*="badge"], [class*="red-dot"], [class*="count"]') || /\\d{1,3}/.test((el.querySelector('[class*="badge"], [class*="unread"]') || {}).innerText || ''));
                const dataId = el.getAttribute('data-id') || el.getAttribute('data-uid') || el.getAttribute('data-friendid') || '';
                return {idx, name: nameEl ? (nameEl.innerText || '').trim() : '', text: t.slice(0, 300), badge: hasBadge, dataId};
            })""",
            CHAT_LIST_ITEM,
        )
    except Exception:
        dom_items = []

    if not norm_map and dom_items:
        for d in dom_items[: cfg.max_list_count]:
            ck = f"dom:{d.get('dataId') or d.get('name') or d.get('idx')}"
            norm_map[ck] = {
                "name": d.get("name") or "未知候选人",
                "friend_id": str(d.get("dataId") or ""),
                "summary": d.get("text") or "",
                "full_text": d.get("text") or "",
                "greeting_text": d.get("text") or "",
                "_unread": bool(d.get("badge")),
                "_dom_index": d.get("idx"),
                "_raw_job_id": "",
            }
    else:
        # 把 DOM 未读/lastMessage 文本并入同名候选人卡片
        by_name: dict[str, list[dict]] = {}
        for d in dom_items:
            if d.get("name"):
                by_name.setdefault(d["name"], []).append(d)
        for card in norm_map.values():
            cands = by_name.get(card.get("name") or "", [])
            if len(cands) == 1:
                d = cands[0]
                card["_dom_index"] = d.get("idx")
                if d.get("text") and d["text"] not in card.get("full_text", ""):
                    card["full_text"] = (card.get("full_text", "") + " " + d["text"]).strip()
                    if not card.get("greeting_text"):
                        card["greeting_text"] = d["text"]
                if d.get("badge"):
                    card["_unread"] = True

    items = list(norm_map.values())[: cfg.max_list_count]
    # 优先处理未读的新招呼
    items.sort(key=lambda c: (0 if c.get("_unread") else 1))

    out: list[dict] = []
    await _emit(log, "INFO", f"新招呼列表共获取 {len(items)} 位候选人，开始读取全部招呼留言与卡片详情（{('点开读会话' if cfg.allow_mark_read_in_greeting else '只读模式，不触发已读')}）")
    for i, card in enumerate(items):
        if should_stop and should_stop():
            break
        await assert_page_ok(page)
        # 拉全留言文本
        greeting_all = str(card.get("greeting_text") or "").strip()
        raw_like = {
            "lastMsgContent": greeting_all,
            "friendId": card.get("friend_id"),
        }
        extra_summary = ""
        if card.get("friend_id") and str(card["friend_id"]).isdigit():
            g_txt, extra_summary = await _read_readonly_chat_context(page, raw_like, card, log)
            if g_txt:
                greeting_all = g_txt
        elif not card.get("friend_id") and i == 0 and not cfg.allow_mark_read_in_greeting:
            await _emit(log, "WARN", "部分列表记录缺少数字 friendId，已使用卡片可见摘要作为留言文本（可在高级选项开启「允许点开新招呼会话」读取完整留言）")

        # 显式允许点开已读时：通过 DOM 行或按姓名点开会话，并核对右侧面板姓名
        if cfg.allow_mark_read_in_greeting:
            dom_idx = card.get("_dom_index")
            opened = False
            try:
                if dom_idx is not None:
                    row = page.locator(CHAT_LIST_ITEM).nth(int(dom_idx))
                    if await row.count() and await row.is_visible(timeout=1500):
                        await row.click(timeout=3000)
                        await asyncio.sleep(random.uniform(1.8, 2.6))
                        opened = True
            except Exception:
                opened = False
            if opened:
                fields = await read_open_conversation_fields(page)
                if fields["panel_name"] and card.get("name") and card["name"] not in fields["panel_name"] and fields["panel_name"] not in card["name"]:
                    # 身份不一致：不采用这次打开的面板数据，只保留卡片与只读信息
                    await _emit(log, "WARN", f"会话面板姓名「{fields['panel_name']}」与目标「{card['name']}」不一致，已丢弃该面板内容")
                else:
                    if fields["messages"]:
                        greeting_all = "\n".join(fields["messages"] + fields["system_cards"])
                    extra_summary = fields["combined_summary"]
                    if fields["work_list_text"]:
                        card["full_text"] = (card.get("full_text", "") + "\n" + fields["work_list_text"]).strip()

        card["greeting_text"] = greeting_all.strip()
        if extra_summary:
            card["full_text"] = (card.get("full_text", "") + "\n" + extra_summary).strip()
            card["summary"] = ((card.get("summary") or "") + " " + extra_summary)[:600]
        out.append(card)
        await asyncio.sleep(random.uniform(1.5, 2.5))

    return out


# ── 新招呼候选人匹配对应在招职位规则 ──────────────────────────────────────────


def resolve_job_for_candidate(card: dict, default_job: dict, all_jobs: list[dict]) -> tuple[dict, str, bool]:
    """根据候选人沟通职位 boss_job_id / job_name 找最匹配的本地职位档案。

    返回 (用于评分的 job 字典, 所属 job_ref, 是否精确匹配到本地职位档案)。
    - 精确匹配：候选人属于哪个职位就用哪个职位的 JD/人才画像评分，且候选人入库到对应 job_ref；
    - 未匹配到本地档案：用默认任务职位规则评分，并在卡片写入 job_id 对应的原始 boss_job_id。
    """
    raw_jid = str(card.get("_raw_job_id") or card.get("job_id") or "").strip()
    if raw_jid:
        for j in all_jobs:
            bj = str(j.get("boss_job_id") or "")
            if bj and (bj == raw_jid or (bj.isdigit() and raw_jid.isdigit() and bj == raw_jid)):
                return j, j["id"], True

    jname = str(card.get("_job_name_from_chat") or "").strip()
    if jname:
        for j in all_jobs:
            if j.get("name") and (jname in j["name"] or j["name"] in jname):
                return j, j["id"], True
    return default_job, default_job["id"], False
