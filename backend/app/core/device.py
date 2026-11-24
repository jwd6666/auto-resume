"""设备指纹：供云端做单设备绑定与单会话校验。

指纹基于本机稳定信息（Windows MachineGuid / 网卡 MAC）计算，
同一台电脑重装程序、重启后保持不变；换一台电脑则不同。
"""
from __future__ import annotations

import hashlib
import platform
import uuid

_cache: dict[str, str] = {}


def _windows_machine_guid() -> str:
    try:
        import winreg  # 仅 Windows 可用

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography"
        ) as key:
            return str(winreg.QueryValueEx(key, "MachineGuid")[0])
    except Exception:  # noqa: BLE001 非 Windows / 无权限时回退
        return ""


def _raw_fingerprint() -> str:
    parts = [
        _windows_machine_guid(),
        str(uuid.getnode()),          # 网卡 MAC（多网卡时取首个）
        platform.system(),
        platform.machine(),
    ]
    return "|".join(parts)


def device_id() -> str:
    """设备指纹：sha256 前 40 位，不对外暴露本机原始信息。"""
    if "device_id" not in _cache:
        raw = _raw_fingerprint()
        _cache["device_id"] = hashlib.sha256(
            f"autoresume:{raw}".encode("utf-8")
        ).hexdigest()[:40]
    return _cache["device_id"]


def device_name() -> str:
    """人类可读的设备名（管理后台展示用）。"""
    if "device_name" not in _cache:
        try:
            node = platform.node() or "未知主机"
        except Exception:  # noqa: BLE001
            node = "未知主机"
        _cache["device_name"] = f"{node} · {platform.system()}"
    return _cache["device_name"]


def device_headers() -> dict[str, str]:
    return {"X-Device-Id": device_id(), "X-Device-Name": device_name()}
