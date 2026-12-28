"""增长体系：自助注册开关、注册赠送、每日签到（连签加成）、邀请双向奖励。

数值全部存 system_settings，管理后台可改、重启不丢；缺省用 DEFAULTS。
奖励统一进 users.bonus_tokens（永久奖励池），扣费顺序见 quota.reserve_tokens。
"""
from __future__ import annotations

import datetime as dt
import secrets
import string

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db.models import CheckIn, InviteLog, SystemSetting, User
from .quota import BEIJING_TZ, today_str

# key -> 默认值（int 或 bool）
DEFAULTS: dict[str, int | bool] = {
    "register_enabled": True,          # 自助注册总开关
    "register_gift_enabled": True,     # 注册即送开关（关闭后注册不发奖励池）
    "register_gift_tokens": 100_000,   # 注册即送（奖励池）
    "new_user_daily_quota": 50_000,    # 自助注册用户的个人每日基础额度
    "checkin_enabled": True,           # 每日签到总开关（关闭后客户端隐藏签到入口，接口拒绝）
    "checkin_reward": 20_000,          # 每日签到基础奖励
    "checkin_streak_bonus": 50_000,    # 连签满周期当天额外加成
    "checkin_streak_cycle": 7,         # 连签加成周期（天）
    "invite_enabled": True,             # 邀请奖励开关（关闭后注册仍可填码留痕但不计奖）
    "invite_reward_inviter": 100_000,  # 邀请成功：邀请人奖励
    "invite_reward_invitee": 50_000,   # 邀请成功：被邀人奖励
    "invite_daily_cap": 10,            # 每个邀请人每日计奖上限
    # ── 客户端功能开关（非增长体系，复用同一张 system_settings 表）──
    "model_menu_enabled": True,       # 客户端侧边栏「模型管理」菜单（关闭后菜单隐藏）
}

# 功能开关 key 列表（供后台一次读取/客户端感知）
SWITCH_KEYS = (
    "register_enabled",
    "register_gift_enabled",
    "checkin_enabled",
    "invite_enabled",
    "model_menu_enabled",
)


def model_menu_enabled(db: Session) -> bool:
    return bool(get_value(db, "model_menu_enabled"))

_CODE_ALPHABET = string.ascii_uppercase.replace("O", "").replace("I", "") + "23456789"


def get_value(db: Session, key: str) -> int | bool:
    default = DEFAULTS[key]
    row = db.get(SystemSetting, key)
    if row is not None:
        try:
            if isinstance(default, bool):
                return row.value == "1"
            return max(0, int(row.value))
        except (TypeError, ValueError):
            pass
    return default


def register_enabled(db: Session) -> bool:
    return bool(get_value(db, "register_enabled"))


def checkin_enabled(db: Session) -> bool:
    return bool(get_value(db, "checkin_enabled"))


def invite_enabled(db: Session) -> bool:
    return bool(get_value(db, "invite_enabled"))


def register_gift_enabled(db: Session) -> bool:
    return bool(get_value(db, "register_gift_enabled"))


def growth_flags(db: Session) -> dict:
    """全部功能开关的当前状态（后台概览展示；登录/心跳下发给客户端据此渲染入口）。"""
    return {k: bool(get_value(db, k)) for k in SWITCH_KEYS}


def all_settings(db: Session) -> dict:
    return {k: get_value(db, k) for k in DEFAULTS}


def update_settings(db: Session, payload: dict) -> dict:
    """只接受 DEFAULTS 中已知 key；bool 存 '1'/'0'，int 存字符串。"""
    for key, value in payload.items():
        if key not in DEFAULTS or value is None:
            continue
        if isinstance(DEFAULTS[key], bool):
            stored = "1" if value else "0"
        else:
            stored = str(max(0, int(value)))
        row = db.get(SystemSetting, key)
        if row is not None:
            row.value = stored
            row.updated_at = dt.datetime.utcnow()
        else:
            db.add(SystemSetting(key=key, value=stored, updated_at=dt.datetime.utcnow()))
    db.commit()
    return all_settings(db)


def gen_invite_code(db: Session) -> str:
    """8 位无歧义字符邀请码，查重后返回。"""
    for _ in range(20):
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
        if db.query(User).filter(User.invite_code == code).first() is None:
            return code
    raise RuntimeError("邀请码生成失败，请重试")


def ensure_invite_code(db: Session, user: User) -> str:
    """老账号没有邀请码时补生成。"""
    if not user.invite_code:
        user.invite_code = gen_invite_code(db)
        db.commit()
        db.refresh(user)
    return user.invite_code


def _add_bonus(db: Session, user_id: int, amount: int) -> None:
    if amount <= 0:
        return
    db.execute(
        text("UPDATE users SET bonus_tokens = bonus_tokens + :amt WHERE id = :u"),
        {"amt": amount, "u": user_id},
    )


