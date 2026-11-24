"""把 Chrome for Testing 的 UA-CH 品牌校正成正式版 Google Chrome。

为什么需要这一步：
  Chrome for Testing 是 Chromium 的 `is_chrome_branded = false` 构建，`navigator.userAgentData.brands`
  只报 "Chromium" / "Not.A/Brand"；而正式版 Chrome 报 "Google Chrome" / "Chromium" / "Not-A.Brand"。
  但两者的 UA 字符串又都是 `Chrome/158.0.0.0` —— 前端一眼就能看出矛盾，这是反爬最容易抓的点。

做法：
  用 CDP `Emulation.setUserAgentOverride` 把 brands / fullVersionList / fullVersion 换成正式版形态
  （DevTools 的「设备模拟」用的就是这套指令，页面侧无法与真实 Chrome 区分），
  其余元信息（platform / platformVersion / architecture / bitness / webgl 等）全部沿用浏览器自报真值，
  只改「品牌」，不改「环境」。

两个必须知道的点：
  1. **Emulation 覆盖随 CDP 会话存活**：`detach()` 之后会立刻还原。所以这里必须长期持有 session。
  2. **新标签页不继承覆盖**：popup / `new_page()` 都是全新 target，首个导航请求可能已经带着
     Chromium 品牌发出去了（实测无法靠 page 事件抢在首个请求之前）。因此这里对每个新页面立即补发
     覆盖、并登记 close 事件释放 session，但首个请求的竞态无法完全消除 —— 只要不新开标签页就没有问题。
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

# 正式版 Chrome 的 GREASE 品牌形态（Chrome 150+ 实测：Not-A.Brand / 99）
_GREASE = {"brand": "Not-A.Brand", "version": "99"}
_GREASE_FULL = {"brand": "Not-A.Brand", "version": "99.0.0.0"}

_CAPTURE_JS = """async () => {
  const d = navigator.userAgentData;
  let h = {};
  if (d) {
    try {
      h = await d.getHighEntropyValues([
        'platform', 'platformVersion', 'architecture', 'bitness', 'model', 'wow64'
      ]);
    } catch (e) { h = {}; }
  }
  return {
    ua: navigator.userAgent,
    lang: navigator.language,
    navPlatform: navigator.platform,
    mobile: d ? !!d.mobile : false,
    platform: h.platform || '',
    platformVersion: h.platformVersion || '',
    architecture: h.architecture || '',
    bitness: h.bitness || '',
    model: h.model || '',
    wow64: !!h.wow64,
  };
}"""


def _platform_defaults() -> Dict[str, Any]:
    """拿不到高熵值时的兜底：只补「架构/平台」这类跨会话稳定的值，不编造版本号。"""
    import sys

    if sys.platform == "win32":
        return {"platform": "Windows", "navPlatform": "Win32", "architecture": "x86",
                "bitness": "64", "model": "", "mobile": False, "wow64": False}
    if sys.platform == "darwin":
        try:
            import platform as _pf
            arch = "arm" if _pf.machine() == "arm64" else "x86"
        except Exception:
            arch = "x86"
        return {"platform": "macOS", "navPlatform": "MacIntel", "architecture": arch,
                "bitness": "64", "model": "", "mobile": False, "wow64": False}
    return {"platform": "Linux", "navPlatform": "Linux x86_64", "architecture": "x86",
            "bitness": "64", "model": "", "mobile": False, "wow64": False}


def _fallback_ua(major: str) -> str:
    """极端情况下 navigation.userAgent 取不到时的兜底 UA（CDP 该参数不能为空）。"""
    import sys

    if sys.platform == "darwin":
        platform = "Macintosh; Intel Mac OS X 10_15_7"
    elif sys.platform == "win32":
        platform = "Windows NT 10.0; Win64; x64"
    else:
        platform = "X11; Linux x86_64"
    return (
        f"Mozilla/5.0 ({platform}) AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{major or '0'}.0.0.0 Safari/537.36"
    )


def _brand_list(major: str) -> list:
    return [
        dict(_GREASE),
        {"brand": "Google Chrome", "version": major},
        {"brand": "Chromium", "version": major},
    ]


def _full_version_list(full: str) -> list:
    return [
        dict(_GREASE_FULL),
        {"brand": "Google Chrome", "version": full},
        {"brand": "Chromium", "version": full},
    ]


async def capture(page) -> Optional[Dict[str, Any]]:
    """读当前页真实的 UA 与 UA-CH 高熵值；非安全上下文可能拿不到完整值。"""
    try:
        data = await page.evaluate(_CAPTURE_JS)
        return data or None
    except Exception:
        return None


class BrandAligner:
    """为内置内核的每个页面维持一个 CDP 会话，把 UA-CH 品牌校正为 Google Chrome。

    只在 bundled 内核下启用；用本机正式版 Chrome 时本身就是对的，不能重复改。
    """

    def __init__(self, full_version: str, cached_meta: Optional[Dict[str, Any]] = None) -> None:
        self.full_version = (full_version or "").strip()
        self._sessions: Dict[int, Any] = {}
        # cached_meta：上次启动抓到的真实环境值（platformVersion 等）。
        # 有了它，首个导航请求就能带上完整的 UA-CH，而不是等页面加载完再补。
        self._meta: Optional[Dict[str, Any]] = dict(cached_meta) if cached_meta else None
        self._ctx: Any = None

    @property
    def current_meta(self) -> Optional[Dict[str, Any]]:
        """最近一次抓到的真实环境值（可回写设置，供下次启动预热）。"""
        return self._meta

    # ---------------- 对外 ----------------
    async def attach(self, context) -> None:
        """接管一个 context：立即覆盖已存在的页面，并给后续新页面挂钩子。"""
        self._ctx = context
        for page in list(context.pages):
            await self.apply(page)
        try:
            context.on("page", self._on_page)
        except Exception:
            pass

    async def apply(self, page, meta: Optional[Dict[str, Any]] = None) -> bool:
        """给单个页面下发品牌覆盖；session 会被持有，直到页面关闭。"""
        if not self.full_version:
            return False
        try:
            if meta is None:
                meta = self._meta
            if meta is None or not meta.get("platformVersion"):
                fresh = await capture(page)
                if fresh and fresh.get("platformVersion"):
                    self._meta = fresh
                    meta = fresh
                elif meta is None:
                    meta = fresh or {}

            major = self.full_version.split(".")[0]
            d = _platform_defaults()
            m = meta or {}
            payload: Dict[str, Any] = {
                "userAgent": m.get("ua") or _fallback_ua(major),
                "acceptLanguage": m.get("lang") or "zh-CN",
                "platform": m.get("navPlatform") or d["navPlatform"],
                "userAgentMetadata": {
                    "brands": _brand_list(major),
                    "fullVersionList": _full_version_list(self.full_version),
                    "fullVersion": self.full_version,
                    # 环境信息沿用浏览器真值，不编造（拿不到才用同平台的兜底）
                    "platform": m.get("platform") or d["platform"],
                    "platformVersion": m.get("platformVersion") or "",
                    "architecture": m.get("architecture") or d["architecture"],
                    "model": m.get("model") or "",
                    "mobile": bool(m.get("mobile", d["mobile"])),
                    "bitness": m.get("bitness") or d["bitness"],
                    "wow64": bool(m.get("wow64", d["wow64"])),
                },
            }
            # 同一个页面复用已有 session（重复下发会叠加上一层覆盖）
            cdp = self._sessions.get(id(page))
            if cdp is None:
                cdp = await page.context.new_cdp_session(page)
                self._sessions[id(page)] = cdp
                try:
                    page.on("close", lambda _p=page: self._drop(_p))
                except Exception:
                    pass
            await cdp.send("Emulation.setUserAgentOverride", payload)
            return True
        except Exception:
            return False

    async def close(self) -> None:
        for cdp in list(self._sessions.values()):
            try:
                await cdp.detach()
            except Exception:
                pass
        self._sessions.clear()

    # ---------------- 内部 ----------------
    def _drop(self, page) -> None:
        self._sessions.pop(id(page), None)

    def _on_page(self, page) -> None:
        """新页面（popup / 继续沟通新标签）创建时的钩子。

        Playwright 的 page 事件是同步回调，这里用 create_task 尽快下发覆盖；
        页面的首个导航请求可能在覆盖生效前发出（见模块头部说明第 2 点）。
        """
        try:
            asyncio.create_task(self.apply(page))
        except RuntimeError:
            pass
