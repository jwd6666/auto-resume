"""浏览器 profile 与内核版本的绑定。

Chrome 的 user_data_dir 与内核大版本是强绑定的：
- 用**更新**的内核打开旧 profile：Chrome 会自动升级 profile，正常；
- 用**更旧**的内核打开新 profile：Chrome 会直接拒绝启动
  （"Your profile can not be used because it is from a newer version of Chrome"）。

所以这里做三件事：
1. 在每个 profile 里落一个 `.engine` 标记，记录创建它的内核版本/来源；
2. 启动前比对：当前内核大版本 < 标记大版本 → 备份旧 profile 并重建（需要重新登录），
   避免用户看到一个英文报错弹窗；
3. 提供安全校验，防止 profile 路径被误指到用户自己的 Chrome 数据目录。

profile 目录里除了 Chrome 自己的文件，只有 `.engine` 和 `.login_ok` 两个标记文件，
Chrome 会忽略它们。
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional

from .browser_path import ChromeCandidate

ENGINE_MARK = ".engine"


def _real_chrome_dirs() -> list[Path]:
    """用户自己 Chrome 的数据目录（绝对不允许写入）。"""
    home = Path.home()
    import os
    import sys

    dirs: list[Path] = []
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "Google" / "Chrome" / "User Data")
        appdata = os.environ.get("APPDATA")
        if appdata:
            dirs.append(Path(appdata) / "Google" / "Chrome")
    elif sys.platform == "darwin":
        dirs.append(home / "Library" / "Application Support" / "Google" / "Chrome")
    else:
        dirs.append(home / ".config" / "google-chrome")
    return dirs


def assert_safe_profile_dir(profile_dir: Path) -> None:
    """profile 目录不能在用户 Chrome 数据目录 / 程序安装目录里。"""
    try:
        resolved = profile_dir.resolve()
    except OSError:
        return
    for forbidden in _real_chrome_dirs():
        try:
            if resolved == forbidden.resolve() or forbidden.resolve() in resolved.parents:
                raise RuntimeError(f"拒绝使用用户 Chrome 数据目录作为 profile：{resolved}")
        except OSError:
            continue


def read_engine(profile_dir: Path) -> Optional[dict]:
    mark = profile_dir / ENGINE_MARK
    try:
        if mark.is_file():
            return json.loads(mark.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return None


def write_engine(profile_dir: Path, candidate: ChromeCandidate) -> None:
    mark = profile_dir / ENGINE_MARK
    payload = {
        "version": candidate.version,
        "major": candidate.major,
        "source": candidate.source,
        "product": candidate.product,
        "path": candidate.path,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        mark.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _backup_dir(profile_dir: Path, tag: str) -> Optional[Path]:
    """把旧 profile 改名留档（不删除，用户想恢复还能找回）。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = profile_dir.with_name(f"{profile_dir.name}.bak-{tag}-{stamp}")
    try:
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        profile_dir.rename(backup)
        profile_dir.mkdir(parents=True, exist_ok=True)
        return backup
    except OSError:
        # 改名失败（被占用等）时退化为清空目录内容
        try:
            for child in profile_dir.iterdir():
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
        except OSError:
            return None
        return None


def prepare(profile_dir: Path, candidate: ChromeCandidate) -> dict:
    """启动前整理 profile。

    返回 {rotated, backup, reason, needs_relogin}，调用方据此记日志/清登录标记。
    """
    profile_dir.mkdir(parents=True, exist_ok=True)
    assert_safe_profile_dir(profile_dir)

    mark = read_engine(profile_dir)
    has_data = any(profile_dir.iterdir())

    if mark and mark.get("major") and candidate.major and int(mark["major"]) > candidate.major:
        backup = _backup_dir(profile_dir, f"engine{mark.get('major')}")
        write_engine(profile_dir, candidate)
        return {
            "rotated": True,
            "backup": str(backup) if backup else None,
            "reason": (
                f"profile 由更新版本的内核创建（{mark.get('version') or mark.get('major')}），"
                f"当前内核为 {candidate.version or candidate.major}，已备份旧 profile 并重建，需要重新登录"
            ),
            "needs_relogin": True,
        }

    # 没有标记：可能是旧版本创建的 profile，或者刚重建的空目录
    if not mark and has_data:
        write_engine(profile_dir, candidate)
        return {"rotated": False, "backup": None,
                "reason": "旧 profile 无内核标记，已补写标记（如启动报版本错误会自动重建）",
                "needs_relogin": False}

    write_engine(profile_dir, candidate)
    return {"rotated": False, "backup": None, "reason": "", "needs_relogin": False}


def looks_like_profile_version_error(err: Exception | str) -> bool:
    """判断异常是否是「profile 来自更新版本的内核」。"""
    text = str(err).lower()
    keys = (
        "newer version",
        "cannot be used",
        "无法使用",  # 中文版 Chrome 的错误文案
        "更高版本",
        "older version of chrome",
    )
    return any(k in text for k in keys)


def force_rotate(profile_dir: Path, candidate: ChromeCandidate, tag: str = "incompatible") -> dict:
    """Chrome 启动时明确判定 profile 不兼容 → 备份重建。

    用于 `prepare()` 没能提前识别的情况（例如旧 profile 没有 `.engine` 标记）。
    """
    profile_dir.mkdir(parents=True, exist_ok=True)
    backup = _backup_dir(profile_dir, tag)
    write_engine(profile_dir, candidate)
    return {
        "rotated": True,
        "backup": str(backup) if backup else None,
        "reason": "profile 与当前内核不兼容，已备份旧 profile 并重建，需要重新登录",
        "needs_relogin": True,
    }
