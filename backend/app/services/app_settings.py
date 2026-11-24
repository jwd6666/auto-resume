"""应用级设置持久化：data/app_settings.json。

与 update_settings.json 一样是「用户偏好」，只是单独一份文件，避免各模块互相覆盖。
"""
from __future__ import annotations

import json
import os
from threading import Lock
from typing import Any, Dict

from ..core.config import DATA_DIR

SETTINGS_FILE = DATA_DIR / "app_settings.json"

DEFAULTS: Dict[str, Any] = {
    # Chrome 内核来源：auto（优先本机，缺失回退内置）/ system / bundled
    "browser_mode": "auto",
}

_lock = Lock()


def load() -> Dict[str, Any]:
    settings = dict(DEFAULTS)
    try:
        if SETTINGS_FILE.is_file():
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                settings.update(data)
    except (OSError, json.JSONDecodeError):
        pass
    return settings


def save(patch: Dict[str, Any]) -> Dict[str, Any]:
    """合并写入；先写临时文件再原子替换，避免半截文件。"""
    with _lock:
        settings = load()
        settings.update({k: v for k, v in patch.items() if v is not None})
        tmp = SETTINGS_FILE.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, SETTINGS_FILE)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return settings


def get(key: str, default: Any = None) -> Any:
    return load().get(key, DEFAULTS.get(key, default))
