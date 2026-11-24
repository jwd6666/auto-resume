"""SQLAlchemy engine / session。"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from ..core.config import DATABASE_URL

# SQLite 需要关闭同线程检查（FastAPI 多协程/线程访问）
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    from . import models  # noqa: F401 确保模型注册
    Base.metadata.create_all(bind=engine)
    _migrate_add_columns()


def _migrate_add_columns() -> None:
    """轻量迁移：SQLite 下 create_all 不会给已有表补列，这里手动补齐。"""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    if "users" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("users")}
        if "daily_token_quota" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN daily_token_quota INTEGER"))
        # 单设备 / 单会话约束所需字段
        new_cols = {
            "device_id": "VARCHAR(64)",
            "device_name": "VARCHAR(128) DEFAULT ''",
            "device_bound_at": "DATETIME",
            "session_id": "VARCHAR(64)",
            "consent_version": "VARCHAR(32)",
            "consent_at": "DATETIME",
        }
        for name, ddl in new_cols.items():
            if name not in cols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {ddl}"))
        with engine.begin() as conn:
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_users_device_id ON users (device_id)")
            )
