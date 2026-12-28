"""BOSS 招聘者端页面/接口常量、风控与登录门禁、响应解析纯函数。

页面与 iframe 定位参考 Snseam/boss-zhipin-mcp（MIT License）：
  搜索/推荐页嵌套在同源 iframe（#searchContent iframe -> /web/frame/search 或 /web/frame/recommend）。
接口路径参考 can4hou6joeng4/boss-agent-cli recruiter.yaml（MIT License）。
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional
from urllib.parse import urlsplit

from patchright.async_api import Frame, Page

PROFILE_KEY = "boss_recruiter"

BASE_URL = "https://www.zhipin.com"
BOSS_RECRUIT_LOGIN_URL = "https://www.zhipin.com/web/user/?intent=1"  # 企业版/招聘者登录入口
BOSS_CHAT_PAGE = "https://www.zhipin.com/web/chat/index"
BOSS_RECOMMEND_PAGE = "https://www.zhipin.com/web/chat/recommend"
BOSS_SEARCH_PAGE = "https://www.zhipin.com/web/chat/search"

SEARCH_IFRAME_SELECTOR = "#searchContent iframe"
SEARCH_FRAME_URL_KEYWORDS = ("/web/frame/search", "/web/frame/recommend")
RECOMMEND_FRAME_URL_KEYWORDS = ("/web/frame/recommend",)
SEARCH_MENU_SELECTOR = "dl.menu-geeksearch, a[ka='menu-geek-search']"
SEARCH_MENU_FALLBACK_LOCATOR = 'dl.menu-geeksearch, a[ka="menu-geek-search"], a:has-text("搜索牛人"), div[role="menuitem"]:has-text("搜索")'
RECOMMEND_MENU_SELECTOR = 'dl:has-text("推荐牛人"), a:has-text("推荐牛人"), [class*="menu"]:has-text("推荐牛人")'
NEW_GREETING_TAB_SELECTOR = '[class*="tab"]:has-text("新招呼"), li:has-text("新招呼"), div[role="tab"]:has-text("新招呼")'

# 搜索 iframe 内元素（Snseam/boss-zhipin-mcp 实证）
SEARCH_INPUT_SELECTOR = "input.search-input"
SEARCH_CARD_SELECTOR = "li.geek-info-card"
SEARCH_CARD_LINK_SELECTOR = "a[data-contact]"

# 聊天页 / 会话面板元素（boss-recruit-kit platform-notes.md 实证）
CHAT_LIST_CONTAINER = ".user-list, .chat-user-list"
CHAT_LIST_ITEM = ".user-list .geek-item, .chat-user-list .geek-item, .geek-item"
CHAT_NAME_SELECTOR = ".geek-name"
PANEL_NAME_SELECTOR = ".conversation-box .base-name .name-box, .conversation-box .base-name"
PANEL_BASE_INFO_SELECTOR = ".base-info-single-container"
PANEL_ACTIVE_TIME_SELECTOR = ".active-time"
PANEL_POSITION_SELECTOR = ".position-content .job-content .position-name"
PANEL_EXPECT_SELECTOR = ".position-content .position-item.expect .value"
PANEL_TIMELINE_SELECTOR = ".experience-content.time-list .time-content li"
PANEL_WORK_SELECTOR = ".experience-content.detail-list .work-content li"
MSG_FRIEND_SELECTOR = ".item-friend .text-content"
MSG_SELF_SELECTOR = ".item-myself .text-content, .item-boss .text-content, .item-me .text-content"
MSG_CARD_TITLE_SELECTOR = ".message-card-top-title"
CHAT_EDITOR_SELECTOR = ".boss-chat-editor-input"
CHAT_EDITOR_FALLBACK_SELECTOR = '[contenteditable="true"]'

# 简历弹窗与附件
RESUME_IFRAME_SELECTOR = "iframe[src*='c-resume']"
DIALOG_CLOSE_SELECTOR = "button[aria-label='关闭'], .dialog-close, .new-chat-resume-dialog-main-ui .close-btn, .close-btn"
ONLINE_RESUME_BTN = ".resume-btn-online, button:has-text('在线简历'), a:has-text('在线简历')"
ATTACHMENT_RESUME_BTN = ".resume-btn-file, .btn.resume-btn-file, button:has-text('附件简历')"
PDF_VIEWER_IFRAME_SELECTOR = 'iframe[src*="pdf-viewer"]'
ACTIVE_POPUP_SELECTOR = ".boss-popup__wrapper:not(.deactive), .new-chat-resume-dialog-main-ui"

# 只读接口（在真实浏览器页面上下文里 fetch，由浏览器自身带 Cookie/UA/环境指纹）
API_JOB_LIST = "/wapi/zpjob/job/data/list"
API_RECOMMEND_GEEKS = "/wapi/zpjob/rec/geek/list"
API_SEARCH_GEEKS = "/wapi/zpitem/web/boss/search/geeks.json"
API_NEW_GREETING_HISTORY = "/wapi/zpchat/boss/newgreeting/getHistoryList"
API_GREET_SORT_LIST = "/wapi/zprelation/friend/greetSort/getList"
API_CHAT_HISTORY = "/wapi/zpchat/boss/historyMsg"
API_CHAT_GEEK_INFO = "/wapi/zpjob/chat/geek/info"
API_VIEW_GEEK_V2 = "/wapi/zpjob/view/geek/info/v2"
API_VIEW_GEEK_LEGACY = "/wapi/zpjob/view/geek/info"

# 需要停止并交还人工/冷却的风控与限流业务码（boss-agent-cli recruiter_client.py 实证）
RISK_STOP_CODES = {9, 31, 32, 36, 37, 429}
AUTH_CODES = {401, 1001, 1002, 120001}

CITY_CODES: dict[str, str] = {
    "全国": "-2",
    "北京": "101010100",
    "上海": "101020100",
    "天津": "101030100",
    "重庆": "101040100",
    "广州": "101280100",
    "深圳": "101280600",
    "东莞": "101281600",
    "佛山": "101280800",
    "珠海": "101280700",
    "中山": "101281700",
    "杭州": "101210100",
    "宁波": "101210400",
    "南京": "101190100",
    "苏州": "101190400",
    "无锡": "101190200",
    "成都": "101270100",
    "武汉": "101200100",
    "西安": "101110100",
    "长沙": "101250100",
    "郑州": "101180100",
    "合肥": "101220100",
    "厦门": "101230200",
    "福州": "101230100",
    "济南": "101120100",
    "青岛": "101120200",
    "南宁": "101300100",
    "桂林": "101300500",
}

CITY_NAMES = {v: k for k, v in CITY_CODES.items()}


class RecruiterBaseError(Exception):
    """招聘端受控异常。"""


class LoginRequiredError(RecruiterBaseError):
    """登录态失效或当前登录的是求职者账号而非企业招聘者账号。"""


class RiskControlError(RecruiterBaseError):
    """平台风控/限流/滑块拦截：立即熔断，交人工处理。"""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


class TargetMismatchError(RecruiterBaseError):
    """当前弹窗/会话/卡片身份与目标不一致（防列表刷新错发给别人）。"""


class ActionUnknownError(RecruiterBaseError):
    """写动作已发出但未能确认生效（结果未知）：绝不自动重试。"""


# ── URL 与业务码纯函数 ────────────────────────────────────────────────────────


def is_boss_https(url: str) -> bool:
    try:
        if not url or "\\" in url or any(ord(c) < 32 for c in url):
            return False
        parsed = urlsplit(url)
        return parsed.scheme == "https" and (parsed.hostname or "").lower() in (
            "www.zhipin.com",
            "zhipin.com",
            "login.zhipin.com",
        )
    except Exception:
        return False


def unwrap_zpdata(payload: Any) -> Any:
    """兼容 zpData / data / 顶层容器：优先非空 zpData，避免空 zpData 遮蔽有效 data。"""
    if not isinstance(payload, dict):
        return payload if payload is not None else {}
    for key in ("zpData", "data"):
        val = payload.get(key)
        if isinstance(val, dict) and val:
            return val
        if isinstance(val, list) and val:
            return val
    return payload


def check_business_payload(payload: Any) -> None:
    """检查接口响应的业务 code：命中风控/限流/登录失效立即抛受控异常。"""
    if not isinstance(payload, dict):
        return
    code_raw = payload.get("code")
    try:
        code = int(code_raw) if code_raw is not None and code_raw != "" else 0
    except (TypeError, ValueError):
        code = 0
    msg = str(payload.get("message") or payload.get("msg") or "")
    if code in RISK_STOP_CODES or "环境存在异常" in msg or "操作过于频繁" in msg or "行为异常" in msg:
        raise RiskControlError(f"平台风控/限流（code={code}）：{msg or '环境存在异常或访问受限'}", code=code)
    if code in AUTH_CODES or ("登录" in msg and any(k in msg for k in ("失效", "过期", "重新登录", "请先登录"))):
        raise LoginRequiredError(f"招聘端登录态失效（code={code}）：{msg or '请重新登录企业招聘者账号'}")


def unwrap_geek_item(item: Any) -> dict:
    """展开嵌套的 geekInfo / geekCard / friendInfo，同时保留外层会话与定位字段。"""
    if not isinstance(item, dict):
        return {}
    inner = None
    for k in ("geekInfo", "geekCard", "geek", "friendInfo"):
        if isinstance(item.get(k), dict):
            inner = item[k]
            break
    if inner is None:
        return dict(item)
    merged = dict(inner)
    for k, v in item.items():
        if k not in ("geekInfo", "geekCard", "geek", "friendInfo") and v is not None:
            if k not in merged or merged[k] in (None, ""):
                merged[k] = v
    return merged


def extract_list_records(payload: Any) -> list[dict]:
    """从常见列表接口响应里提取候选人列表（兼容 zpData/data、geekList/list/items）。"""
    zp = unwrap_zpdata(payload)
    containers: list[Any] = [zp]
    if isinstance(zp, dict):
        for k in ("listResult", "geekResult", "resultList", "data", "result"):
            if isinstance(zp.get(k), (dict, list)):
                containers.append(zp[k])

    for cont in containers:
        if isinstance(cont, list) and (not cont or isinstance(cont[0], dict)):
            return [unwrap_geek_item(x) for x in cont if isinstance(x, dict)]
        if isinstance(cont, dict):
            for key in ("geekList", "geekCardList", "list", "items", "records", "friends", "rows"):
                val = cont.get(key)
                if isinstance(val, list) and (not val or isinstance(val[0], dict)):
                    return [unwrap_geek_item(x) for x in val if isinstance(x, dict)]
    return []


def _parse_message_body(msg: dict) -> tuple[str, int]:
    """从消息体提取文本与动作卡片 aid（兼容 body 为 JSON 字符串）。"""
    bodies: list[Any] = [msg.get("body"), msg.get("content"), msg.get("text")]
    texts: list[str] = []
    aids: list[int] = []
    for b in bodies:
        if isinstance(b, str) and b.strip():
            if b.lstrip().startswith("{"):
                try:
                    parsed = json.loads(b)
                    bodies.append(parsed)
                    continue
                except Exception:
                    pass
            texts.append(b)
        elif isinstance(b, dict):
            t = b.get("text") or b.get("content") or b.get("cardTitle") or b.get("title") or b.get("showText")
            if isinstance(t, str) and t.strip():
                texts.append(t.strip())
            act = b.get("action")
            aid_val = b.get("aid")
            if isinstance(act, dict) and act.get("aid") is not None:
                aid_val = act.get("aid")
            try:
                if aid_val is not None:
                    aids.append(int(aid_val))
            except (TypeError, ValueError):
                pass
    top_text = msg.get("text") or msg.get("showText") or msg.get("content")
    if isinstance(top_text, str) and top_text.strip() and not top_text.lstrip().startswith("{"):
        texts.append(top_text.strip())
    return " ".join(dict.fromkeys(texts)), (aids[0] if aids else 0)


def extract_history_messages(payload: Any) -> list[dict]:
    """提取会话历史消息列表：[{id, text, is_self, aid, raw}]。"""
    zp = unwrap_zpdata(payload)
    raw_list: list = []
    if isinstance(zp, list):
        raw_list = zp
    elif isinstance(zp, dict):
        for k in ("messages", "list", "items", "historyList", "historyMsgList"):
            if isinstance(zp.get(k), list):
                raw_list = zp[k]
                break
        if not raw_list and isinstance(zp.get("history"), dict):
            for k in ("messages", "list", "items"):
                if isinstance(zp["history"].get(k), list):
                    raw_list = zp["history"][k]
                    break
    out: list[dict] = []
    for m in raw_list:
        if not isinstance(m, dict):
            continue
        text, aid = _parse_message_body(m)
        if not text and aid:
            text = f"[卡片动作 aid={aid}]"
        mid = str(m.get("mid") or m.get("messageId") or m.get("msgId") or m.get("id") or "")
        is_self = bool(m.get("isMine") or m.get("isSelf") or m.get("self") or m.get("fromSelf"))
        frm = m.get("from")
        if isinstance(frm, dict) and (frm.get("isBoss") or frm.get("boss")):
            is_self = True
        out.append({"id": mid, "text": text, "is_self": is_self, "aid": aid, "raw": m})
    return out


def is_resume_request_evidence(messages: list[dict]) -> bool:
    """求简历生效证据（boss-agent-cli 实证）：
    - 系统卡片/文案「简历请求已发送」
    - 文案「方便发一份简历过来吗」或新版「想要一份您的附件简历」
    - 动作卡片 aid=37（求附件简历）
    """
    texts = ("简历请求已发送", "方便发一份简历过来吗", "想要一份您的附件简历")
    for m in messages:
        t = m.get("text") or ""
        if any(k in t for k in texts):
            return True
        if m.get("aid") == 37:
            return True
    return False


# ── 浏览器门禁与风控检测 ──────────────────────────────────────────────────────


async def is_recruiter_logged_in(page: Page) -> bool:
    """判断是否已登录 BOSS 企业招聘端（排除求职者 /web/geek 页面）。"""
    try:
        url = page.url or ""
        if not is_boss_https(url):
            return False
        low = url.lower()
        if "/web/user/" in low or "login" in low or "/web/geek" in low:
            return False
        if any(k in low for k in ("/web/chat", "/web/frame", "/web/boss", "/web/recommend", "/web/search")):
            return True
        # 其他 zhipin.com 页面：确认存在招聘端导航菜单
        has_menu = await page.evaluate(
            """(sel) => {
                try {
                    const el = document.querySelector(sel);
                    if (!el) return false;
                    return !!(el.offsetWidth || el.offsetHeight);
                } catch (e) { return false; }
            }""",
            SEARCH_MENU_SELECTOR,
        )
        return bool(has_menu)
    except Exception:
        return False


async def detect_page_blocker(page: Page) -> Optional[dict]:
    """检测滑块/安全验证/限流文案（只看可见元素，防隐藏验证码 DOM 误报）。"""
    try:
        url = (page.url or "").lower()
    except Exception:
        return None
    if any(tok in url for tok in ("verify-slider", "/safe/verify", "/web/user/safe", "/safe/captcha")):
        return {"kind": "captcha", "reason": "页面进入安全验证地址，请手动完成滑块/验证"}
    try:
        info = await page.evaluate(
            """() => {
                const sels = ['.verify-wrap', '.slider-verify', '#wrap-verify', '.geetest_holder', '.geetest_panel', '.captcha', '[class*="verify-slider"]'];
                for (const s of sels) {
                    const els = Array.from(document.querySelectorAll(s));
                    for (const el of els) {
                        const r = el.getBoundingClientRect();
                        if (r.width > 10 && r.height > 10) return {captcha: true, selector: s};
                    }
                }
                const t = (document.body && document.body.innerText || '').slice(0, 3000);
                const m = t.match(/安全验证|滑动验证|请完成验证|操作过于频繁|行为异常|访问异常|账号存在异常|环境存在异常/);
                return {captcha: false, textHit: m ? m[0] : ''};
            }"""
        )
        if info.get("captcha"):
            return {"kind": "captcha", "reason": "页面出现可见滑块/安全验证弹窗，请手动完成验证后点继续"}
        if info.get("textHit"):
            hit = info["textHit"]
            kind = "rate_limit" if hit in ("操作过于频繁", "访问异常") else "captcha"
            return {"kind": kind, "reason": f"页面命中风控提示「{hit}」"}
    except Exception:
        pass
    return None


async def assert_page_ok(page: Page) -> None:
    blocker = await detect_page_blocker(page)
    if blocker:
        raise RiskControlError(blocker["reason"])
    if await is_recruiter_logged_in(page):
        return
    low = (page.url or "").lower()
    if "/web/user/" in low or "login" in low:
        raise LoginRequiredError("当前招聘浏览器未登录或登录已失效，请先扫码登录 BOSS 企业招聘端")
    if "/web/geek" in low:
        raise LoginRequiredError("当前登录的是 BOSS 求职者个人账号而非企业招聘者账号，请切换为招聘者身份或重新登录企业账号")


async def _frame_alive_and_boss(frame: Optional[Frame]) -> bool:
    if frame is None:
        return False
    try:
        if frame.is_detached() or not is_boss_https(frame.url):
            return False
        await frame.evaluate("() => 1")
        return True
    except Exception:
        return False


async def find_search_frame(page: Page, keyword: str = "search", require_input: bool = False) -> Optional[Frame]:
    """定位搜索/推荐 iframe。

    参考 Snseam/boss-zhipin-mcp page.py::_find_existing_search_frame（MIT）：
    - 只接受同源且 URL 匹配的活跃 frame；
    - 同名容器可能存在多个实例（如侧边抽屉里的搜索框），逐个校验可用性；
    - 对搜索页要求输入框可见，避免误选预加载隐藏 iframe。
    """
    urls = RECOMMEND_FRAME_URL_KEYWORDS if keyword == "recommend" else SEARCH_FRAME_URL_KEYWORDS
    # 1. 优先 #searchContent iframe（排除抽屉/mini 抽屉容器）
    try:
        handles = await page.query_selector_all(f"#searchContent:not(.drawer-search #searchContent):not([class*='drawer'] #searchContent) {SEARCH_IFRAME_SELECTOR}")
    except Exception:
        handles = []
    if not handles:
        try:
            handles = await page.query_selector_all(SEARCH_IFRAME_SELECTOR)
        except Exception:
            handles = []

    for h in handles:
        try:
            f = await h.content_frame()
        except Exception:
            f = None
        if f is None or not any(k in f.url for k in urls) or not await _frame_alive_and_boss(f):
            continue
        if require_input:
            try:
                loc = f.locator(SEARCH_INPUT_SELECTOR).first
                if await loc.is_visible(timeout=600):
                    return f
            except Exception:
                continue
        else:
            return f

    # 2. 兜底：遍历 page.frames 匹配 frame URL
    for f in page.frames:
        if f == page.main_frame or not any(k in f.url for k in urls):
            continue
        if not await _frame_alive_and_boss(f):
            continue
        if require_input:
            try:
                loc = f.locator(SEARCH_INPUT_SELECTOR).first
                if await loc.is_visible(timeout=600):
                    return f
            except Exception:
                continue
        else:
            return f
    return None


async def ensure_recruiter_page_ready(page: Page, kind: str = "recommend", log= None) -> Frame:
    """确保已进入推荐牛人/搜索的 iframe 页面，未登录/风控时抛受控异常。"""
    target_url = BOSS_RECOMMEND_PAGE if kind == "recommend" else BOSS_SEARCH_PAGE
    keywords = RECOMMEND_FRAME_URL_KEYWORDS if kind == "recommend" else SEARCH_FRAME_URL_KEYWORDS

    frame = await find_search_frame(page, keyword=kind, require_input=(kind == "search"))
    if frame is not None:
        await assert_page_ok(page)
        return frame

    try:
        await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
    except Exception:
        pass
    # 有些站点布局要求先点左侧菜单才挂载 #searchContent iframe
    menu_sel = RECOMMEND_MENU_SELECTOR if kind == "recommend" else SEARCH_MENU_FALLBACK_LOCATOR
    deadline_log = None
    import asyncio
    import time

    start = time.time()
    last_click = 0.0
    while time.time() - start < 25:
        await assert_page_ok(page)
        frame = await find_search_frame(page, keyword=kind, require_input=(kind == "search"))
        if frame is not None and any(k in frame.url for k in keywords):
            return frame
        if time.time() - last_click > 6:
            last_click = time.time()
            try:
                menu = page.locator(menu_sel).first
                if await menu.count() and await menu.is_visible(timeout=400):
                    await menu.click(timeout=3000)
            except Exception:
                pass
        await asyncio.sleep(1.0)
    raise RiskControlError(f"未能加载 BOSS 招聘端 {'推荐牛人' if kind == 'recommend' else '搜索'} iframe 页面，请手动在浏览器中进入对应页面后重试")
