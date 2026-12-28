"""每用户每日云端模型 token 配额：原子预留 + 事后按实际用量结转。

计费流程：
1. 请求准入前，按「输入估算 + max_tokens」预留配额（INSERT OR IGNORE +
   单条条件 UPDATE，SQLite 单写者模型下原子生效，并发请求不会超卖）
2. 每日基础额度不足时，改从奖励池（users.bonus_tokens，永久余额）整笔预留
3. 请求结束后，用服务商返回的 usage.total_tokens 结转为实际用量；
   无 usage 时退回字符估算；上游报错全额退还（退回到原扣费桶）
4. 配额按北京时间日期重置（每天一行新记录）；奖励池跨日不清零

额度优先级：个人额度（users.daily_token_quota）> 整体默认额度
（system_settings 中可由管理后台修改）> 环境变量 DAILY_TOKEN_QUOTA。
"""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..core.config import DAILY_TOKEN_QUOTA
from ..db.database import SessionLocal
from ..db.models import SystemSetting, User

# system_settings 中整体默认日额度的 key
GLOBAL_QUOTA_KEY = "daily_token_quota"

BEIJING_TZ = dt.timezone(dt.timedelta(hours=8))


def today_str() -> str:
    """北京时间日期字符串（配额/签到/邀请按此重置与判定）。"""
    return dt.datetime.now(BEIJING_TZ).date().isoformat()


def global_quota_state(db: Session) -> tuple[int, bool]:
    """整体默认日额度，返回 (生效值, 是否已被管理后台自定义)。"""
    row = db.get(SystemSetting, GLOBAL_QUOTA_KEY)
    if row is not None:
        try:
            return max(1, int(row.value)), True
        except (TypeError, ValueError):
            pass
    return DAILY_TOKEN_QUOTA, False


def get_global_quota(db: Session) -> int:
    """当前生效的整体默认日额度。"""
    return global_quota_state(db)[0]


def set_global_quota(db: Session, value: int | None) -> None:
    """设置整体默认日额度；None 表示清除自定义、回退环境变量默认。"""
    row = db.get(SystemSetting, GLOBAL_QUOTA_KEY)
    if value is None:
        if row is not None:
            db.delete(row)
    elif row is not None:
        row.value = str(value)
        row.updated_at = dt.datetime.utcnow()
    else:
        db.add(SystemSetting(key=GLOBAL_QUOTA_KEY, value=str(value), updated_at=dt.datetime.utcnow()))
    db.commit()


def effective_quota(db: Session, user_id: int) -> int:
    """用户当前生效的日额度：个人覆盖优先，否则跟随整体默认。"""
    user = db.get(User, user_id)
    if user is not None and user.daily_token_quota:
        return user.daily_token_quota
    return get_global_quota(db)


