"""ORM 模型：User。"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    nickname: Mapped[str] = mapped_column(String(64), default="")
    # user / admin
    role: Mapped[str] = mapped_column(String(16), default="user")
    # active / banned
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    ban_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 个人每日 token 额度覆盖（NULL=跟随整体默认额度）
    daily_token_quota: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 奖励额度池（永久余额，跨日不清零）：签到/邀请/注册赠送/管理员调整；日额度用完后扣这里
    bonus_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # 专属邀请码（注册时生成；老账号首次访问邀请页时补生成）
    invite_code: Mapped[str | None] = mapped_column(String(16), unique=True, nullable=True, index=True)
    # 邀请人用户 id（注册时填写邀请码）
    invited_by: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # 注册来源：admin 管理员开通 / self 自助注册
    register_source: Mapped[str] = mapped_column(String(16), default="admin")
    # 单设备绑定：首次登录设备的指纹（sha256 前 40 位），NULL=尚未绑定
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    device_name: Mapped[str] = mapped_column(String(128), default="")
    device_bound_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # 当前有效会话 id（写入 JWT 的 sid）；换设备登录时刷新，旧 token 立即作废
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 协议同意留痕：最近一次同意的文档版本与时间
    consent_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    consent_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    last_login_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_heartbeat_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class ModelTemplate(Base):
    """管理员预定义的模型模板，用户客户端可拉取并一键导入。"""

    __tablename__ = "model_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    display_name: Mapped[str] = mapped_column(String(128))
    api_format: Mapped[str] = mapped_column(String(32), default="openai")
    base_url: Mapped[str] = mapped_column(String(512))
    full_url: Mapped[bool] = mapped_column(Boolean, default=False)
    model_id: Mapped[str] = mapped_column(String(256))
    multimodal: Mapped[bool] = mapped_column(Boolean, default=False)
    model_series: Mapped[str] = mapped_column(String(64), default="")
    api_key: Mapped[str] = mapped_column(String(512), default="")
    context_input: Mapped[int] = mapped_column(Integer, default=128000)
    context_output: Mapped[int] = mapped_column(Integer, default=4096)
    tool_call_rounds: Mapped[int] = mapped_column(Integer, default=3)
    published: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class Release(Base):
    """客户端版本：可直接上传安装包（站内更新，客户端静默安装），也可只填外链（官网/网盘）。"""

    __tablename__ = "releases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    # 外部下载链接；上传了安装包时可为空字符串
    download_url: Mapped[str] = mapped_column(String(1024), default="")
    # 站内安装包：文件名（保存在 RELEASE_FILES_DIR）与字节数；为空表示未上传
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    # 强制更新：客户端横幅不可关闭
    force: Mapped[bool] = mapped_column(Boolean, default=False)
    published: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    published_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class SystemSetting(Base):
    """系统级键值配置（如整体默认日额度），管理后台可改、重启不丢。"""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class UserUsage(Base):
    """每用户每日云端模型 token 用量（配额记账，按北京时间日重置）。

    tokens 为「预留 + 结转」后的累计值：请求准入前预留 输入估算+max_tokens，
    请求结束后按服务商 usage 或估算结转为实际用量；上游报错全额退还。
    tokens 只统计每日基础额度的消耗；bonus_tokens 统计当日从奖励池扣掉的部分。
    """

    __tablename__ = "user_usage"
    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_user_usage_user_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)  # 北京时间日期 "YYYY-MM-DD"
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    # 当日从奖励池消耗的 tokens（预留+结转节奏与 tokens 一致，仅统计展示）
    bonus_tokens: Mapped[int] = mapped_column(Integer, default=0)


class UserUsageSource(Base):
    """每用户每日按功能来源（打招呼/对话/简历生成等）的用量明细。

    仅用于客户端「额度用量」统计展示，不参与配额准入守卫；
    记账节奏与 user_usage 一致：准入时预留、结束后按实际用量结转。
    """

    __tablename__ = "user_usage_source"
    __table_args__ = (
        UniqueConstraint("user_id", "day", "source", name="uq_user_usage_source"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)  # 北京时间日期 "YYYY-MM-DD"
    # greeting 打招呼 / chat 简历对话 / copy AI话术 / interview 模拟面试 / resume 简历解析生成 / test 模型测试 / other
    source: Mapped[str] = mapped_column(String(32), default="other")
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    requests: Mapped[int] = mapped_column(Integer, default=0)


class EmailCode(Base):
    """邮箱注册验证码：只存哈希，5 分钟有效，错 5 次作废；发新码时旧码删除。"""

    __tablename__ = "email_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(128), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(16), default="register")
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class CheckIn(Base):
    """每日签到记录（北京时间日历日，一人一天一条）。"""

    __tablename__ = "check_ins"
    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_checkin_user_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    # 本次签到后的连续天数
    streak: Mapped[int] = mapped_column(Integer, default=1)
    # 本次实际到账奖励（含连签加成）
    reward: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class InviteLog(Base):
    """邀请注册流水：即使不计奖也记录关系；device_id 用于同设备防薅。"""

    __tablename__ = "invite_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    inviter_id: Mapped[int] = mapped_column(Integer, index=True)
    invitee_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    # 被邀人注册时的设备指纹（空=未携带，无法参与同设备去重）
    device_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    inviter_reward: Mapped[int] = mapped_column(Integer, default=0)
    invitee_reward: Mapped[int] = mapped_column(Integer, default=0)
    # 不计奖原因（同设备已计奖 / 邀请人当日超限 / 自邀）
    note: Mapped[str] = mapped_column(String(128), default="")
    day: Mapped[str] = mapped_column(String(10), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
