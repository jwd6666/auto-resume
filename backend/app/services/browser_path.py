"""Chrome 内核解析：优先复用本机已安装的 Google Chrome，兜底用随包内置的 Chrome for Testing。

背景（为什么不用 patchright 自带的 chromium / channel="chrome"）：
- `channel="chrome"` 只会去注册表找「用户已安装的 Chrome」，用户没装就直接抛错；
- 而随包内置的 patchright chromium 在 2025 年后实际就是 Chrome for Testing（真实 Chrome
  二进制，ProductName 为 "Google Chrome for Testing"，UA / Sec-CH-UA 品牌串、专有编解码、
  CDM 与正式版一致），完全可以当兜底内核用。
- 所以正确做法是 `launch_persistent_context(executable_path=...)`：两条来源统一成一条
  显式路径，既能零安装，又不会像纯 Chromium / Electron 那样在 `Sec-CH-UA` 上露馅。

本模块只负责「找内核 + 读版本 + 给出选择策略」，不负责启动浏览器。
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Literal, Optional

# 用户可选的内核来源策略
BrowserMode = Literal["auto", "system", "bundled"]
BrowserSource = Literal["system", "bundled"]

MODE_LABELS: Dict[str, str] = {
    "auto": "自动（优先本机 Chrome）",
    "system": "仅用本机 Chrome",
    "bundled": "仅用内置 Chrome",
}

# 内置内核落后本机正式版超过该数量（大版本）时给出告警。
# Chrome 默认自动更新，正常用户极少落后 3 个大版本以上，落后太多本身是个弱异常信号。
VERSION_LAG_WARN_MAJOR = 3


@dataclass(frozen=True)
class ChromeCandidate:
    """一个可用的 Chrome 内核。"""

    path: str
    source: BrowserSource
    version: str = ""
    product: str = ""
    exists: bool = True

    @property
    def major(self) -> int:
        """大版本号；读不到版本时返回 0。"""
        try:
            return int(self.version.split(".")[0])
        except (ValueError, IndexError):
            return 0

    @property
    def source_label(self) -> str:
        return "本机安装" if self.source == "system" else "软件内置"

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "source": self.source,
            "source_label": self.source_label,
            "version": self.version,
            "product": self.product,
            "exists": self.exists,
            "major": self.major,
        }


# ---------------------------------------------------------------- 路径定位

def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundled_root() -> Path:
    """内置浏览器目录。

    查找顺序：
    1. 环境变量 AUTORESUME_BUNDLED_CHROME_DIR（Electron 主进程注入：轻量包会指向用户数据目录）
    2. 打包后 exe 同级的 resources/backend/browsers（内置完整包）
    3. 开发期 backend/browsers
    """
    env = os.environ.get("AUTORESUME_BUNDLED_CHROME_DIR")
    if env:
        return Path(env)
    if _is_frozen():
        return Path(sys.executable).resolve().parent / "browsers"
    return Path(__file__).resolve().parents[2] / "browsers"


def _win_registry_paths() -> List[str]:
    """Windows 注册表 App Paths 中的 Chrome 路径（64/32 位 + 当前用户）。"""
    out: List[str] = []
    try:
        import winreg  # noqa: WPS433 — 仅 Windows 可用
    except ImportError:
        return out

    subkeys = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
    ]
    for hive, sub in subkeys:
        try:
            with winreg.OpenKey(hive, sub) as key:
                value, _ = winreg.QueryValueEx(key, None)
                if value:
                    out.append(str(value))
        except OSError:
            continue
    return out


def _win_wellknown_paths() -> List[str]:
    """注册表没写的常见安装位置（含 per-user 安装）。"""
    cands: List[str] = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if base:
            cands.append(str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"))
    return cands


def _mac_paths() -> List[str]:
    home = Path.home()
    return [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        str(home / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ]


def _linux_names() -> List[str]:
    return ["google-chrome", "google-chrome-stable"]


def _first_existing(paths: List[str]) -> Optional[str]:
    for p in paths:
        try:
            if p and Path(p).is_file():
                return p
        except OSError:
            continue
    return None


def installed_chrome_path() -> Optional[str]:
    """本机已安装的 Google Chrome 可执行文件路径；没有返回 None。"""
    env = os.environ.get("AUTORESUME_CHROME_PATH")
    if env and Path(env).is_file():
        return env

    if sys.platform == "win32":
        return _first_existing(_win_registry_paths() + _win_wellknown_paths())
    if sys.platform == "darwin":
        return _first_existing(_mac_paths())

    # Linux：按 PATH 里的命令名找
    for name in _linux_names():
        resolved = _which(name)
        if resolved:
            return resolved
    return None


def _which(name: str) -> Optional[str]:
    import shutil

    return shutil.which(name)


def _bundled_exe_names() -> List[Path]:
    """内置 Chrome 可能的可执行文件相对路径（含旧的 ms-playwright 布局兜底）。"""
    root = bundled_root()
    names: List[Path] = [
        root / "chrome-win64" / "chrome.exe",
        root / "chrome-mac-arm64" / "Google Chrome for Testing.app" / "Contents" / "MacOS" / "Google Chrome for Testing",
        root / "chrome-mac-x64" / "Google Chrome for Testing.app" / "Contents" / "MacOS" / "Google Chrome for Testing",
        root / "chrome-linux64" / "chrome",
    ]
    # 旧版本安装：浏览器被放在 ms-playwright/chromium-*/chrome-win64 下
    legacy_root = (Path(sys.executable).resolve().parent if _is_frozen() else bundled_root()) / "ms-playwright"
    try:
        for d in sorted(legacy_root.glob("chromium-*")):
            names.append(d / "chrome-win64" / "chrome.exe")
            names.append(d / "chrome-linux64" / "chrome")
    except OSError:
        pass
    return names


def bundled_chrome_path() -> Optional[str]:
    env = os.environ.get("AUTORESUME_BUNDLED_CHROME")
    if env and Path(env).is_file():
        return env
    for p in _bundled_exe_names():
        try:
            if p.is_file():
                return str(p)
        except OSError:
            continue
    return None


# ---------------------------------------------------------------- 版本读取

_version_cache: Dict[str, str] = {}


def _file_version_win(path: str) -> str:
    """读 Windows PE 的 VS_FIXEDFILEINFO（不依赖 pywin32）。"""
    try:
        import ctypes
        from ctypes import wintypes

        ver = ctypes.WinDLL("version")
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        ]
        ver.GetFileVersionInfoW.restype = wintypes.BOOL
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.DWORD),
        ]
        ver.VerQueryValueW.restype = wintypes.BOOL

        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        length = wintypes.DWORD()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        if not ptr.value:
            return ""
        # VS_FIXEDFILEINFO 前 4 个 DWORD：signature, strucVersion, dwFileVersionMS, dwFileVersionLS
        fixed = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32 * 13)).contents
        ms, ls = fixed[2], fixed[3]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return ""


def _version_from_manifest(exe_path: str) -> str:
    """Chrome for Testing 目录里有 `<version>.manifest`，版本号即文件名主干。"""
    try:
        folder = Path(exe_path).parent
        for m in folder.glob("*.manifest"):
            stem = m.stem
            if stem and stem[0].isdigit():
                return stem
    except OSError:
        pass
    return ""


def _version_from_info_file(exe_path: str) -> str:
    """打包脚本会在 browsers/VERSION 写一行版本号。"""
    try:
        ver_file = Path(exe_path).parent.parent / "VERSION"
        if ver_file.is_file():
            return ver_file.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    except (OSError, IndexError):
        pass
    return ""


def _version_mac(exe_path: str) -> str:
    try:
        p = Path(exe_path).resolve()
        # 从 Contents/MacOS/xxx 往上找到 Contents
        contents = p.parent.parent
        plist = contents / "Info.plist"
        if plist.is_file():
            with plist.open("rb") as fh:
                data = plistlib.load(fh)
            return str(data.get("CFBundleShortVersionString") or data.get("CFBundleVersion") or "")
    except Exception:
        return ""
    return ""


def _version_linux(exe_path: str) -> str:
    try:
        out = subprocess.run(
            [exe_path, "--version"], capture_output=True, text=True, timeout=5, check=False
        ).stdout
        for token in out.replace("\n", " ").split():
            if token[:1].isdigit() and token.count(".") >= 2:
                return token
    except Exception:
        return ""
    return ""


def read_version(exe_path: str) -> str:
    """读 Chrome 可执行文件版本号；读不到返回空串（不抛异常）。"""
    if not exe_path:
        return ""
    cached = _version_cache.get(exe_path)
    if cached is not None:
        return cached

    version = ""
    if sys.platform == "win32":
        version = _file_version_win(exe_path) or _version_from_info_file(exe_path) or _version_from_manifest(exe_path)
    elif sys.platform == "darwin":
        version = _version_mac(exe_path)
    else:
        version = _version_linux(exe_path)

    _version_cache[exe_path] = version
    return version


def read_product_name(exe_path: str) -> str:
    """读 PE 的 ProductName（Windows 才可靠）；其他平台按来源给个默认名。"""
    if sys.platform != "win32":
        return Path(exe_path).stem
    try:
        import ctypes
        from ctypes import wintypes

        ver = ctypes.WinDLL("version")
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        ]
        ver.GetFileVersionInfoW.restype = wintypes.BOOL
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.DWORD),
        ]
        ver.VerQueryValueW.restype = wintypes.BOOL

        size = ver.GetFileVersionInfoSizeW(exe_path, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(exe_path, 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        length = wintypes.DWORD()
        # 语言代码块：040904B0 是英文（美国）Unicode
        for block in ("040904B0", "080404B0"):
            if ver.VerQueryValueW(buf, f"\\StringFileInfo\\{block}\\ProductName", ctypes.byref(ptr), ctypes.byref(length)):
                if ptr.value and length.value:
                    return ctypes.wstring_at(ptr.value, length.value).rstrip("\x00")
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------- 对外接口

def system_candidate() -> Optional[ChromeCandidate]:
    path = installed_chrome_path()
    if not path:
        return None
    return ChromeCandidate(
        path=path,
        source="system",
        version=read_version(path),
        product=read_product_name(path) or "Google Chrome",
        exists=True,
    )


def bundled_candidate() -> Optional[ChromeCandidate]:
    path = bundled_chrome_path()
    if not path:
        return None
    return ChromeCandidate(
        path=path,
        source="bundled",
        version=read_version(path),
        product=read_product_name(path) or "Chrome for Testing",
        exists=True,
    )


def resolve(mode: BrowserMode = "auto") -> Optional[ChromeCandidate]:
    """按策略返回实际要用的内核；找不到返回 None。"""
    if mode == "system":
        return system_candidate() or bundled_candidate()  # 本机缺失时自动兜底，调用方负责记日志
    if mode == "bundled":
        return bundled_candidate() or system_candidate()
    return system_candidate() or bundled_candidate()


def describe(mode: BrowserMode = "auto") -> dict:
    """给设置页/日志用的完整快照。"""
    sys_c = system_candidate()
    bnd_c = bundled_candidate()
    chosen = resolve(mode)

    lag = 0
    if sys_c and bnd_c and sys_c.major and bnd_c.major:
        lag = sys_c.major - bnd_c.major

    warning: Optional[str] = None
    if not chosen:
        warning = "未找到可用的 Chrome 内核：本机未安装 Chrome，且内置内核缺失，请重新安装软件。"
    elif mode == "system" and not sys_c:
        warning = "本机未检测到 Google Chrome，已自动回退到内置 Chrome。"
    elif mode == "bundled" and not bnd_c:
        warning = "内置 Chrome 缺失，已自动回退到本机 Chrome。"
    elif chosen.source == "bundled" and lag >= VERSION_LAG_WARN_MAJOR:
        warning = (
            f"内置 Chrome（{bnd_c.version if bnd_c else '?'}）比本机 Chrome"
            f"（{sys_c.version if sys_c else '?'}）落后 {lag} 个大版本，"
            "建议使用本机 Chrome，或更新软件到带新内核的版本。"
        )

    return {
        "mode": mode,
        "mode_label": MODE_LABELS.get(mode, mode),
        "resolved": chosen.to_dict() if chosen else None,
        "system": sys_c.to_dict() if sys_c else None,
        "bundled": bnd_c.to_dict() if bnd_c else None,
        "lag_major": lag,
        "lag_warn_major": VERSION_LAG_WARN_MAJOR,
        "warning": warning,
    }
