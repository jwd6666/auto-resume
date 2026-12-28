"""平台账号与简历中心 API：四平台元数据、登录/退出、简历列表读取与刷新。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..services.platforms.registry import ALL_PLATFORM_KEYS, list_platforms
from ..services.task_manager import manager

router = APIRouter(prefix="/api/platforms", tags=["platforms"])


@router.get("")
async def get_platforms() -> dict:
    return {"items": list_platforms()}


@router.get("/{platform}/status")
async def get_platform_status(platform: str) -> dict:
    if platform not in ALL_PLATFORM_KEYS:
        raise HTTPException(404, "未知平台")
    return manager.platform_status(platform)


@router.post("/{platform}/login")
async def login_platform(platform: str) -> dict:
    if platform not in ALL_PLATFORM_KEYS:
        raise HTTPException(404, "未知平台")
    return manager.start_platform_login(platform)


@router.post("/{platform}/logout")
async def logout_platform(platform: str) -> dict:
    if platform not in ALL_PLATFORM_KEYS:
        raise HTTPException(404, "未知平台")
    res = await manager.logout_platform(platform)
    if not res.get("ok"):
        raise HTTPException(409, res.get("msg") or "请先停止运行中的任务")
    return res


@router.get("/{platform}/resumes")
async def get_platform_resumes(platform: str) -> dict:
    if platform not in ALL_PLATFORM_KEYS:
        raise HTTPException(404, "未知平台")
    st = manager.platform_status(platform)
    return {
        "items": st.get("resumes") or [],
        "fetched_at": st.get("fetched_at"),
        "hint": st.get("hint"),
    }


@router.post("/{platform}/resumes/refresh")
async def refresh_platform_resumes(platform: str) -> dict:
    if platform not in ALL_PLATFORM_KEYS:
        raise HTTPException(404, "未知平台")
    return await manager.fetch_platform_resumes(platform, force=True)
