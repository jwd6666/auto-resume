"""注册验证码邮件发送（QQ 邮箱 SMTP，SSL 465）。

SMTP_USER / SMTP_PASSWORD（授权码）在 .env 配置；未配置时 smtp_configured()
返回 False，发码接口给出明确提示，不影响其他功能。
"""
from __future__ import annotations

import smtplib
import ssl
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

from .config import SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_SENDER_NAME, SMTP_USER


def smtp_configured() -> bool:
    return bool(SMTP_USER and SMTP_PASSWORD)


def send_verification_code(to_email: str, code: str, expire_minutes: int = 5, purpose: str = "register") -> None:
    """发送验证码邮件（purpose: register 注册 / reset 重置密码）；失败抛异常由调用方转成 HTTP 错误。"""
    if not smtp_configured():
        raise RuntimeError("邮件服务未配置（SMTP_USER / SMTP_PASSWORD）")

    if purpose == "reset":
        action = "重置 AutoResume 账号密码"
        subject = "重置密码验证码"
    else:
        action = "注册 AutoResume 账号"
        subject = "注册验证码"
    body = (
        f"您正在{action}。\n\n"
        f"验证码：{code}\n\n"
        f"{expire_minutes} 分钟内有效，请勿泄露给他人。\n"
        f"如非本人操作请忽略本邮件。"
    )
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header(f"【AutoResume】{subject}：{code}", "utf-8")
    msg["From"] = formataddr((str(Header(SMTP_SENDER_NAME, "utf-8")), SMTP_USER))
    msg["To"] = to_email

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15, context=context) as server:
        server.login(SMTP_USER, SMTP_PASSWORD)
        server.sendmail(SMTP_USER, [to_email], msg.as_string())