"""平台注册表：platform key → 自动化器类 + 元数据。

TaskManager 按 platform 从这里解析自动化器类；
未知 platform（老数据/拼写错误）一律回退 BOSS，保证老任务不坏。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Type

from .base import BasePlatformAutomator, platform_profile_key

ALL_PLATFORM_KEYS = ("boss", "zhilian", "job51", "liepin")

# 平台元数据（前端展示/表单裁剪与能力提示；前端各自维护自己的视觉色板）
PLATFORM_META: Dict[str, dict] = {
    "boss": {
        "label": "BOSS直聘",
        "short_label": "BOSS",
        "action": "打招呼",
        "supports_greeting": True,       # 招呼语 / AI 招呼
        "supports_resume_select": False, # BOSS 走账号默认在线简历
        "supports_image_resume": True,   # 可选追加发送图片简历
        "supports_ai": True,             # AI 招呼 + AI 匹配
        "supports_filters": ["salary", "experience", "degree", "scale", "filter_dead_hr", "min_salary_k"],
        "default_daily_limit": 50,
        "accent": "sky",
    },
    "zhilian": {
        "label": "智联招聘",
        "short_label": "智联",
        "action": "投递",
        "supports_greeting": False,
        "supports_resume_select": True,  # 支持在线/附件简历按名称选择
        "supports_image_resume": False,
        "supports_ai": True,             # 可选 AI 投前匹配
        "supports_filters": ["min_salary_k"],
        "default_daily_limit": 80,
        "accent": "teal",
    },
    "job51": {
        "label": "前程无忧51job",
        "short_label": "51job",
        "action": "投递",
        "supports_greeting": False,
        "supports_resume_select": True,
        "supports_image_resume": False,
        "supports_ai": False,            # 以关键词/薪资硬过滤为主，省 Token 更快
        "supports_filters": ["min_salary_k"],
        "default_daily_limit": 100,
        "accent": "blue",
    },
    "liepin": {
        "label": "猎聘",
        "short_label": "猎聘",
        "action": "投递",
        "supports_greeting": False,
        "supports_resume_select": True,
        "supports_image_resume": False,
        "supports_ai": False,
        "supports_filters": ["min_salary_k"],
        "default_daily_limit": 50,
        "accent": "amber",
    },
}

# 惰性导入，避免循环依赖（boss_automator → platforms.base）
_AUTO_MAP: Dict[str, str] = {
    "boss": "..boss_automator:BossAutomator",
    "zhilian": ".zhilian:ZhilianAutomator",
    "job51": ".job51:Job51Automator",
    "liepin": ".liepin:LiepinAutomator",
}

_resolved: Dict[str, Type[BasePlatformAutomator]] = {}


def normalize_platform(platform: Optional[str]) -> str:
    key = (platform or "boss").strip().lower()
    return key if key in _AUTO_MAP else "boss"


def resolve_automator(platform: Optional[str]) -> Type[BasePlatformAutomator]:
    """platform key → 自动化器类。未知/为空回退 BOSS。"""
    key = normalize_platform(platform)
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
        {"platform": k, "profile_key": platform_profile_key(k), **meta}
        for k, meta in PLATFORM_META.items()
    ]
