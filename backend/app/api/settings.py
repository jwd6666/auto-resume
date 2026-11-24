"""设置相关 REST 路由：浏览器内核选择等。"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..services import app_settings
from ..services.browser_path import describe

router = APIRouter(prefix="/api/settings", tags=["settings"])


class BrowserSettingsIn(BaseModel):
    mode: Literal["auto", "system", "bundled"] = Field(..., description="内核来源策略")


def _payload(mode: str) -> dict:
    return describe(mode)  # type: ignore[arg-type]


@router.get("/browser")
async def get_browser_settings() -> dict:
    """返回当前内核策略、两套内核的实际路径/版本、以及版本落后告警。"""
    return _payload(app_settings.get("browser_mode", "auto"))


@router.put("/browser")
async def update_browser_settings(payload: BrowserSettingsIn) -> dict:
    """切换内核来源。只影响下一次启动浏览器，不影响已运行的任务。"""
    app_settings.save({"browser_mode": payload.mode})
    return _payload(payload.mode)


@router.post("/browser/rescan")
async def rescan_browser_settings() -> dict:
    """重新探测本机 Chrome（用户刚装完 Chrome 时用）。"""
    from ..services import browser_path

    browser_path._version_cache.clear()  # 版本缓存失效，强制重读
    return _payload(app_settings.get("browser_mode", "auto"))
