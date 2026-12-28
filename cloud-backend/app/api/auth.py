"""认证 API：注册 / 登录 / 当前用户 / 心跳 / 修改密码 / 额度用量 / 签到 / 邀请。"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..core import growth, mailer, quota, rate_limit
from ..core.config import TRUST_PROXY
from ..core.deps import get_current_user, get_db, utcnow
from ..db.models import CheckIn, EmailCode, InviteLog, User, UserUsage, UserUsageSource
from ..schemas.auth import (
    ChangePasswordRequest,
    ForgotCodeRequest,
    HeartbeatResponse,
    LoginRequest,
    LoginResponse,
    RegisterRequest,
    ResetPasswordRequest,
    SendCodeRequest,
    UserOut,
)
from ..core.security import create_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

# 仅支持 QQ 邮箱（qq.com；foxmail.com 别名不放行）
QQ_EMAIL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,31}@qq\.com$")
CODE_TTL_MINUTES = 5
CODE_RESEND_SECONDS = 60
CODE_MAX_PER_EMAIL_DAY = 10
CODE_MAX_PER_IP_DAY = 20
CODE_MAX_ATTEMPTS = 5


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _code_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def client_ip(request: Request) -> str:
    """真实客户端 IP：反代部署时从 X-Forwarded-For（首个）或 X-Real-IP 取，否则用直连地址。

    限频、登录锁定都依赖它；取错会让所有用户共享同一个 IP 配额。
    """
    if TRUST_PROXY:
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first[:64]
        real = request.headers.get("x-real-ip", "").strip()
        if real:
            return real[:64]
    return request.client.host if request.client else "unknown"


def _issue_code(db: Session, email: str, purpose: str, ip: str) -> str:
    """生成并落库 6 位验证码（发新码作废同用途旧码），返回明文。限频：60s 冷却 + 邮箱/IP 每日上限。"""
    now = utcnow()
    latest = (
        db.query(EmailCode)
        .filter(EmailCode.email == email, EmailCode.purpose == purpose)
        .order_by(EmailCode.id.desc())
        .first()
    )
    if latest:
        elapsed = (now - latest.created_at).total_seconds()
        if elapsed < CODE_RESEND_SECONDS:
            raise HTTPException(
                status_code=429,
                detail=f"发送过于频繁，请 {int(CODE_RESEND_SECONDS - elapsed) + 1} 秒后再试",
            )
    day_start = growth.beijing_day_start_utc()
    email_count = (
        db.query(func.count(EmailCode.id))
        .filter(EmailCode.email == email, EmailCode.created_at >= day_start)
        .scalar()
    ) or 0
    if email_count >= CODE_MAX_PER_EMAIL_DAY:
        raise HTTPException(status_code=429, detail="该邮箱今日发送次数已达上限，请明天再试")
    ip_count = (
        db.query(func.count(EmailCode.id))
        .filter(EmailCode.ip == ip, EmailCode.created_at >= day_start)
        .scalar()
    ) or 0
    if ip_count >= CODE_MAX_PER_IP_DAY:
        raise HTTPException(status_code=429, detail="当前网络今日发送次数已达上限，请明天再试")

    code = f"{secrets.randbelow(1_000_000):06d}"
    db.query(EmailCode).filter(EmailCode.email == email, EmailCode.purpose == purpose).delete()
    db.add(
        EmailCode(
            email=email,
            code_hash=_code_hash(code),
            purpose=purpose,
            expires_at=now + dt.timedelta(minutes=CODE_TTL_MINUTES),
            ip=ip,
        )
    )
    db.commit()
    return code


def _verify_code(db: Session, email: str, purpose: str, code: str) -> None:
    """校验验证码；错 5 次作废。失败统一抛 400。"""
    row = (
        db.query(EmailCode)
        .filter(EmailCode.email == email, EmailCode.purpose == purpose)
        .order_by(EmailCode.id.desc())
        .first()
    )
    if row is None:
        raise HTTPException(status_code=400, detail="请先获取邮箱验证码")
    if row.expires_at < utcnow():
        raise HTTPException(status_code=400, detail="验证码已过期，请重新获取")
    if row.attempts >= CODE_MAX_ATTEMPTS:
        raise HTTPException(status_code=400, detail="验证码错误次数过多，请重新获取")
    if row.code_hash != _code_hash(code):
        row.attempts += 1
        db.commit()
        raise HTTPException(status_code=400, detail="验证码错误")


def _send_code_mail(db: Session, email: str, code: str, purpose: str) -> None:
    """发信；失败则回收刚落库的验证码并返回 502。"""
    try:
        mailer.send_verification_code(email, code, CODE_TTL_MINUTES, purpose)
    except Exception as e:
        db.query(EmailCode).filter(EmailCode.email == email, EmailCode.purpose == purpose).delete()
        db.commit()
        raise HTTPException(status_code=502, detail=f"验证码邮件发送失败，请稍后重试（{str(e)[:120]}）")


@router.post("/send-code")
def send_code(body: SendCodeRequest, request: Request, db: Session = Depends(get_db)):
    """发送注册验证码：仅 QQ 邮箱；60s 重发冷却 + 邮箱/IP 每日限频。"""
    if not growth.register_enabled(db):
        raise HTTPException(status_code=403, detail="自助注册暂未开放，请联系管理员开通账号")
    email = _normalize_email(body.email)
    if not QQ_EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="仅支持 QQ 邮箱（@qq.com）注册")
    if not mailer.smtp_configured():
        raise HTTPException(status_code=503, detail="邮件服务未配置，暂时无法自助注册，请联系管理员")
    if db.query(User).filter(User.account == email).first():
        raise HTTPException(status_code=400, detail="该邮箱已注册，请直接登录")

    code = _issue_code(db, email, "register", client_ip(request))
    _send_code_mail(db, email, code, "register")
    return {"ok": True, "message": f"验证码已发送至 {email}，{CODE_TTL_MINUTES} 分钟内有效"}


@router.post("/forgot-code")
def forgot_code(body: ForgotCodeRequest, request: Request, db: Session = Depends(get_db)):
    """忘记密码：向已注册的 QQ 邮箱发送重置验证码。

    邮箱未注册时同样返回成功文案，不暴露账号是否存在；真正发码只在账号存在时进行。
    """
    email = _normalize_email(body.email)
    if not QQ_EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="仅支持 QQ 邮箱（@qq.com）账号找回")
    user = db.query(User).filter(User.account == email).first()
    if user is None or user.status == "banned" or not mailer.smtp_configured():
        # 不提示账号状态；未配 SMTP 时提示管理员处理
        if user is not None and not mailer.smtp_configured():
            raise HTTPException(status_code=503, detail="邮件服务未配置，暂时无法自助找回，请联系管理员")
        return {"ok": True, "message": f"如果 {email} 已注册，验证码将发送至该邮箱，{CODE_TTL_MINUTES} 分钟内有效"}
    code = _issue_code(db, email, "reset", client_ip(request))
    _send_code_mail(db, email, code, "reset")
    return {"ok": True, "message": f"验证码已发送至 {email}，{CODE_TTL_MINUTES} 分钟内有效"}


@router.post("/reset-password")
def reset_password(body: ResetPasswordRequest, request: Request, db: Session = Depends(get_db)):
    """忘记密码：校验重置验证码 → 更新密码 → 使该账号所有旧会话失效。"""
    ip = client_ip(request)
    limit_key = f"{ip}:reset"
    remaining = rate_limit.check_locked(limit_key)
    if remaining > 0:
        raise HTTPException(status_code=429, detail=f"尝试次数过多，请约 {max(1, remaining // 60)} 分钟后再试")
    email = _normalize_email(body.email)
    if not QQ_EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="仅支持 QQ 邮箱（@qq.com）账号找回")
    user = db.query(User).filter(User.account == email).first()
    if user is None:
        rate_limit.record_fail(limit_key)
        raise HTTPException(status_code=400, detail="验证码错误")
    try:
        _verify_code(db, email, "reset", body.code)
    except HTTPException:
        rate_limit.record_fail(limit_key)
        raise
    rate_limit.record_success(limit_key)
    user.password_hash = hash_password(body.new_password)
    user.session_id = None  # 所有旧 token 立即失效，用户需用新密码重新登录
    db.query(EmailCode).filter(EmailCode.email == email, EmailCode.purpose == "reset").delete()
    db.commit()
    return {"ok": True, "message": "密码已重置，请使用新密码登录"}


@router.post("/register", response_model=LoginResponse)
def register(
    body: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    device_id: str = Header(default="", alias="X-Device-Id"),
    device_name: str = Header(default="", alias="X-Device-Name"),
):
    """QQ 邮箱自助注册：校验验证码 → 建号（送注册礼 + 日额度）→ 结算邀请奖励 → 自动登录。"""
    if not growth.register_enabled(db):
        raise HTTPException(status_code=403, detail="自助注册暂未开放，请联系管理员开通账号")
    email = _normalize_email(body.email)
    if not QQ_EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="仅支持 QQ 邮箱（@qq.com）注册")

    # 验证码校验（复用公共逻辑：错 5 次作废）
    _verify_code(db, email, "register", body.code)

    if db.query(User).filter(User.account == email).first():
        raise HTTPException(status_code=400, detail="该邮箱已注册，请直接登录")

    # 邀请码（选填）：填了但无效则报错，避免静默吞掉
    inviter: User | None = None
    invite_code = (body.invite_code or "").strip().upper()
    if invite_code:
        inviter = db.query(User).filter(User.invite_code == invite_code).first()
        if inviter is None:
            raise HTTPException(status_code=400, detail="邀请码不存在，请核对后重试（也可留空跳过）")
        if inviter.status == "banned":
            inviter = None  # 封禁账号的邀请码不计奖，但不阻断注册

    user = User(
        account=email,
        password_hash=hash_password(body.password),
        nickname=email.split("@")[0],
        role="user",
        status="active",
        daily_token_quota=int(growth.get_value(db, "new_user_daily_quota")),
        # 注册赠送开关关闭时不发奖励池额度
        bonus_tokens=(
            int(growth.get_value(db, "register_gift_tokens")) if growth.register_gift_enabled(db) else 0
        ),
        invite_code=growth.gen_invite_code(db),
        invited_by=inviter.id if inviter else None,
        register_source="self",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    # 邀请双向奖励（同设备防薅 / 每日上限在 growth 内处理）
    if inviter is not None:
        growth.apply_invite_rewards(db, inviter, user, device_id)
        db.refresh(user)

    # 注册即登录：绑定当前设备（与登录同一套单设备策略）
    if device_id:
        user.device_id = device_id
        user.device_bound_at = utcnow()
    if device_name:
        user.device_name = device_name[:120]
    if body.consent_version:
        user.consent_version = body.consent_version
        user.consent_at = utcnow()
    user.last_login_at = utcnow()
    user.last_heartbeat_at = utcnow()
    user.session_id = uuid.uuid4().hex
    # 验证码用完即删
    db.query(EmailCode).filter(EmailCode.email == email, EmailCode.purpose == "register").delete()
    db.commit()
    db.refresh(user)
    token = create_token(user.id, user.role, user.session_id)
    return LoginResponse(
        token=token,
        user=UserOut.model_validate(user, from_attributes=True),
        flags=growth.growth_flags(db),
    )


@router.post("/login", response_model=LoginResponse)
def login(
    body: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    device_id: str = Header(default="", alias="X-Device-Id"),
    device_name: str = Header(default="", alias="X-Device-Name"),
):
    ip = client_ip(request)
    limit_key = f"{ip}:{body.account}"
    remaining = rate_limit.check_locked(limit_key)
    if remaining > 0:
        raise HTTPException(
            status_code=429,
            detail=f"登录失败次数过多，请约 {max(1, remaining // 60)} 分钟后再试",
        )
    user = db.query(User).filter(User.account == body.account).first()
    if user is None or not verify_password(body.password, user.password_hash):
        rate_limit.record_fail(limit_key)
        raise HTTPException(status_code=401, detail="账号或密码错误")
    if user.status == "banned":
        raise HTTPException(status_code=403, detail=f"账户已被禁用：{user.ban_reason or '违规使用'}")

    # 单设备绑定：普通用户首次登录即绑定当前电脑，之后其他电脑一律拒绝
    if user.role != "admin" and device_id:
        if user.device_id and device_id != user.device_id:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"该账号已绑定其他电脑（{user.device_name or '未知设备'}）。"
                    "如需更换电脑，请联系管理员解绑后再登录"
                ),
            )
        if not user.device_id:
            user.device_id = device_id
            user.device_bound_at = utcnow()
        if device_name:
            user.device_name = device_name[:120]

    rate_limit.record_success(limit_key)
    user.last_login_at = utcnow()
    user.last_heartbeat_at = utcnow()
    # 协议同意留痕：版本发生变化或首次登录时记录
    if body.consent_version:
        user.consent_version = body.consent_version
        user.consent_at = utcnow()
    # 刷新会话 id：同一账号在任何地方再次登录，会让先前的 token 立即失效
    user.session_id = uuid.uuid4().hex
    db.commit()
    token = create_token(user.id, user.role, user.session_id)
    return LoginResponse(
        token=token,
        user=UserOut.model_validate(user, from_attributes=True),
        flags=growth.growth_flags(db),
    )


@router.post("/logout")
def logout(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """注销当前会话：清空 session_id，使该 token 立即失效。"""
    user.session_id = None
    db.commit()
    return {"ok": True, "message": "已退出登录"}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return UserOut.model_validate(user, from_attributes=True)


@router.post("/heartbeat", response_model=HeartbeatResponse)
def heartbeat(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """客户端定时调用；封禁用户会在这里被 get_current_user 拦下（403）。"""
    user.last_heartbeat_at = utcnow()
    db.commit()
    return HeartbeatResponse(
        ok=True,
        status=user.status,
        ban_reason=None,
        flags=growth.growth_flags(db),
    )


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """修改自己的密码：需验证原密码；失败次数过多会被临时锁定。"""
    ip = client_ip(request)
    limit_key = f"{ip}:chpw:{user.id}"
    remaining = rate_limit.check_locked(limit_key)
    if remaining > 0:
        raise HTTPException(
            status_code=429,
            detail=f"尝试次数过多，请约 {max(1, remaining // 60)} 分钟后再试",
        )
    if not verify_password(body.old_password, user.password_hash):
        rate_limit.record_fail(limit_key)
        raise HTTPException(status_code=400, detail="原密码错误")
    if verify_password(body.new_password, user.password_hash):
        raise HTTPException(status_code=400, detail="新密码不能与原密码相同")
    rate_limit.record_success(limit_key)
    user.password_hash = hash_password(body.new_password)
    db.commit()
    return {"ok": True, "message": "密码已更新"}


@router.get("/checkin")
def checkin_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """签到状态：今日是否已签、连签天数、奖励池余额与奖励规则。"""
    return growth.checkin_status(db, user)


@router.post("/checkin")
def checkin(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """每日签到（北京时间一天一次），奖励进永久奖励池；连签满周期当天额外加成。活动关闭时 403。"""
    if not growth.checkin_enabled(db):
        raise HTTPException(status_code=403, detail="签到活动暂未开放")
    try:
        return growth.do_checkin(db, user)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/invite")
def invite_info(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """我的邀请码与邀请战绩；老账号首次访问自动补生成邀请码。"""
    code = growth.ensure_invite_code(db, user)
    invited_count = (
        db.query(func.count(InviteLog.id)).filter(InviteLog.inviter_id == user.id).scalar()
    ) or 0
    total_reward = (
        db.query(func.sum(InviteLog.inviter_reward)).filter(InviteLog.inviter_id == user.id).scalar()
    ) or 0
    today = quota.today_str()
    today_count = (
        db.query(func.count(InviteLog.id))
        .filter(InviteLog.inviter_id == user.id, InviteLog.day == today, InviteLog.inviter_reward > 0)
        .scalar()
    ) or 0
    return {
        "enabled": growth.invite_enabled(db),
        "invite_code": code,
        "invited_count": int(invited_count),
        "total_reward": int(total_reward),
        "today_rewarded_count": int(today_count),
        "reward_inviter": int(growth.get_value(db, "invite_reward_inviter")),
        "reward_invitee": int(growth.get_value(db, "invite_reward_invitee")),
        "daily_cap": int(growth.get_value(db, "invite_daily_cap")),
        "bonus_balance": int(user.bonus_tokens or 0),
    }


@router.get("/usage")
def usage(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """当前用户的额度用量统计：今日/本月消耗、今日剩余额度与按功能来源明细。"""
    today = quota.today_str()
    month_prefix = today[:7]

    today_row = (
        db.query(UserUsage).filter(UserUsage.user_id == user.id, UserUsage.day == today).first()
    )
    month_agg = (
        db.query(func.sum(UserUsage.tokens), func.sum(UserUsage.requests))
        .filter(UserUsage.user_id == user.id, UserUsage.day.like(f"{month_prefix}%"))
        .first()
    )
    cap = quota.effective_quota(db, user.id)
    today_tokens = int(today_row.tokens or 0) if today_row else 0
    today_requests = int(today_row.requests or 0) if today_row else 0
    month_tokens = int(month_agg[0] or 0)
    month_requests = int(month_agg[1] or 0)

    today_by_source = [
        {"source": r.source, "tokens": int(r.tokens or 0), "requests": int(r.requests or 0)}
        for r in db.query(UserUsageSource)
        .filter(UserUsageSource.user_id == user.id, UserUsageSource.day == today)
        .all()
    ]
    month_rows = (
        db.query(
            UserUsageSource.source,
            func.sum(UserUsageSource.tokens),
            func.sum(UserUsageSource.requests),
        )
        .filter(UserUsageSource.user_id == user.id, UserUsageSource.day.like(f"{month_prefix}%"))
        .group_by(UserUsageSource.source)
        .all()
    )
    month_by_source = [
        {"source": s, "tokens": int(t or 0), "requests": int(q or 0)} for s, t, q in month_rows
    ]

    return {
        "day": today,
        "today_tokens": today_tokens,
        "today_requests": today_requests,
        "month_tokens": month_tokens,
        "month_requests": month_requests,
        "daily_quota": cap,
        "remaining_today": max(0, cap - today_tokens),
        # 奖励池：永久余额 + 今日从池中消耗
        "bonus_balance": int(user.bonus_tokens or 0),
        "today_bonus_tokens": int(today_row.bonus_tokens or 0) if today_row else 0,
        "today_by_source": today_by_source,
        "month_by_source": month_by_source,
    }