def apply_invite_rewards(
    db: Session, inviter: User, invitee: User, device_id: str
) -> tuple[int, int, str]:
    """注册成功后结算邀请奖励，返回 (邀请人奖励, 被邀人奖励, 不计奖原因)。

    规则：不能自邀；同一设备指纹只计奖一次；邀请人当日计奖数达到上限后不再计奖。
    无论是否计奖都写 InviteLog 留痕（invited_count 统计全部通过邀请码注册的人数）。
    """
    day = today_str()
    inviter_reward = int(get_value(db, "invite_reward_inviter"))
    invitee_reward = int(get_value(db, "invite_reward_invitee"))
    note = ""

    if not invite_enabled(db):
        inviter_reward = invitee_reward = 0
        note = "邀请活动已关闭"
    elif inviter.id == invitee.id:
        inviter_reward = invitee_reward = 0
        note = "自邀不计奖"
    elif device_id and db.query(InviteLog).filter(
        InviteLog.device_id == device_id, InviteLog.inviter_reward > 0
    ).first():
        inviter_reward = invitee_reward = 0
        note = "该设备已享受过邀请奖励"
    else:
        cap = int(get_value(db, "invite_daily_cap"))
        today_rewarded = (
            db.query(func.count(InviteLog.id))
            .filter(InviteLog.inviter_id == inviter.id, InviteLog.day == day, InviteLog.inviter_reward > 0)
            .scalar()
        ) or 0
        if today_rewarded >= cap:
            inviter_reward = invitee_reward = 0
            note = "邀请人当日计奖已达上限"

    _add_bonus(db, inviter.id, inviter_reward)
    _add_bonus(db, invitee.id, invitee_reward)
    db.add(
        InviteLog(
            inviter_id=inviter.id,
            invitee_id=invitee.id,
            device_id=device_id or "",
            inviter_reward=inviter_reward,
            invitee_reward=invitee_reward,
            note=note,
            day=day,
        )
    )
    db.commit()
    return inviter_reward, invitee_reward, note


def checkin_status(db: Session, user: User) -> dict:
    day = today_str()
    today_row = db.query(CheckIn).filter(CheckIn.user_id == user.id, CheckIn.day == day).first()
    if today_row:
        streak = today_row.streak
    else:
        yesterday = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
        yrow = db.query(CheckIn).filter(CheckIn.user_id == user.id, CheckIn.day == yesterday).first()
        streak = yrow.streak if yrow else 0
    cycle = max(1, int(get_value(db, "checkin_streak_cycle")))
    # 距下一次连签加成的天数：0=下一次签到（未签时即今天）就有加成
    next_streak = streak if today_row else streak + 1
    return {
        "enabled": checkin_enabled(db),
        "checked_today": today_row is not None,
        "streak": streak,
        "bonus_balance": int(user.bonus_tokens or 0),
        "base_reward": int(get_value(db, "checkin_reward")),
        "streak_bonus": int(get_value(db, "checkin_streak_bonus")),
        "streak_cycle": cycle,
        "days_to_bonus": (cycle - (next_streak % cycle)) % cycle,
    }


def do_checkin(db: Session, user: User) -> dict:
    """每日签到：一天一次（北京时间），连签满周期当天额外加成，奖励进永久池。"""
    if not checkin_enabled(db):
        raise ValueError("签到活动暂未开放")
    day = today_str()
    exists = db.query(CheckIn).filter(CheckIn.user_id == user.id, CheckIn.day == day).first()
    if exists:
        raise ValueError("今日已签到，明天再来")

    yesterday = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
    yrow = db.query(CheckIn).filter(CheckIn.user_id == user.id, CheckIn.day == yesterday).first()
    streak = (yrow.streak + 1) if yrow else 1

    base = int(get_value(db, "checkin_reward"))
    cycle = max(1, int(get_value(db, "checkin_streak_cycle")))
    extra = int(get_value(db, "checkin_streak_bonus")) if streak % cycle == 0 else 0
    reward = base + extra

    row = CheckIn(user_id=user.id, day=day, streak=streak, reward=reward)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ValueError("今日已签到，明天再来")
    _add_bonus(db, user.id, reward)
    db.commit()
    db.refresh(user)
    return {
        "ok": True,
        "reward": reward,
        "streak_bonus_applied": extra > 0,
        "streak": streak,
        "bonus_balance": int(user.bonus_tokens or 0),
    }


def beijing_day_start_utc() -> dt.datetime:
    """北京时间今日 0 点对应的 naive UTC 时间（用于按日限频统计 created_at）。"""
    now_bj = dt.datetime.now(BEIJING_TZ)
    start_bj = now_bj.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_bj.astimezone(dt.timezone.utc).replace(tzinfo=None)