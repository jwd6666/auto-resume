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
    """人类可读的设备名（管理后台展示用）。

    必须是纯 ASCII：HTTP 头只允许 ASCII，原来的 "主机名 · Windows" 用的是 U+00B7，
    httpx 在组装请求头时直接抛 UnicodeEncodeError，登录/心跳全部发不出去。
    中文主机名（如“张三的电脑”）同理，一律回退成 PC-<指纹前 6 位>。
    """
    if "device_name" not in _cache:
        try:
            node = platform.node() or ""
        except Exception:  # noqa: BLE001
            node = ""
        node_ascii = node.encode("ascii", "ignore").decode("ascii").strip()
        if node and not node_ascii:
            node_ascii = f"PC-{device_id()[:6]}"
        label = node_ascii or f"PC-{device_id()[:6]}"
        _cache["device_name"] = f"{label} - {platform.system()}"[:120]
    return _cache["device_name"]


def device_headers() -> dict[str, str]:
    return {"X-Device-Id": device_id(), "X-Device-Name": device_name()}
