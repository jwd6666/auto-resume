"""平台注册表：platform key → 自动化器类 + 元数据。

TaskManager 按 task.platform 从这里解析自动化器类；
未知 platform（老数据/拼写错误）一律回退 BOSS，保证老任务不坏。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Type

from .base import BasePlatformAutomator

# 平台元数据（前端展示/表单裁剪参考；前端各自维护自己的选项集）
PLATFORM_META: Dict[str, dict] = {
    "boss": {
        "label": "BOSS直聘",
        "action": "打招呼",          # 动作词：已招呼 / 沟通
        "supports_greeting": True,  # 是否有招呼语/AI 招呼/发图
        "supports_filters": ["salary", "experience", "degree", "scale"],
    },
    "zhilian": {
        "label": "智联招聘",
        "action": "投递",           # 动作词：已投递
        "supports_greeting": False,
        "supports_filters": [],
    },
}

# 惰性导入，避免循环依赖（boss_automator → platforms.base）
_AUTO_MAP: Dict[str, str] = {
    "boss": "..boss_automator:BossAutomator",
    "zhilian": ".zhilian:ZhilianAutomator",
}

_resolved: Dict[str, Type[BasePlatformAutomator]] = {}


def resolve_automator(platform: Optional[str]) -> Type[BasePlatformAutomator]:
    """platform key → 自动化器类。未知/为空回退 BOSS。"""
    key = (platform or "boss").strip().lower()
    if key not in _AUTO_MAP:
        key = "boss"
    cls = _resolved.get(key)
    if cls is not None:
        return cls

    module_path, attr = _AUTO_MAP[key].split(":")
    import importlib
    module = importlib.import_module(module_path, __package__)
    cls = getattr(module, attr)
    _resolved[key] = cls
    return cls


def list_platforms() -> List[dict]:
    """平台列表（供 API 下发前端）。"""
    return [
        {"platform": k, **meta}
        for k, meta in PLATFORM_META.items()
    ]
