"""本地鉴权路由：登录/登出/状态查询（转发到云端）。"""
from __future__ import annotations

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..core.cloud_auth import CloudAuthError, cloud_auth
from ..core.config import CLOUD_SERVER_URL
from ..core.device import device_headers

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    account: str = Field(min_length=3, max_length=64)
    password: str
    # 用户勾选同意协议时的文档版本（可选，便于留痕）
    consent_version: str | None = None


class ChangePasswordBody(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class SendCodeBody(BaseModel):
    email: str = Field(min_length=8, max_length=64)


class RegisterBody(BaseModel):
    email: str = Field(min_length=8, max_length=64)
    code: str = Field(min_length=6, max_length=6)
    password: str = Field(min_length=6, max_length=128)
    invite_code: str | None = None
    consent_version: str | None = None


@router.post("/send-code")
async def send_code(body: SendCodeBody) -> dict:
    """代理：向云端申请注册验证码（仅 QQ 邮箱，云端限频）。"""
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            resp = await client.post(
                f"{CLOUD_SERVER_URL}/auth/send-code",
                json={"email": body.email},
                headers=device_headers(),
            )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接云端：{e}")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail") or "验证码发送失败"
        except Exception:
            detail = "验证码发送失败"
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.post("/register")
async def register(body: RegisterBody) -> dict:
    """自助注册（注册成功即登录，会话由 cloud_auth 接管）。"""
    try:
        return await cloud_auth.register(
            body.email, body.code, body.password, body.invite_code, body.consent_version
        )
    except CloudAuthError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)


class ResetPasswordBody(BaseModel):
    email: str = Field(min_length=8, max_length=64)
    code: str = Field(min_length=6, max_length=6)
    new_password: str = Field(min_length=6, max_length=128)


async def _post_public(path: str, payload: dict, fail_detail: str) -> dict:
    """无需登录态的云端 POST 代理（发码/找回等），透传云端状态码与 detail。"""
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            resp = await client.post(f"{CLOUD_SERVER_URL}{path}", json=payload, headers=device_headers())
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接云端：{e}")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail") or fail_detail
        except Exception:
            detail = fail_detail
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.post("/forgot-code")
async def forgot_code(body: SendCodeBody) -> dict:
    """代理：忘记密码，向已注册 QQ 邮箱发送重置验证码。"""
    return await _post_public("/auth/forgot-code", {"email": body.email}, "验证码发送失败")


@router.post("/reset-password")
async def reset_password(body: ResetPasswordBody) -> dict:
    """代理：用邮箱验证码重置密码（成功后旧登录态全部失效，需重新登录）。"""
    return await _post_public(
        "/auth/reset-password",
        {"email": body.email, "code": body.code, "new_password": body.new_password},
        "密码重置失败",
    )


async def _cloud_get(path: str) -> dict:
    token = cloud_auth.current_token()
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{CLOUD_SERVER_URL}{path}",
                headers={"Authorization": f"Bearer {token}", **device_headers()},
            )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接云端：{e}")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail") or "请求失败"
        except Exception:
            detail = "请求失败"
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/checkin")
async def checkin_status() -> dict:
    """代理：签到状态（今日是否已签、连签天数、奖励池余额）。"""
    return await _cloud_get("/auth/checkin")


@router.post("/checkin")
async def checkin() -> dict:
    """代理：每日签到，奖励进永久奖励池。"""
    token = cloud_auth.current_token()
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                f"{CLOUD_SERVER_URL}/auth/checkin",
                headers={"Authorization": f"Bearer {token}", **device_headers()},
            )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接云端：{e}")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail") or "签到失败"
        except Exception:
            detail = "签到失败"
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


@router.get("/invite")
async def invite_info() -> dict:
    """代理：我的邀请码与邀请战绩。"""
    return await _cloud_get("/auth/invite")


@router.post("/login")
async def login(body: LoginBody) -> dict:
    try:
        return await cloud_auth.login(body.account, body.password, body.consent_version)
    except CloudAuthError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)


@router.post("/logout")
async def logout() -> dict:
    return await cloud_auth.logout()


@router.get("/status")
async def status() -> dict:
    return cloud_auth.snapshot()


@router.get("/cloud-models")
async def cloud_models() -> list[dict]:
    """代理：从云端拉取已发布的模型模板列表。"""
    token = cloud_auth.current_token()
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{CLOUD_SERVER_URL}/client/models",
                headers={"Authorization": f"Bearer {token}", **device_headers()},
            )
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail="云端模型拉取失败")
        templates = resp.json()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接云端：{e}")
    # 缓存模板能力信息（multimodal 等），供本地 is_current_model_multimodal 判断云端模型
    try:
        from ..services.provider_settings import load_settings, save_settings
        settings = load_settings()
        settings["cloud_models"] = templates
        save_settings(settings)
    except Exception:
        pass
    return templates


@router.post("/cloud-activate")
async def cloud_activate(body: dict) -> dict:
    """激活云端官方模型：设置 provider 为 cloud:<template_id>。"""
    template_id = body.get("template_id")
    if template_id is None:
        raise HTTPException(status_code=400, detail="template_id 必填")
    provider = f"cloud:{template_id}"
    from ..services.provider_settings import load_settings, save_settings
    settings = load_settings()
    settings["provider"] = provider
    settings["model"] = ""
    save_settings(settings)
    return {"ok": True, "provider": provider}


@router.post("/change-password")
async def change_password(body: ChangePasswordBody) -> dict:
    """代理：修改当前登录用户的密码（转发到云端）。"""
    token = cloud_auth.current_token()
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{CLOUD_SERVER_URL}/auth/change-password",
                headers={"Authorization": f"Bearer {token}", **device_headers()},
                json={"old_password": body.old_password, "new_password": body.new_password},
            )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接云端：{e}")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail") or "密码修改失败"
        except Exception:
            detail = "密码修改失败"
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


# 额度用量明细的来源 → 展示名称
SOURCE_LABELS = {
    "greeting": "自动打招呼",
    "chat": "简历对话",
    "copy": "AI 话术生成",
    "interview": "模拟面试",
    "resume": "简历解析/生成",
    "test": "模型测试",
    "other": "其他",
}


@router.get("/usage")
async def usage() -> dict:
    """代理：云端额度用量统计（今日/本月消耗、剩余额度与按功能来源明细）。"""
    token = cloud_auth.current_token()
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{CLOUD_SERVER_URL}/auth/usage",
                headers={"Authorization": f"Bearer {token}", **device_headers()},
            )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"无法连接云端：{e}")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail") or "额度查询失败"
        except Exception:
            detail = "额度查询失败"
        raise HTTPException(status_code=resp.status_code, detail=detail)
    data = resp.json()
    for item in data.get("today_by_source", []) + data.get("month_by_source", []):
        item["label"] = SOURCE_LABELS.get(item.get("source"), item.get("source") or "其他")
    return data
