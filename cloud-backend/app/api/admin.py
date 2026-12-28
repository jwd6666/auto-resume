"""管理后台 API：用户列表 / 创建 / 封禁 / 解封 / 改密 / token 额度调整 / 增长体系配置。"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..core import growth, mailer, quota
from ..core.config import DAILY_TOKEN_QUOTA
from ..core.deps import get_admin_user, get_db, utcnow
from ..core.security import hash_password
from ..db.models import InviteLog, User, UserUsage
from ..schemas.auth import (
    BanRequest,
    BonusUpdateRequest,
    CreateUserRequest,
    GrowthSettingsRequest,
    QuotaUpdateRequest,
    UpdateUserRequest,
    UserOut,
)

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(get_admin_user)])


@router.get("/users", response_model=dict)
def list_users(
    db: Session = Depends(get_db),
    keyword: str = Query(default="", description="按账号/昵称模糊搜索"),
    status: str = Query(default="", pattern="^(|active|banned)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    q = db.query(User)
    if keyword:
        like = f"%{keyword}%"
        q = q.filter((User.account.like(like)) | (User.nickname.like(like)))
    if status:
        q = q.filter(User.status == status)
    total = q.count()
    items = (
        q.order_by(User.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    # 每个用户的邀请注册人数（含未计奖）
    ids = [u.id for u in items]
    invite_counts: dict[int, int] = {}
    if ids:
        rows = (
            db.query(InviteLog.inviter_id, func.count(InviteLog.id))
            .filter(InviteLog.inviter_id.in_(ids))
            .group_by(InviteLog.inviter_id)
            .all()
        )
        invite_counts = {uid: int(n) for uid, n in rows}
    result = []
    for u in items:
        data = UserOut.model_validate(u, from_attributes=True).model_dump()
        data["invited_count"] = invite_counts.get(u.id, 0)
        result.append(data)
    return {"total": total, "page": page, "page_size": page_size, "items": result}


@router.post("/users", response_model=UserOut)
def create_user(body: CreateUserRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.account == body.account).first():
        raise HTTPException(status_code=400, detail="该账号已存在")
    user = User(
        account=body.account,
        password_hash=hash_password(body.password),
        nickname=body.nickname or body.account,
        role="user",
        status="active",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user, from_attributes=True)


@router.put("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UpdateUserRequest, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if body.nickname is not None:
        user.nickname = body.nickname
    if body.password:
        user.password_hash = hash_password(body.password)
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user, from_attributes=True)


@router.post("/users/{user_id}/ban", response_model=UserOut)
def ban_user(user_id: int, body: BanRequest, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.role == "admin":
        raise HTTPException(status_code=400, detail="不能封禁管理员")
    user.status = "banned"
    user.ban_reason = body.reason or "违规使用"
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user, from_attributes=True)


@router.post("/users/{user_id}/unban", response_model=UserOut)
def unban_user(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    user.status = "active"
    user.ban_reason = None
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user, from_attributes=True)


@router.post("/users/{user_id}/unbind-device", response_model=UserOut)
def unbind_device(user_id: int, db: Session = Depends(get_db)):
    """解绑设备：清空设备绑定与当前会话，用户可在新电脑登录。"""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.role == "admin":
        raise HTTPException(status_code=400, detail="管理员账号无需设备解绑")
    user.device_id = None
    user.device_name = ""
    user.device_bound_at = None
    user.session_id = None  # 同时使该账号现有 token 失效
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user, from_attributes=True)


@router.delete("/users/{user_id}", response_model=dict)
def delete_user(user_id: int, admin: User = Depends(get_admin_user), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="不能删除自己")
    db.delete(user)
    db.commit()
    return {"ok": True}


@router.get("/quota", response_model=dict)
def get_quota_config(db: Session = Depends(get_db)):
    """整体默认日额度（未自定义时回退环境变量 DAILY_TOKEN_QUOTA）。"""
    value, customized = quota.global_quota_state(db)
    return {
        "global_quota": value,
        "customized": customized,
        "env_default": DAILY_TOKEN_QUOTA,
    }


@router.put("/quota", response_model=dict)
def update_quota_config(body: QuotaUpdateRequest, db: Session = Depends(get_db)):
    """提升/调整整体默认日额度；daily_token_quota=null 恢复环境变量默认。"""
    quota.set_global_quota(db, body.daily_token_quota)
    value, customized = quota.global_quota_state(db)
    return {"global_quota": value, "customized": customized, "env_default": DAILY_TOKEN_QUOTA}


@router.put("/users/{user_id}/quota", response_model=UserOut)
def update_user_quota(user_id: int, body: QuotaUpdateRequest, db: Session = Depends(get_db)):
    """调整个人每日 token 额度（当日即时生效）；null=清除个人额度、跟随整体默认。"""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    user.daily_token_quota = body.daily_token_quota
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user, from_attributes=True)


@router.put("/users/{user_id}/bonus", response_model=UserOut)
def update_user_bonus(user_id: int, body: BonusUpdateRequest, db: Session = Depends(get_db)):
    """调整用户奖励池余额：delta 可正可负，调整后不低于 0，即时生效。"""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    user.bonus_tokens = max(0, int(user.bonus_tokens or 0) + body.delta)
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user, from_attributes=True)


@router.get("/growth", response_model=dict)
def get_growth_settings(db: Session = Depends(get_db)):
    """增长体系配置：注册开关、注册赠送、签到/邀请奖励与 SMTP 配置状态。"""
    return {
        "settings": growth.all_settings(db),
        "smtp_configured": mailer.smtp_configured(),
        "defaults": growth.DEFAULTS,
    }


@router.put("/growth", response_model=dict)
def update_growth_settings(body: GrowthSettingsRequest, db: Session = Depends(get_db)):
    """更新增长体系配置（只更新传入字段，即时生效）。"""
    payload = body.model_dump(exclude_unset=True)
    settings = growth.update_settings(db, payload)
    return {"settings": settings, "smtp_configured": mailer.smtp_configured()}


@router.get("/stats", response_model=dict)
def stats(db: Session = Depends(get_db)):
    from sqlalchemy import func
    total = db.query(User).count()
    banned = db.query(User).filter(User.status == "banned").count()
    today = quota.today_str()
    today_usage = db.query(func.sum(UserUsage.tokens), func.sum(UserUsage.requests)).filter(UserUsage.day == today).first()
    total_usage = db.query(func.sum(UserUsage.tokens), func.sum(UserUsage.requests)).first()
    # 近 24h 活跃（最近一次心跳在 24h 内）
    since = utcnow() - dt.timedelta(hours=24)
    active_24h = db.query(User).filter(User.last_heartbeat_at >= since).count()
    # 奖励池：当前所有人余额之和 / 累计已消耗
    bonus_pool = db.query(func.sum(User.bonus_tokens)).scalar() or 0
    bonus_used = db.query(func.sum(UserUsage.bonus_tokens)).scalar() or 0
    return {
        "total_users": total,
        "banned_users": banned,
        "active_24h": active_24h,
        "today_tokens": today_usage[0] or 0,
        "today_requests": today_usage[1] or 0,
        "total_tokens": total_usage[0] or 0,
        "total_requests": total_usage[1] or 0,
        "bonus_pool_total": int(bonus_pool),
        "bonus_used_total": int(bonus_used),
        "growth_flags": growth.growth_flags(db),
        "smtp_configured": mailer.smtp_configured(),
    }


@router.get("/usage", response_model=dict)
def list_usage(
    db: Session = Depends(get_db),
    day: str = Query(default="", description="UTC 日期 YYYY-MM-DD，空=今天"),
    user_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    from sqlalchemy import func
    if not day:
        day = quota.today_str()
    q = db.query(UserUsage).filter(UserUsage.day == day)
    if user_id is not None:
        q = q.filter(UserUsage.user_id == user_id)
    total = q.count()
    items = q.order_by(UserUsage.tokens.desc()).offset((page - 1) * page_size).limit(page_size).all()
    global_quota = quota.get_global_quota(db)
    result = []
    for u in items:
        user = db.get(User, u.user_id)
        override = user.daily_token_quota if user else None
        result.append({
            "user_id": u.user_id,
            "account": user.account if user else "unknown",
            "nickname": user.nickname if user else "",
            "day": u.day,
            "tokens": u.tokens,
            "requests": u.requests,
            # 当日生效额度：个人覆盖优先，否则跟随整体默认
            "quota": override or global_quota,
            "quota_override": override,
            # 当日奖励池消耗 / 当前奖励池余额
            "bonus_used": int(u.bonus_tokens or 0),
            "bonus_balance": int(user.bonus_tokens or 0) if user else 0,
        })
    return {"total": total, "page": page, "page_size": page_size, "items": result}