def estimate_request_tokens(
    messages: list[dict], tools: list[dict] | None, max_tokens: int
) -> tuple[int, int]:
    """粗估单次请求的最坏消耗，返回 (预留总量, 输入估算)。

    中文约 1.5~2 字符/token、英文约 4 字符/token，取 /2 折中；
    估算仅用于准入预留，最终按服务商 usage 结转，误差会被修正。
    """
    chars = 0
    for m in messages:
        content = m.get("content") if isinstance(m, dict) else None
        if isinstance(content, str):
            chars += len(content)
        elif isinstance(content, list):
            # 多模态 content：只统计文本部分；图片按固定额度预留（最终按服务商 usage 结转修正），
            # 避免把 base64 字符数当 token 估算导致单次预留爆掉日配额
            for part in content:
                if isinstance(part, dict):
                    if isinstance(part.get("text"), str):
                        chars += len(part["text"])
                    elif isinstance(part.get("image_url"), (str, dict)):
                        chars += 2000
        else:
            chars += len(str(m))
    if tools:
        chars += sum(len(json.dumps(t, ensure_ascii=False)) for t in tools)
    est_input = max(1, (chars + 1) // 2)
    return est_input + max_tokens, est_input


def reserve_tokens(
    db: Session, user_id: int, amount: int, day: str | None = None, cap: int | None = None
) -> tuple[bool, int, str]:
    """预留配额，返回 (是否成功, 当日已用日额度 tokens, 扣费桶)。

    先试每日基础额度：UPDATE 带 `tokens + :amt <= :cap` 守卫，单条语句原子生效，
    并发请求中没有一个能把 tokens 推过上限，不会超卖。
    日额度不足时整笔改扣奖励池（bonus_tokens >= amt 守卫，同样原子）；
    两边都不够才拒绝。扣费桶 'daily' / 'bonus' 用于结转时退回原桶。
    cap 为生效额度（调用方可预先取好用于报错提示），缺省按用户现算。
    """
    day = day or today_str()
    if cap is None:
        cap = effective_quota(db, user_id)
    db.execute(
        text("INSERT OR IGNORE INTO user_usage (user_id, day, tokens, requests, bonus_tokens) VALUES (:u, :d, 0, 0, 0)"),
        {"u": user_id, "d": day},
    )
    db.commit()
    result = db.execute(
        text(
            "UPDATE user_usage SET tokens = tokens + :amt, requests = requests + 1 "
            "WHERE user_id = :u AND day = :d AND tokens + :amt <= :cap"
        ),
        {"amt": amount, "u": user_id, "d": day, "cap": cap},
    )
    db.commit()
    bucket = "daily" if result.rowcount == 1 else ""
    if not bucket:
        # 日额度不足 → 尝试奖励池（永久余额，整笔预留）
        bonus_result = db.execute(
            text(
                "UPDATE users SET bonus_tokens = bonus_tokens - :amt "
                "WHERE id = :u AND bonus_tokens >= :amt"
            ),
            {"amt": amount, "u": user_id},
        )
        db.commit()
        if bonus_result.rowcount == 1:
            bucket = "bonus"
            db.execute(
                text(
                    "UPDATE user_usage SET bonus_tokens = bonus_tokens + :amt, requests = requests + 1 "
                    "WHERE user_id = :u AND day = :d"
                ),
                {"amt": amount, "u": user_id, "d": day},
            )
            db.commit()
    used = db.execute(
        text("SELECT tokens FROM user_usage WHERE user_id = :u AND day = :d"),
        {"u": user_id, "d": day},
    ).scalar()
    return bool(bucket), int(used or 0), bucket


def reconcile_tokens(user_id: int, day: str, reserved: int, actual: int, bucket: str = "daily") -> None:
    """请求结束后结转：把预留值替换为实际用量（退回原扣费桶）。

    使用独立会话执行：流式响应的收尾（含客户端断开）可能发生在
    请求级依赖会话关闭之后。
    """
    db = SessionLocal()
    try:
        if bucket == "bonus":
            # 奖励池：退还预留、扣实际；实际超出预留时池余额最多扣到 0
            db.execute(
                text(
                    "UPDATE users SET bonus_tokens = MAX(0, bonus_tokens + :reserved - :actual) "
                    "WHERE id = :u"
                ),
                {"reserved": reserved, "actual": actual, "u": user_id},
            )
            db.execute(
                text(
                    "UPDATE user_usage SET bonus_tokens = MAX(0, bonus_tokens - :reserved + :actual) "
                    "WHERE user_id = :u AND day = :d"
                ),
                {"reserved": reserved, "actual": actual, "u": user_id, "d": day},
            )
        else:
            db.execute(
                text(
                    "UPDATE user_usage SET tokens = tokens - :reserved + :actual "
                    "WHERE user_id = :u AND day = :d"
                ),
                {"reserved": reserved, "actual": actual, "u": user_id, "d": day},
            )
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def fallback_actual_tokens(data: dict, est_input: int) -> int:
    """非流式响应缺少 usage 时的兜底估算。"""
    try:
        message = (data.get("choices") or [{}])[0].get("message") or {}
        content = message.get("content") or ""
        tool_calls = message.get("tool_calls") or []
        extra = sum(len(json.dumps(tc, ensure_ascii=False)) for tc in tool_calls)
        return est_input + (len(str(content)) + extra + 1) // 2
    except Exception:
        return est_input


# ── 按功能来源的用量明细（仅统计展示，不参与配额准入守卫）──


def reserve_source_tokens(db: Session, user_id: int, source: str, amount: int, day: str | None = None) -> None:
    """准入成功后按来源预留明细，记账节奏与 reserve_tokens 保持一致。"""
    day = day or today_str()
    db.execute(
        text(
            "INSERT OR IGNORE INTO user_usage_source (user_id, day, source, tokens, requests) "
            "VALUES (:u, :d, :s, 0, 0)"
        ),
        {"u": user_id, "d": day, "s": source},
    )
    db.commit()
    db.execute(
        text(
            "UPDATE user_usage_source SET tokens = tokens + :amt, requests = requests + 1 "
            "WHERE user_id = :u AND day = :d AND source = :s"
        ),
        {"amt": amount, "u": user_id, "d": day, "s": source},
    )
    db.commit()


def reconcile_source_tokens(user_id: int, day: str, source: str, reserved: int, actual: int) -> None:
    """请求结束后把来源明细的预留值结转为实际用量（与 reconcile_tokens 同步调用）。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "UPDATE user_usage_source SET tokens = tokens - :reserved + :actual "
                "WHERE user_id = :u AND day = :d AND source = :s"
            ),
            {"reserved": reserved, "actual": actual, "u": user_id, "d": day, "s": source},
        )
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()
