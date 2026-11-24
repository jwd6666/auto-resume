"""投递简历目录：自动抓取账号下的简历列表 + 缓存 + 名称匹配。

为什么单独成模块：
- 智联账号里可能有多份简历（在线简历多版本 / 附件简历 PDF），投递时
  工作流弹窗会列出这些简历让用户单选。任务里选了哪份，就应该投哪份。
- 简历列表属于账号（= 任务的浏览器 profile），不是全局配置，所以按 task_id 缓存；
  抓取时机有两个：登录完成时顺手抓一次；用户在任务编辑页点「刷新简历列表」。
- 抓取一律只读：打开简历管理页读 DOM，不点投递、不改默认简历。

匹配规则（投递时用 ``pick_index``）：
- 空目标 → None（走原有「点第一份」逻辑，兼容老任务）
- 精确匹配（忽略空白/大小写/扩展名）→ 命中即返回
- 否则双向包含匹配（配置名包含标签，或标签包含配置名）
- 都没命中 → -1，调用方必须跳过该岗位，绝不回落到默认简历
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import DATA_DIR, PROFILES_DIR
from . import app_settings
from .browser_path import resolve as resolve_chrome
from .profile_guard import prepare as prepare_profile

# 智联「我的简历」页（首页右上角「我的简历」指向这里）
ZHILIAN_RESUME_URL = "https://i.zhaopin.com/resume"

RESUME_CACHE_DIR = DATA_DIR / "resume_cache"
RESUME_CACHE_DIR.mkdir(parents=True, exist_ok=True)

# 智联简历管理页：把可能的简历卡片/文件名的候选文本都收出来，交给 Python 侧归类。
# 页面随时可能改版，所以宁多收不漏收，抓不到再由快照兜底排查。
_PARSE_JS = r"""
() => {
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const stripExt = (s) => s.replace(/\.(pdf|docx?|jpg|jpeg|png)\s*$/i, '').trim();
  const out = [];
  const seen = new Set();
  const push = (name, type) => {
    name = clean(name);
    if (!name || name.length > 80) return;
    if (/^(上传|添加|新建|创建|上传附件|新建简历|创建简历|预览|编辑|删除|设为默认)/.test(name)) return;
    const k = type + '|' + name.toLowerCase();
    if (seen.has(k)) return;
    seen.add(k);
    out.push({ name, type });
  };

  // 1) 精确结构：智联「简历管理」区块
  //    在线简历：.online-resume__name；附件简历：.parse-item__left-title-text
  for (const el of document.querySelectorAll(
    '.online-resume__name, [class*="online-resume__name"]'
  )) {
    push(clean(el.innerText || el.textContent || ''), 'online');
  }
  for (const el of document.querySelectorAll(
    '.parse-item__left-title-text, .parse-item__left-title, [class*="parse-item__left-title"]'
  )) {
    push(stripExt(clean(el.innerText || el.textContent || '')), 'file');
  }
  if (out.length) return { items: out, url: location.href, bodyPreview: clean((document.body.innerText || '').slice(0, 600)) };

  // 2) 兜底：附件文件名 = 以文档扩展名结尾的叶子文本
  const FILE_RE = /\.(pdf|docx?|jpg|jpeg|png)\s*$/i;
  for (const el of document.querySelectorAll('body *')) {
    if (el.children.length > 0) continue;
    const t = clean(el.innerText || el.textContent || '');
    if (!t || t.length > 80) continue;
    if (FILE_RE.test(t)) push(stripExt(t), 'file');
  }

  // 3) 在线简历卡片标题
  const CARD_SELS = [
    '[class*="resume-item"]', '[class*="resume-card"]',
    '[class*="resume-list"] li', '[class*="resume__item"]',
  ];
  for (const sel of CARD_SELS) {
    for (const card of document.querySelectorAll(sel)) {
      const t = clean((card.querySelector('[class*="name"], [class*="title"], h3, h4') || {}).innerText
                      || card.innerText || '');
      if (!t) continue;
      const first = t.split('\n').map(x => x.trim()).filter(Boolean)[0] || t;
      if (first.length <= 60) push(first, 'online');
    }
  }

  for (const el of document.querySelectorAll('body *')) {
    if (el.children.length > 0) continue;
    const t = clean(el.innerText || el.textContent || '');
    if (!t || t.length > 60) continue;
    if (/^在线简历$/.test(t)) push('在线简历', 'online');
  }

  const body = clean((document.body.innerText || '').slice(0, 600));
  return { items: out, url: location.href, bodyPreview: body };
}
"""


def cache_path(platform: str, task_id: str) -> Path:
    return RESUME_CACHE_DIR / f"{platform}_{task_id}.json"


def load_cache(platform: str, task_id: str) -> Dict[str, Any]:
    p = cache_path(platform, task_id)
    if not p.is_file():
        return {"items": [], "fetched_at": None, "source": None, "hint": None}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad cache")
        data.setdefault("items", [])
        return data
    except Exception:
        return {"items": [], "fetched_at": None, "source": None, "hint": None}


def save_cache(
    platform: str,
    task_id: str,
    items: List[Dict[str, Any]],
    source: str,
    hint: Optional[str] = None,
) -> Dict[str, Any]:
    data = {
        "items": items,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": source,
        "hint": hint,
    }
    try:
        cache_path(platform, task_id).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    return data


def normalize_name(name: str) -> str:
    """简历名标准化：去空白、去扩展名、统一大小写，便于跨页面匹配。"""
    s = re.sub(r"\s+", "", name or "").lower()
    s = re.sub(r"\.(pdf|docx?|jpg|jpeg|png)$", "", s)
    return s


def pick_index(labels: List[str], target: Optional[str]) -> int:
    """从投递弹窗的简历标签里选出目标简历的下标。

    返回：
      - None：未配置目标简历（调用方走原有默认逻辑）
      - >=0：命中下标
      - -1：配置了但没命中（调用方必须跳过，不能投错简历）
    """
    t = normalize_name(target or "")
    if not t:
        return None
    norm = [normalize_name(x) for x in labels]
    for i, n in enumerate(norm):
        if n == t:
            return i
    for i, n in enumerate(norm):
        if t and (t in n or n in t):
            return i
    return -1


def merge_labels(existing: List[Dict[str, Any]], labels: List[str]) -> List[Dict[str, Any]]:
    """把投递弹窗里看到的真实简历标签合并进缓存（已有类型保留，新标签按 online 记）。"""
    out = [dict(x) for x in (existing or []) if (x.get("name") or "").strip()]
    known = {normalize_name(x["name"]) for x in out}
    changed = False
    for lb in labels:
        name = (lb or "").strip()
        if not name:
            continue
        n = normalize_name(name)
        if not n:
            continue
        # 名字互相包含就认为是同一份简历（"在线简历" vs "我的在线简历"、"xxx" vs "xxx.pdf"）
        if any(k and (n in k or k in n) for k in known):
            continue
        out.append({"name": name, "type": "online"})
        known.add(n)
        changed = True
    return out if changed else list(existing or [])


def _classify(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把页面候选文本归成 {name, type} 列表：先附件、再在线，去重保序。"""
    items: List[Dict[str, Any]] = []
    seen = set()
    for it in raw.get("items") or []:
        name = (it.get("name") or "").strip()
        if not name:
            continue
        typ = it.get("type") or "unknown"
        key = (typ, normalize_name(name))
        if key in seen:
            continue
        seen.add(key)
        items.append({"name": name, "type": typ})
    # 附件简历排前面（多数用户投的是附件版）
    items.sort(key=lambda x: 0 if x.get("type") == "file" else 1)
    return items


