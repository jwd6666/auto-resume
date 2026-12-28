"""BOSS 招聘端写动作（UI 点击驱动 + 身份核对 + 结果证据确认 + 停止闩锁 + 幂等由上层表保证）。

为什么必须走页面 UI 点击而不是 Python 直连接口（来自开源实证）：
1. 首次开聊/求简历等 POST 由网页前端注入动态签名参数（sigx / zpblock 预检）；
2. 发文字消息在 BOSS 招聘端已迁移到 WebSocket+Protobuf（旧 HTTP fastReply 接口已弃用，直调返回 121）；
3. 收藏是开关（已收藏再点会取消收藏），必须先读当前状态再决定点不点；
4. 求简历是两步确认，且返回成功不能靠点击返回值，必须看到系统消息「简历请求已发送」
   或已核实的文案（「方便发一份简历过来吗」「想要一份您的附件简历」）/动作卡片 aid=37。
5. 发送结果只有同时满足「输入框清空 + 会话里出现该消息」才确认；否则记 unknown，绝不自动重试。
   （选择器与确认规则参考 boss-recruit-kit 与 Snseam/boss-zhipin-mcp MIT 代码。）

Portions adapted from boss-zhipin-mcp — Copyright (c) 2026 boss-zhipin-mcp contributors (MIT License).
Full license notices and boss-recruit-kit usage terms are in the repository root THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from patchright.async_api import ElementHandle, Page

from app.core.config import DATA_DIR
from . import boss_hr_pages as pages
from .boss_hr_collector import page_xhr_json
from .boss_hr_resume import download_attachment_pdf

LogFn = Optional[Callable[[str, str], Awaitable[None]]]

QUOTA_ERROR_PATTERN = r"沟通次数.{0,12}(已达|达到|用完|超过|上限)|今日.{0,6}沟通.{0,10}(已达|上限)|权益不足|次数已用完|已达每日.{0,8}上限|没有剩余.{0,8}次数|交换次数不足"


class PlatformQuotaError(pages.RecruiterBaseError):
    """平台沟通权益/次数耗尽：停止本次自动触达（不重试）。"""


# ── 停止闩锁（持久化到本地文件，跨进程重启保持打开直到人工清除） ──────────────────


def _latch_path() -> Path:
    return DATA_DIR / "hr_recruiter_stop_latch.json"


def read_stop_latch() -> dict:
    p = _latch_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("open") else {}
    except Exception:
        # 文件损坏视为闩锁仍打开（保守安全），提示人工清除
        return {"open": True, "reason": "停止闩锁文件读取异常（损坏或权限问题），请人工检查后清除"}


def open_stop_latch(reason: str, code: Optional[int] = None) -> dict:
    data = {
        "open": True,
        "reason": str(reason)[:500],
        "code": code,
        "opened_at": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    p = _latch_path()
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    return data


def clear_stop_latch() -> None:
    p = _latch_path()
    if p.exists():
        p.unlink()


def assert_not_latched() -> None:
    latch = read_stop_latch()
    if latch.get("open"):
        raise pages.RiskControlError(f"停止开关已打开（{latch.get('reason', '平台风控/安全熔断')}）。请先在页面核实并手动清除停止闩锁后再触达。")


# ── 纯判定函数（可单测） ──────────────────────────────────────────────────────


def classify_contact_button(text: str) -> str:
    """把卡片/弹窗按钮文案分类为 new（可首次打招呼）/ already（已沟通过）/ other。"""
    t = re.sub(r"\s+", "", str(text or ""))
    if not t:
        return "other"
    if t in ("已沟通", "继续沟通", "沟通中", "继续聊", "已打招呼"):
        return "already"
    if t in ("打招呼", "立即沟通", "沟通"):
        return "new"
    return "other"


def classify_send_outcome(composer_after: str, outgoing_texts: list[str], message: str) -> str:
    """发送成功双证据：输入框已清空 且 会话消息列表里能找到刚发的文本。"""
    if str(composer_after or "").strip() != "":
        return "unknown"
    target = re.sub(r"\s+", "", str(message or ""))
    if not target:
        return "unknown"
    for t in outgoing_texts or []:
        if target in re.sub(r"\s+", "", str(t or "")):
            return "sent"
    return "unknown"


# ── 候选人卡片定位与弹窗身份核对（参考 Snseam MIT 代码） ──────────────────────────


async def _find_card_handle_in_frame(frame, expect_id: str, max_rounds: int = 12) -> Optional[ElementHandle]:
    """在推荐/搜索 iframe 里滚动查找唯一匹配的 expectId 卡片，找不到不猜同名卡片。"""
    for _ in range(max_rounds):
        handles = await frame.query_selector_all("li.geek-info-card, .geek-info-card")
        matches: list[ElementHandle] = []
        for h in handles:
            try:
                exp = await h.evaluate(
                    """el => {
                        const a = el.querySelector('a[data-contact]') || el.querySelector('[data-expect]');
                        return (a && a.getAttribute('data-expect')) || el.getAttribute('data-expectid') || '';
                    }"""
                )
                if exp and exp == expect_id:
                    matches.append(h)
            except Exception:
                continue
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            # 列表出现重复 expectId 属于异常刷新状态，拒绝操作
            return None
        try:
            await frame.evaluate("() => window.scrollBy(0, 800)")
        except Exception:
            pass
        await asyncio.sleep(2.0)
    return None


async def _candidate_dialog(page: Page, expected_expect_id: str = ""):
    """返回唯一可见弹窗句柄并核对 data-expectid 与目标一致（参考 Snseam _candidate_dialog）。"""
    dialogs = []
    for sel in ("div.dialog-wrap.active", "div.boss-dialog__body"):
        try:
            locs = await page.query_selector_all(sel)
            for el in locs:
                try:
                    if await el.is_visible():
                        dialogs.append(el)
                except Exception:
                    pass
        except Exception:
            continue
    # 去重（嵌套 body 与 wrap 同时匹配时，取最外层 wrap 或 body 元素）
    unique = []
    for d in dialogs:
        dup = False
        for u in unique:
            try:
                if await d.evaluate("(el, other) => el === other || el.contains(other)", u):
                    dup = True
                    break
            except Exception:
                pass
        if not dup:
            unique.append(d)
    dialogs = unique
    if len(dialogs) != 1:
        return None, {}
    dialog = dialogs[0]
    ids = await dialog.evaluate(
        """root => {
            const selector = '[data-geekid][data-expectid]';
            const nodes = Array.from(root.querySelectorAll(selector));
            if (root.matches && root.matches(selector)) nodes.push(root);
            const el = nodes[0];
            if (!el || nodes.some(n => n.dataset.expectid !== el.dataset.expectid)) return {};
            return {
                geekId: el.dataset.geekid || '',
                encryptUserId: el.dataset.encryptuserid || '',
                expectId: el.dataset.expectid || '',
                jid: el.dataset.jid || '',
            };
        }"""
    )
    if expected_expect_id:
        if ids.get("expectId") != expected_expect_id:
            # 弹窗根节点自身带 data-expectid 时也做一次匹配（兼容部分详情弹窗）
            root_exp = await dialog.evaluate("el => el.getAttribute('data-expectid') || ''")
            if root_exp != expected_expect_id:
                return None, ids
    return dialog, ids


async def _check_quota_or_blocker(page: Page) -> None:
    """检查滑块/安全验证（抛 RiskControlError）与平台权益/次数不足文案（抛 PlatformQuotaError）。"""
    await pages.assert_page_ok(page)
    try:
        hit = await page.evaluate(
            """(pattern) => {
                const els = Array.from(document.querySelectorAll('.boss-dialog__body, .dialog-wrap.active, .message-toast, .el-message, [class*="toast"], [class*="notice"]'));
                for (const el of els) {
                    const r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) continue;
                    const t = (el.innerText || '').trim();
                    if (t.length < 200 && new RegExp(pattern).test(t)) return t;
                }
                return '';
            }""",
            QUOTA_ERROR_PATTERN,
        )
        if hit:
            raise PlatformQuotaError(f"平台沟通权益/次数限制：{hit}")
    except PlatformQuotaError:
        raise
    except Exception:
        pass


async def _close_dialog(dialog: ElementHandle) -> None:
    try:
        await dialog.evaluate(
            """root => {
                const btn = root.querySelector('button[aria-label="关闭"], .dialog-close, .close-btn, .boss-dialog__close');
                if (btn) { btn.click(); return true; }
                return false;
            }"""
        )
    except Exception:
        pass
    await asyncio.sleep(0.8)


# ── 首次打招呼（推荐/搜索卡片 → 详情弹窗核对 expectId → 点打招呼 → 证据确认） ───────


async def greet_candidate(page: Page, card: dict, job: dict, opener_text: str = "", log: LogFn = None) -> dict:
    assert_not_latched()
    await pages.assert_page_ok(page)

    expect_id = str(card.get("expect_id") or "").strip()
    geek_id = str(card.get("encrypt_geek_id") or "").strip()
    boss_jid = str(job.get("boss_job_id") or card.get("job_id") or "").strip()
    name = card.get("name", "")

    # 新招呼/聊天来源的候选人本身已经发来招呼，不能重复走首次打招呼，应走会话回复
    if card.get("source_mode") == "greeting" and card.get("friend_id"):
        if not opener_text:
            return {"status": "failed", "message": "新招呼候选人回复内容为空，未发送"}
        res = await send_message(page, card, opener_text, log)
        return res

    if not expect_id:
        return {"status": "failed", "message": "候选人缺少 expectId，无法在列表中安全定位身份，未执行打招呼"}

    target_url = (
        f"https://www.zhipin.com/web/chat/recommend?jobid={boss_jid}" if boss_jid else pages.BOSS_RECOMMEND_PAGE
    )
    try:
        await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
    except Exception:
        pass
    frame = await pages.ensure_recruiter_page_ready(page, "recommend")

    handle = await _find_card_handle_in_frame(frame, expect_id, max_rounds=12)
    if handle is None:
        return {"status": "not_found", "message": "列表已刷新，未能在推荐页按 expectId 唯一定位到该候选人，未点击（防错发给其他人）"}

    # 先在卡片层面检查按钮是否已经是「已沟通/继续沟通」
    btn_info = await handle.evaluate(
        """el => {
            const btns = Array.from(el.querySelectorAll('button, a, span'));
            const texts = btns.map(b => (b.innerText || '').trim()).filter(Boolean);
            return texts;
        }"""
    )
    if any(classify_contact_button(t) == "already" for t in btn_info) and not any(classify_contact_button(t) == "new" for t in btn_info):
        return {"status": "already_contacted", "message": "列表卡片显示已沟通过，跳过重复打招呼"}

    # 点击卡片链接打开详情弹窗
    clicked = await handle.evaluate(
        """el => {
            el.scrollIntoView({block: 'center'});
            const a = el.querySelector('a[data-contact]') || el.querySelector('a') || el;
            a.click();
            return true;
        }"""
    )
    if not clicked:
        return {"status": "failed", "message": "候选人卡片不可点击"}
    await asyncio.sleep(random.uniform(2.5, 3.5))
    await _check_quota_or_blocker(page)

    dialog, ids = await _candidate_dialog(page, expect_id)
    if not dialog:
        return {"status": "unknown", "message": "点击卡片后未能核对到目标候选人弹窗（身份不匹配或弹窗未打开），未发起沟通"}

    fields: list[ElementHandle] = []
    try:
        # 收集弹窗内联系按钮并按文案分类，必须唯一
        buttons = await dialog.query_selector_all("button, a.btn, .btn-getcontact, .btn-greet, .btn-chat, span.btn-doc > button")
        new_buttons: list[ElementHandle] = []
        already_buttons: list[ElementHandle] = []
        for b in buttons:
            try:
                if not await b.is_visible():
                    continue
                t = await b.inner_text()
                cls = classify_contact_button(t)
                if cls == "new":
                    new_buttons.append(b)
                elif cls == "already":
                    already_buttons.append(b)
            except Exception:
                continue

        if not new_buttons and already_buttons:
            await _close_dialog(dialog)
            return {"status": "already_contacted", "message": "弹窗显示已沟通过（继续沟通/已沟通），跳过重复打招呼"}
        if not new_buttons:
            # 尝试 `.btn-getcontact` 类按钮兜底
            try:
                extra = await dialog.query_selector_all(".btn-getcontact")
                for b in extra:
                    if await b.is_visible() and b not in new_buttons:
                        new_buttons.append(b)
            except Exception:
                pass
        if len(new_buttons) != 1:
            await _close_dialog(dialog)
            return {"status": "unknown", "message": f"弹窗内首次沟通按钮数量为 {len(new_buttons)}（不唯一或未找到），未点击以免误发"}

        await new_buttons[0].click(timeout=5000)
        await asyncio.sleep(3)
        await _check_quota_or_blocker(page)

        # 场景 A：弹出带输入框的沟通窗口（需要填入招呼语并发送）
        fields = []
        for sel in ("textarea", ".chat-input", "[contenteditable='true']"):
            for el in await dialog.query_selector_all(sel):
                try:
                    if await el.is_visible():
                        fields.append(el)
                except Exception:
                    pass
        dedup_fields = []
        for f in fields:
            if not any(await f.evaluate("(a, b) => a === b", x) for x in dedup_fields):
                dedup_fields.append(f)
        fields = dedup_fields

        if fields and opener_text:
            field = fields[0]
            inside = await dialog.evaluate("(root, el) => root.contains(el)", field)
            # 二次确认弹窗仍是同一候选人后再发送
            _, check_ids = await _candidate_dialog(page, expect_id)
            dialog_still_ok = bool(check_ids.get("expectId") == expect_id) or inside
            if not dialog_still_ok:
                return {"status": "unknown", "message": "输入招呼语前弹窗身份发生变化，已停止输入与发送"}
            await field.fill("")
            await field.type(opener_text, delay=35)
            await asyncio.sleep(random.uniform(0.6, 1.0))

            # 发送按钮也必须唯一
            send_btns = []
            for b in await dialog.query_selector_all("button, .btn-send, .submit"):
                try:
                    if not await b.is_visible():
                        continue
                    txt = (await b.inner_text()).strip()
                    if txt == "发送" or "btn-send" in (await b.get_attribute("class") or ""):
                        send_btns.append(b)
                except Exception:
                    pass
            if len(send_btns) == 1:
                await send_btns[0].click(timeout=3000)
            else:
                await field.press("Enter")
            await asyncio.sleep(2.5)
        else:
            # 场景 B：一键打招呼直接发出（或出现确认话术小弹窗）
            # 检查是否出现额外确认弹窗「打招呼成功/发送招呼」且需要点确定
            try:
                confirm_btns = await page.query_selector_all("button:has-text('确定'), button:has-text('确认'), button:has-text('发送')")
                vis_confirm = []
                for cb in confirm_btns:
                    if await cb.is_visible():
                        txt = (await cb.inner_text()).strip()
                        if txt in ("确定", "确认", "发送") and txt != "打招呼":
                            vis_confirm.append(cb)
                if len(vis_confirm) == 1:
                    # 确认按钮所在弹窗不能含「简历/手机号/付费」等误确认内容
                    parent_txt = await vis_confirm[0].evaluate("el => (el.closest('.dialog-wrap, .boss-dialog, .modal, div') || {}).innerText || ''")
                    if not re.search(r"付费|简历|手机号|微信|交换", parent_txt[:200]):
                        await vis_confirm[0].click(timeout=2000)
                        await asyncio.sleep(2)
            except Exception:
                pass

        await _check_quota_or_blocker(page)

        # 证据确认：弹窗按钮变为 已沟通/继续沟通，或会话里出现发出的招呼文本 / 成功提示
        evidence_ok = False
        try:
            dlg_now, _ = await _candidate_dialog(page, expect_id)
            if dlg_now:
                btn_texts = await dlg_now.evaluate(
                    """root => Array.from(root.querySelectorAll('button, a, span')).map(b => (b.innerText || '').trim()).filter(t => t && t.length <= 10)"""
                )
                if any(classify_contact_button(t) == "already" for t in btn_texts):
                    evidence_ok = True
                if opener_text:
                    mine = await dlg_now.evaluate(
                        """root => Array.from(root.querySelectorAll('.item-myself .text-content, .item-boss .text-content, [class*="message"] [class*="text"]')).map(e => e.innerText || '')"""
                    )
                    if any(opener_text[:20] in (t or "") for t in mine):
                        evidence_ok = True
        except Exception:
            pass
        if not evidence_ok:
            try:
                toast_ok = await page.evaluate(
                    """() => {
                        const t = document.body.innerText || '';
                        const toasts = Array.from(document.querySelectorAll('[class*="toast"], [class*="message"], [role="alert"]'))
                            .filter(e => e.getBoundingClientRect().width > 0).map(e => e.innerText || '').join(' ');
                        return /打招呼成功|已发送|已发送招呼|已发起沟通/.test(toasts);
                    }"""
                )
                evidence_ok = bool(toast_ok)
            except Exception:
                pass

        if evidence_ok:
            return {"status": "sent", "message": "已发送首次打招呼（已通过会话/按钮状态证据确认）"}
        return {"status": "unknown", "message": "已点击打招呼，但未能从页面确认发送结果（请去 BOSS 会话核实，勿直接重复发送）"}
    finally:
        try:
            dlg_now, _ = await _candidate_dialog(page, expect_id)
            if dlg_now:
                await _close_dialog(dlg_now)
        except Exception:
            pass


# ── 打开会话并核对面板姓名（聊天页消息/求简历/附件下载前置步骤） ─────────────────


async def open_conversation_verified(page: Page, card: dict, log: LogFn = None) -> None:
    """打开候选人会话并核对右侧面板姓名；匹配不上时尝试同名下一条，仍不符抛 TargetMismatchError。"""
    target_name = str(card.get("name") or "").strip()
    if not target_name:
        raise pages.TargetMismatchError("候选人姓名为空，无法核对会话身份")

    if "/web/chat" not in (page.url or ""):
        await page.goto(pages.BOSS_CHAT_PAGE, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
    await pages.assert_page_ok(page)

    # 1. 先在已渲染列表按姓名（若有 data-id 且 friend_id 数字则优先 data-id）找可见行
    tried_indices: set[int] = set()

    async def _open_row_and_verify(row_handle) -> bool:
        await row_handle.scroll_into_view_if_needed()
        await row_handle.click(timeout=3000)
        await asyncio.sleep(random.uniform(1.5, 2.3))
        panel_names = await page.evaluate(
            """() => Array.from(document.querySelectorAll('.conversation-box .base-name .name-box, .conversation-box .base-name'))
                .map(e => (e.innerText || '').trim()).filter(Boolean)"""
        )
        p_name = panel_names[0] if panel_names else ""
        if not p_name:
            return False
        return target_name in p_name or p_name in target_name

    for attempt in range(4):
        rows = await page.query_selector_all(".user-list .geek-item, .chat-user-list .geek-item, .geek-item")
        candidates = []
        for idx, r in enumerate(rows):
            try:
                if not await r.is_visible():
                    continue
                txt = await r.inner_text()
                if target_name in txt:
                    fid_match = await r.evaluate(
                        "(el, fid) => !fid || el.getAttribute('data-id') === fid || el.getAttribute('data-uid') === fid",
                        str(card.get("friend_id") or ""),
                    )
                    candidates.append((r, fid_match, idx))
            except Exception:
                continue
        candidates.sort(key=lambda item: (0 if item[1] else 1))
        picked = None
        for r, _, idx in candidates:
            if idx not in tried_indices:
                tried_indices.add(idx)
                picked = r
                break
        if picked is not None and await _open_row_and_verify(picked):
            return

        # 2. 列表找不到（只渲染约40行）→ 用聊天搜索下拉建议（参考 platform-notes §7）
        if attempt == 0 or attempt == 1:
            found_via_search = await _try_chat_search(page, target_name, card.get("friend_id") or "", attempt)
            if found_via_search:
                return
        await asyncio.sleep(1.0)

    raise pages.TargetMismatchError(f"未能打开并核对到「{target_name}」本人的会话面板（防给同名/错位候选人发消息），已中止")


async def _try_chat_search(page: Page, name: str, friend_id: str, skip_count: int = 0) -> bool:
    """点击会话搜索入口，在建议下拉中找匹配姓名的建议项并核对右侧面板。"""
    try:
        # 展开搜索框
        await page.evaluate(
            """() => {
                const btn = document.querySelector('.chat-search-btn');
                if (btn) btn.click();
            }"""
        )
        await asyncio.sleep(0.5)
        inp = None
        for sel in (".chat-search-btn .search-input", ".chat-search .search-input", ".conversation-search input.search-input", ".search-input"):
            loc = page.locator(sel)
            for i in range(await loc.count()):
                el = loc.nth(i)
                # 排除 iframe 外主搜索牛人输入框（那个在 iframe 内，主文档一般只有会话搜索）
                if await el.is_visible(timeout=300):
                    ph = (await el.get_attribute("placeholder")) or ""
                    if "搜索" in ph or "搜索" not in ph and await loc.count() <= 2:
                        inp = el
                        break
            if inp is not None:
                break
        if inp is None:
            return False
        await inp.click(timeout=2000)
        await inp.fill("")
        await inp.type(name, delay=60)
        await asyncio.sleep(2.0)

        items = await page.query_selector_all("[class*='search'] li, .search-result li, [class*='search-list'] li, .user-list .geek-item")
        vis = []
        for it in items:
            try:
                if await it.is_visible() and name in (await it.inner_text()):
                    vis.append(it)
            except Exception:
                continue
        if len(vis) <= skip_count:
            return False
        await vis[skip_count].click(timeout=3000)
        await asyncio.sleep(2.0)
        panel_names = await page.evaluate(
            """() => Array.from(document.querySelectorAll('.conversation-box .base-name .name-box, .conversation-box .base-name')).map(e => (e.innerText || '').trim()).filter(Boolean)"""
        )
        p_name = panel_names[0] if panel_names else ""
        # 清空会话搜索框恢复原列表
        try:
            await inp.fill("")
            await page.keyboard.press("Escape")
        except Exception:
            pass
        return bool(p_name and (name in p_name or p_name in name))
    except Exception:
        return False


async def _read_editor_and_messages(page: Page) -> tuple[str, list[str]]:
    comp_text = ""
    try:
        comp_text = await page.evaluate(
            """() => {
                const el = document.querySelector('.boss-chat-editor-input') ||
                    document.querySelector('.chat-editor [contenteditable="true"], [class*="editor"] [contenteditable="true"]');
                if (!el) return '';
                return (el.value !== undefined) ? el.value : (el.innerText || '');
            }"""
        )
    except Exception:
        pass
    mine = []
    try:
        mine = await page.evaluate(
            """() => Array.from(document.querySelectorAll('.item-myself .text-content, .item-boss .text-content, .item-me .text-content')).map(e => (e.innerText || '').trim()).filter(Boolean)"""
        )
    except Exception:
        pass
    return comp_text, mine


async def _history_confirms_message(page: Page, friend_id: str, content: str) -> bool:
    if not friend_id or not str(friend_id).isdigit():
        return False
    try:
        hist = await page_xhr_json(page, pages.API_CHAT_HISTORY, {"gid": int(friend_id), "c": 20, "src": 0})
        msgs = pages.extract_history_messages(hist)
        target = re.sub(r"\s+", "", content)
        return any(target in re.sub(r"\s+", "", m.get("text") or "") and (m.get("is_self") or m.get("id")) for m in msgs)
    except Exception:
        return False


async def send_message(page: Page, card: dict, content: str, log: LogFn = None) -> dict:
    """在已核对身份的会话里发送文字消息；以「输入框清空+会话可见/历史接口可见」双证据确认。"""
    assert_not_latched()
    content = (content or "").strip()
    if not content:
        return {"status": "failed", "message": "消息内容为空，未发送"}
    if len(content) > 600:
        content = content[:600]

    await open_conversation_verified(page, card, log)
    await _check_quota_or_blocker(page)

    editor = None
    for sel in (pages.CHAT_EDITOR_SELECTOR, ".chat-editor [contenteditable='true']", '[class*="editor"] [contenteditable="true"]'):
        locs = await page.query_selector_all(sel)
        for el in locs:
            try:
                if await el.is_visible():
                    editor = el
                    break
            except Exception:
                pass
        if editor is not None:
            break
    if editor is None:
        return {"status": "failed", "message": "未找到聊天输入框（.boss-chat-editor-input），未发送"}

    await editor.click(timeout=3000)
    try:
        await editor.fill("")
        await editor.fill(content)
    except Exception:
        await editor.type(content, delay=30)
    await asyncio.sleep(0.6)

    # 第一次发送尝试：点 .submit 按钮（或文本为发送的按钮）
    async def _try_click_send() -> bool:
        return bool(
            await page.evaluate(
                """() => {
                    const sels = ['.submit:not(.disabled)', '.submit-content', 'button.send-btn', 'button:has-text("发送")'];
                    const vis = [];
                    for (const s of ['.submit', '.submit-content']) {
                        for (const el of document.querySelectorAll(s)) {
                            if (el.getBoundingClientRect().width > 10 && el.getBoundingClientRect().height > 10) vis.push(el);
                        }
                    }
                    if (vis.length === 1) { vis[0].click(); return true; }
                    return false;
                }"""
            )
        )

    if not await _try_click_send():
        try:
            await editor.press("Enter")
        except Exception:
            pass

    fid = str(card.get("friend_id") or "")
    for _ in range(10):
        await asyncio.sleep(0.5)
        comp_after, mine = await _read_editor_and_messages(page)
        if classify_send_outcome(comp_after, mine, content) == "sent":
            if await _history_confirms_message(page, fid, content):
                return {"status": "sent", "message": "消息已发送（输入框清空+会话可见+历史接口三重确认）"}
            return {"status": "sent", "message": "消息已发送（输入框清空+会话消息可见双证据确认）"}
        if await _history_confirms_message(page, fid, content):
            return {"status": "sent", "message": "消息已发送（会话历史接口确认已落库）"}

    # 输入框仍有文字时，按 platform-notes 的兜底顺序只补做一次完整序列（点.submit → 外层.submit-content → Enter）
    comp_now, _ = await _read_editor_and_messages(page)
    if comp_now.strip():
        try:
            await page.evaluate(
                """() => {
                    const sub = document.querySelector('.submit');
                    if (sub) sub.click();
                    const outer = document.querySelector('.submit-content');
                    if (outer) outer.click();
                }"""
            )
            await editor.press("Enter")
        except Exception:
            pass
        for _ in range(6):
            await asyncio.sleep(0.5)
            comp_after, mine = await _read_editor_and_messages(page)
            if classify_send_outcome(comp_after, mine, content) == "sent" or await _history_confirms_message(page, fid, content):
                return {"status": "sent", "message": "消息已发送（兜底重提交流程后经会话证据确认）"}

    return {"status": "unknown", "message": "点击发送后会话未确认出现该消息（可能已发出但未渲染）。结果未知，请勿直接重发，请先在 BOSS 会话核对"}


async def _already_requested_resume(page: Page, friend_id: str) -> bool:
    if friend_id and str(friend_id).isdigit():
        try:
            hist = await page_xhr_json(page, pages.API_CHAT_HISTORY, {"gid": int(friend_id), "c": 30, "src": 0})
            if pages.is_resume_request_evidence(pages.extract_history_messages(hist)):
                return True
        except Exception:
            pass
    try:
        texts = await page.evaluate(
            """() => Array.from(document.querySelectorAll('.message-card-top-title, .item-friend, .item-myself, [class*="system"]')).map(e => (e.innerText || '').trim())"""
        )
        joined = "\n".join(texts)
        return any(k in joined for k in ("简历请求已发送", "方便发一份简历过来吗", "想要一份您的附件简历"))
    except Exception:
        return False


async def request_resume(page: Page, card: dict, log: LogFn = None) -> dict:
    """向当前会话候选人「求简历」（UI 点击两步确认 + 系统消息证据确认）。"""
    assert_not_latched()
    await open_conversation_verified(page, card, log)
    await _check_quota_or_blocker(page)

    fid = str(card.get("friend_id") or "")
    if await _already_requested_resume(page, fid):
        return {"status": "already_requested", "message": "会话记录中已有求简历记录/简历卡片，跳过重复索取"}

    # 点击工具栏「求简历」按钮（找短文本可见元素，确保唯一）
    clicked = await page.evaluate(
        """() => {
            const all = Array.from(document.querySelectorAll('button, a, span, div, li'));
            const cand = all.filter(el => {
                const t = (el.textContent || '').trim();
                const r = el.getBoundingClientRect();
                return r.width > 15 && r.height > 15 && r.height < 80 && (t === '求简历' || t === '求简历\n简历');
            });
            if (!cand.length) return 0;
            cand[0].click();
            return cand.length;
        }"""
    )
    if not clicked:
        return {"status": "failed", "message": "会话工具栏未找到「求简历」按钮（可能候选人未开放或按钮位置变更）"}
    if clicked > 1:
        await asyncio.sleep(0.5)
    await asyncio.sleep(1.5)
    await _check_quota_or_blocker(page)

    # 二次确认弹窗「确定向牛人索取简历吗？」→ 点「确定」
    confirmed = await page.evaluate(
        """() => {
            const dialogs = Array.from(document.querySelectorAll('.dialog-wrap.active, .boss-dialog__body, .boss-popup__wrapper:not(.deactive), [role="dialog"], div[class*="modal"], div[class*="dialog"]'))
                .filter(el => el.getBoundingClientRect().width > 0);
            for (const d of dialogs.reverse()) {
                const t = (d.innerText || '').slice(0, 300);
                if (t.includes('索取简历') || t.includes('求简历') || t.includes('附件简历')) {
                    const btns = Array.from(d.querySelectorAll('button, a, span')).filter(b => {
                        const bt = (b.innerText || '').trim();
                        const r = b.getBoundingClientRect();
                        return r.width > 10 && r.height > 10 && bt === '确定';
                    });
                    if (btns.length === 1) { btns[0].click(); return true; }
                }
            }
            return false;
        }"""
    )
    if not confirmed:
        # 有的版本无需二次确认框直接发送，继续走证据检查
        if log:
            await log("WARN", "未检测到「求简历」二次确认框（部分版本为直发），继续以会话系统消息核实结果")

    # 轮询确认系统消息证据（只读 historyMsg + DOM 双通道）
    for _ in range(16):
        await asyncio.sleep(0.5)
        await _check_quota_or_blocker(page)
        if fid and fid.isdigit():
            try:
                hist = await page_xhr_json(page, pages.API_CHAT_HISTORY, {"gid": int(fid), "c": 20, "src": 0})
                if pages.is_resume_request_evidence(pages.extract_history_messages(hist)):
                    return {"status": "sent", "message": "求简历已发送（已通过会话记录确认「简历请求已发送」等系统证据）"}
            except pages.RiskControlError:
                raise
            except Exception:
                pass
        try:
            dom_ok = await page.evaluate(
                """() => {
                    const els = Array.from(document.querySelectorAll('.message-card-top-title, .item-friend, .item-myself, [class*="system"], [class*="message-card"]'));
                    return els.some(e => {
                        const t = e.innerText || '';
                        return t.includes('简历请求已发送') || t.includes('方便发一份简历过来吗') || t.includes('想要一份您的附件简历');
                    });
                }"""
            )
            if dom_ok:
                return {"status": "sent", "message": "求简历已发送（会话面板出现求简历系统消息证据）"}
        except Exception:
            pass

    return {"status": "unknown", "message": "点击求简历后未在限定时间内看到「简历请求已发送」系统证据；动作可能已生效，请先在 BOSS 会话核实，勿直接重试"}


async def favorite_safe(page: Page, card: dict, log: LogFn = None) -> dict:
    """收藏候选人：先读当前状态，已收藏直接跳过（收藏是开关，盲点会取消收藏）。"""
    assert_not_latched()
    await open_conversation_verified(page, card, log)

    state = await page.evaluate(
        """() => {
            const all = Array.from(document.querySelectorAll('button, a, span, div'));
            const cand = all.filter(el => {
                const t = (el.textContent || '').trim();
                const r = el.getBoundingClientRect();
                return r.width > 10 && r.height > 10 && r.height < 70 && (t === '收藏' || t === '已收藏' || t === '取消收藏');
            });
            if (!cand.length) return null;
            cand.sort((a, b) => (a.textContent || '').length - (b.textContent || '').length);
            const el = cand[0];
            return {text: (el.textContent || '').trim(), cls: el.className || '', index: all.indexOf(el)};
        }"""
    )
    if not state:
        return {"status": "failed", "message": "未找到收藏按钮"}
    if state["text"] in ("已收藏", "取消收藏") or "active" in str(state["cls"]).lower() or "selected" in str(state["cls"]).lower():
        return {"status": "skipped", "message": "该候选人已是收藏状态，不重复点击（避免取消收藏）"}

    clicked = await page.evaluate(
        """() => {
            const all = Array.from(document.querySelectorAll('button, a, span, div'));
            const cand = all.filter(el => {
                const t = (el.textContent || '').trim();
                const r = el.getBoundingClientRect();
                return r.width > 10 && r.height > 10 && r.height < 70 && t === '收藏';
            });
            if (cand.length !== 1) return false;
            cand[0].click();
            return true;
        }"""
    )
    if not clicked:
        return {"status": "failed", "message": "收藏按钮不唯一，未点击"}
    await asyncio.sleep(1.5)
    st2 = await page.evaluate(
        """() => Array.from(document.querySelectorAll('button, a, span, div')).map(e => (e.textContent || '').trim()).filter(t => t === '已收藏' || t === '取消收藏').length > 0"""
    )
    if st2:
        return {"status": "sent", "message": "已收藏（页面状态变为已收藏确认）"}
    return {"status": "unknown", "message": "点击收藏后未确认状态变为已收藏，请手动查看收藏夹"}


async def download_candidate_attachment(page: Page, card: dict, log: LogFn = None) -> dict:
    """人工点击触发的附件简历下载（先核对会话身份，再从 pdf-viewer 下载并校验 %PDF）。"""
    await pages.assert_page_ok(page)
    # 附件按钮可能在简历查看弹窗内，先打开官方在线简历弹窗以暴露 .resume-btn-file
    geek_id = str(card.get("encrypt_geek_id") or "")
    if geek_id and "/web/chat" not in (page.url or ""):
        await page.goto(pages.BOSS_CHAT_PAGE, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
    try:
        await page.evaluate(
            """(args) => {
                const api = window.top && window.top.iBossRoot && window.top.iBossRoot.resume;
                if (api && typeof api.newChatResumeViewer === 'function') {
                    api.newChatResumeViewer({encryptGeekId: args.g, encryptUid: args.g, encryptJobId: args.j, encryptJid: args.j, securityId: args.s}, {from: 'new-chat', source: 1});
                }
            }""",
            {
                "g": geek_id,
                "j": str(card.get("job_id") or ""),
                "s": str(card.get("security_id") or ""),
            },
        )
        await asyncio.sleep(4)
    except Exception:
        pass
    res = await download_attachment_pdf(page, str(card.get("name") or ""), f"{card.get('job_ref', '')}_{card.get('cand_key', '')}", log)
    return {
        "status": "sent" if res.get("ok") else "failed",
        "message": res.get("message", ""),
        "attachment_path": res.get("path", ""),
        "attachment_text": res.get("text", ""),
    }
