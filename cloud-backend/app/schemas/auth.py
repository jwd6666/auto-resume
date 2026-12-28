"""Pydantic 请求/响应模型。"""
from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    account: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    # 客户端告知用户同意的协议版本（用于留痕；为空表示旧版客户端未确认）
    consent_version: str | None = Field(default=None, max_length=32)


class UserOut(BaseModel):
    id: int
    account: str
    nickname: str
    role: str
    status: str
    ban_reason: str | None = None
    # 个人每日 token 额度覆盖（None=跟随整体默认额度）
    daily_token_quota: int | None = None
    # 奖励额度池（永久余额）
    bonus_tokens: int = 0
    invite_code: str | None = None
    invited_by: int | None = None
    register_source: str = "admin"
    created_at: dt.datetime
    last_login_at: dt.datetime | None = None
    last_heartbeat_at: dt.datetime | None = None
    # 设备绑定信息（管理后台展示/解绑用）
    device_name: str = ""
    device_bound_at: dt.datetime | None = None
    # 协议同意留痕（管理后台可查）
    consent_version: str | None = None
    consent_at: dt.datetime | None = None


class SendCodeRequest(BaseModel):
    email: str = Field(min_length=8, max_length=64)


class ForgotCodeRequest(BaseModel):
    """忘记密码：向已注册的 QQ 邮箱发送重置验证码。"""

    email: str = Field(min_length=8, max_length=64)


class ResetPasswordRequest(BaseModel):
    """忘记密码：用邮箱验证码重置密码。"""

    email: str = Field(min_length=8, max_length=64)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    new_password: str = Field(min_length=6, max_length=128)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=8, max_length=64)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    password: str = Field(min_length=6, max_length=128)
    invite_code: str | None = Field(default=None, max_length=16)
    consent_version: str | None = Field(default=None, max_length=32)


class GrowthSettingsRequest(BaseModel):
    """增长体系配置：全部可选，只更新传入的字段。"""

    register_enabled: bool | None = None
    register_gift_enabled: bool | None = None
    checkin_enabled: bool | None = None
    invite_enabled: bool | None = None
    # 客户端功能开关：侧边栏「模型管理」菜单是否显示
    model_menu_enabled: bool | None = None
    register_gift_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000)
    new_user_daily_quota: int | None = Field(default=None, ge=1, le=1_000_000_000)
    checkin_reward: int | None = Field(default=None, ge=0, le=1_000_000_000)
    checkin_streak_bonus: int | None = Field(default=None, ge=0, le=1_000_000_000)
    checkin_streak_cycle: int | None = Field(default=None, ge=1, le=365)
    invite_reward_inviter: int | None = Field(default=None, ge=0, le=1_000_000_000)
    invite_reward_invitee: int | None = Field(default=None, ge=0, le=1_000_000_000)
    invite_daily_cap: int | None = Field(default=None, ge=0, le=10000)


class BonusUpdateRequest(BaseModel):
    """管理员调整用户奖励池：delta 可正可负，调整后余额不低于 0。"""

    delta: int = Field(ge=-1_000_000_000, le=1_000_000_000)


class LoginResponse(BaseModel):
    token: str
    user: UserOut
    # 功能开关（客户端据此渲染菜单入口，如 model_menu_enabled）
    flags: dict[str, bool] = Field(default_factory=dict)


class HeartbeatResponse(BaseModel):
    ok: bool
    status: str
    ban_reason: str | None = None
    # 每次心跳下发最新功能开关，后台改开关后客户端 1 分钟内生效
    flags: dict[str, bool] = Field(default_factory=dict)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class CreateUserRequest(BaseModel):
    account: str = Field(min_length=3, max_length=64)
    password: str = Field(default="123456", min_length=1, max_length=128)
    nickname: str = ""


class UpdateUserRequest(BaseModel):
    nickname: str | None = None
    password: str | None = Field(default=None, min_length=1, max_length=128)


class BanRequest(BaseModel):
    reason: str = ""


class QuotaUpdateRequest(BaseModel):
    """token 日额度调整；daily_token_quota=null 表示清除、回退整体默认。"""

    daily_token_quota: int | None = Field(default=None, ge=1, le=10_000_000_000)


class ReleaseOut(BaseModel):
    id: int
    version: str
    notes: str
    download_url: str
    # 站内安装包：文件名、字节数、可下载的绝对地址（未上传安装包时三者分别为 None/0/None）
    file_name: str | None = None
    file_size: int = 0
    in_app_url: str | None = None
    force: bool
    published: bool
    created_at: dt.datetime
    published_at: dt.datetime | None = None


class ReleaseCreateRequest(BaseModel):
    version: str = Field(min_length=1, max_length=32, pattern=r"^\d+(\.\d+){0,3}(-[\w.]+)?$")
    notes: str = ""
    # 可为空：后台直接上传安装包时不需要外链
    download_url: str = Field(default="", max_length=1024)
    force: bool = False


class ReleaseUpdateRequest(BaseModel):
    notes: str | None = None
    download_url: str | None = Field(default=None, max_length=1024)
    force: bool | None = None


class PublishRequest(BaseModel):
    published: bool = True


class ModelTemplateOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    id: int
    display_name: str
    api_format: str
    base_url: str
    full_url: bool
    model_id: str
    multimodal: bool
    model_series: str
    api_key_set: bool = False
    context_input: int
    context_output: int
    tool_call_rounds: int
    published: bool
    sort_order: int
    created_at: dt.datetime
    updated_at: dt.datetime | None = None


class ModelTemplateClientOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    id: int
    display_name: str
    api_format: str
    full_url: bool
    model_id: str
    multimodal: bool
    model_series: str
    context_input: int
    context_output: int
    tool_call_rounds: int
    sort_order: int


class ModelTemplateCreate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    display_name: str = Field(min_length=1, max_length=128)
    api_format: str = Field(default="openai", max_length=32)
    base_url: str = Field(min_length=1, max_length=512)
    full_url: bool = False
    model_id: str = Field(min_length=1, max_length=256)
    multimodal: bool = False
    model_series: str = Field(default="", max_length=64)
    api_key: str = Field(default="", max_length=512)
    context_input: int = 128000
    context_output: int = 4096
    tool_call_rounds: int = 3
    published: bool = False
    sort_order: int = 0


class ModelTemplateUpdate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    display_name: str | None = Field(default=None, max_length=128)
    api_format: str | None = Field(default=None, max_length=32)
    base_url: str | None = Field(default=None, max_length=512)
    full_url: bool | None = None
    model_id: str | None = Field(default=None, max_length=256)
    multimodal: bool | None = None
    model_series: str | None = Field(default=None, max_length=64)
    api_key: str | None = Field(default=None, max_length=512)
    context_input: int | None = None
    context_output: int | None = None
    tool_call_rounds: int | None = None
    published: bool | None = None
    sort_order: int | None = None