async def parse_resumes_from_page(page) -> Dict[str, Any]:
    """在当前页面解析简历列表；返回 {items, url, bodyPreview}。"""
    try:
        raw = await page.evaluate(_PARSE_JS)
    except Exception as e:  # pragma: no cover - 页面异常时由调用方兜底
        return {"items": [], "url": getattr(page, "url", ""), "error": str(e)}
    raw = raw or {}
    return {
        "items": _classify(raw),
        "url": raw.get("url") or getattr(page, "url", ""),
        "bodyPreview": raw.get("bodyPreview") or "",
    }


# ---------------- 独立抓取（任务浏览器未打开时） ----------------
class ProfileBusy(RuntimeError):
    """任务的浏览器 profile 正被运行中的任务占用。"""


async def _fetch_with_profile(task_id: str) -> Dict[str, Any]:
    """用任务的 profile 起一个无头浏览器读简历页（只读，不投递）。"""
    from patchright.async_api import async_playwright

    profile_dir = PROFILES_DIR / task_id
    if not profile_dir.exists():
        raise ProfileBusy("该任务还没登录过，请先在任务里点「登录账号」")

    candidate = resolve_chrome(app_settings.get("browser_mode", "auto"))
    if not candidate:
        raise RuntimeError("未找到可用的 Chrome 内核，无法抓取简历列表")

    prepare_profile(profile_dir, candidate)

    pw = await async_playwright().start()
    ctx = None
    try:
        ctx = await pw.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            executable_path=candidate.path,
            headless=True,
            no_viewport=True,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
    except Exception as e:
        try:
            await pw.stop()
        except Exception:
            pass
        msg = str(e)
        if "ProcessSingleton" in msg or "already in use" in msg.lower() or "user data directory" in msg.lower():
            raise ProfileBusy("浏览器正在被任务占用，请先停止任务后再刷新简历列表")
        raise

    try:
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(ZHILIAN_RESUME_URL, wait_until="domcontentloaded", timeout=30_000)
        await page.wait_for_timeout(2500)
        for _ in range(2):
            if "/resume" in (page.url or ""):
                break
            await page.goto(ZHILIAN_RESUME_URL, wait_until="domcontentloaded", timeout=30_000)
            await page.wait_for_timeout(2500)
        if "passport.zhaopin.com" in (page.url or "") or "login" in (page.url or ""):
            return {"items": [], "url": page.url, "needLogin": True}
        if "/resume" not in (page.url or ""):
            return {"items": [], "url": page.url, "wrongPage": True}
        return await parse_resumes_from_page(page)
    finally:
        try:
            await ctx.close()
        except Exception:
            pass
        try:
            await pw.stop()
        except Exception:
            pass


def fetch_via_profile_sync(task_id: str) -> Dict[str, Any]:
    """在独立线程 + Proactor loop 里跑无头抓取（Windows 上 Playwright 需要 Proactor）。"""
    result: Dict[str, Any] = {}

    def _runner() -> None:
        import asyncio
        import sys

        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            result.update(loop.run_until_complete(_fetch_with_profile(task_id)))
        except Exception as e:  # noqa: BLE001 - 统一交给上层映射
            result["error"] = e
        finally:
            try:
                loop.close()
            except Exception:
                pass

    th = threading.Thread(target=_runner, name=f"resume-fetch-{task_id}", daemon=True)
    th.start()
    th.join(120)

    err = result.get("error")
    if isinstance(err, ProfileBusy):
        raise err
    if isinstance(err, Exception):
        raise err
    return result
