"""配置：从环境变量 / .env 加载。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")

# 历史上存在过的内置默认密钥：继续视为未配置（防止老部署带着弱密钥跑在生产）
_LEGACY_INSECURE_SECRETS = ("dev-secret-do-not-use-in-prod",)

JWT_SECRET: str = os.environ.get("JWT_SECRET", "")
if not JWT_SECRET or JWT_SECRET in _LEGACY_INSECURE_SECRETS:
    raise RuntimeError(
        "JWT_SECRET 未配置或仍为内置弱密钥，服务拒绝启动。"
        "请在 cloud-backend/.env 中设置随机密钥，生成方式："
        'python -c "import secrets; print(secrets.token_hex(32))"'
    )
JWT_ALGORITHM: str = "HS256"
JWT_EXPIRE_SECONDS: int = int(os.environ.get("JWT_EXPIRE_SECONDS", "604800"))  # 7 天

DATABASE_URL: str = os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'cloud.db'}")

# 每用户每日云端模型 token 配额（/client/models/chat 代理调用按此限额，防止刷爆管理员 API Key 账单）
# 按 UTC 日期重置
DAILY_TOKEN_QUOTA: int = int(os.environ.get("DAILY_TOKEN_QUOTA", "500000"))

HOST: str = os.environ.get("HOST", "0.0.0.0")
PORT: int = int(os.environ.get("PORT", "8000"))

# ── 站内更新安装包 ──
# 管理后台上传的安装包保存目录（不进 git；部署时需可写）
RELEASE_FILES_DIR: Path = Path(os.environ.get("RELEASE_FILES_DIR", BASE_DIR / "uploads" / "releases"))
# 对外访问地址（如 https://agentht.jwdo.top）。为空时按请求的 Host 推算；经过反代时建议显式配置
PUBLIC_BASE_URL: str = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
# 单个安装包大小上限（安装包内置 Chromium，约 350-400 MB）
MAX_RELEASE_UPLOAD_BYTES: int = int(os.environ.get("MAX_RELEASE_UPLOAD_BYTES", str(600 * 1024 * 1024)))

# ── 注册验证码邮件（QQ 邮箱 SMTP）──
# SMTP_USER 为发信邮箱，SMTP_PASSWORD 为邮箱 SMTP 授权码（非登录密码）；
# 两者未配置时注册发码接口返回明确错误，不影响其他功能。
SMTP_HOST: str = os.environ.get("SMTP_HOST", "smtp.qq.com")
SMTP_PORT: int = int(os.environ.get("SMTP_PORT", "465"))
SMTP_USER: str = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD: str = os.environ.get("SMTP_PASSWORD", "")
SMTP_SENDER_NAME: str = os.environ.get("SMTP_SENDER_NAME", "AutoResume")

# ── 反向代理与真实客户端 IP ──
# 部署在 Nginx 等反代之后时必须为 1（默认），从 X-Forwarded-For / X-Real-IP 取真实公网 IP，
# 否则所有请求的 client.host 都是 127.0.0.1，验证码按 IP 的每日限频会变成全站共享 20 次。
# 仅在直连暴露、前面没有任何代理时才设为 0（此时忽略转发头，防止客户端伪造）。
TRUST_PROXY: bool = os.environ.get("TRUST_PROXY", "1").strip().lower() not in ("0", "false", "no")
