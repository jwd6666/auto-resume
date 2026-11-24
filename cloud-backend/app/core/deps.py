"""依赖注入：从请求解析 JWT → 当前用户。"""
from __future__ import annotations

import datetime as dt

import jwt as pyjwt
from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from ..core.security import decode_token
from ..db.database import SessionLocal
from ..db.models import User


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _extract_token(authorization: str) -> str:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少 Bearer Token")
    return authorization[len("Bearer "):]


def get_current_user(
    authorization: str = Header(default=""),
    device_id: str = Header(default="", alias="X-Device-Id"),
    db: Session = Depends(get_db),
) -> User:
    token = _extract_token(authorization)
    payload = decode_token(token)
    if payload is None:
        raise HTTPException(status_code=401, detail="Token 无效或已过期")
    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise HTTPException(status_code=401, detail="用户不存在")
    # 单会话校验：token 必须携带与库中一致的 sid；注销、换设备登录都会让旧 token 立即失效
    if user.role != "admin":
        sid = payload.get("sid")
        if not sid or sid != (user.session_id or ""):
            raise HTTPException(
                status_code=401,
                detail="账号已在其他设备登录或已退出，请重新登录",
            )
    # 单设备校验：账号已绑定的电脑才允许使用（防止同一账号在多台电脑轮换使用）
    if user.role != "admin" and user.device_id and device_id and device_id != user.device_id:
        raise HTTPException(
            status_code=403,
            detail=f"该账号已绑定其他电脑（{user.device_name or '未知设备'}），无法在本机使用",
        )
    if user.status == "banned":
        raise HTTPException(status_code=403, detail=f"账户已被禁用：{user.ban_reason or '违规使用'}")
    return user


def get_admin_user(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def utcnow() -> dt.datetime:
    return dt.datetime.utcnow()
