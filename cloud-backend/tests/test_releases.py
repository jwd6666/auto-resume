"""云端版本管理（安装包上传 / 公开下载 / 客户端最新版本）测试。

运行：cloud-backend/.venv/Scripts/python.exe tests/test_releases.py
（没有独立 venv 时可用 backend/.venv 的 python）
不依赖 pytest；使用临时 SQLite + 临时上传目录，不碰真实 cloud.db / uploads。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="ar-cloud-test-")
os.environ["JWT_SECRET"] = "test-secret-for-unit-tests-only"
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}/cloud.db"
os.environ["RELEASE_FILES_DIR"] = f"{_TMP}/uploads"
os.environ["PUBLIC_BASE_URL"] = "https://agentht.jwdo.top"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.security import create_token, hash_password  # noqa: E402
from app.db.database import SessionLocal, init_db  # noqa: E402
from app.db.models import User  # noqa: E402
from app.main import app  # noqa: E402

FAKE_EXE = b"MZ" + b"\x00" * 2048  # 只校验 MZ 头，不要求真实 PE

ADMIN = {"account": "admin-test", "password_hash": hash_password("x"), "role": "admin", "status": "active"}
USER = {"account": "user-test", "password_hash": hash_password("x"), "role": "user", "status": "active", "session_id": "sid-1"}


def _setup_db():
    init_db()
    with SessionLocal() as db:
        if not db.query(User).filter(User.account == "admin-test").first():
            db.add(User(**ADMIN))
            db.add(User(**USER))
            db.commit()
        admin = db.query(User).filter(User.account == "admin-test").first()
        user = db.query(User).filter(User.account == "user-test").first()
        return create_token(admin.id, "admin"), create_token(user.id, "user", "sid-1")


ADMIN_TOKEN, USER_TOKEN = _setup_db()
H = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
UH = {"Authorization": f"Bearer {USER_TOKEN}"}


def test_upload_create_and_download():
    with TestClient(app) as c:
        # 一步创建 + 上传
        r = c.post(
            "/admin/releases/upload",
            headers=H,
            data={"version": "0.2.4", "notes": "新增站内更新", "force": "false", "download_url": ""},
            files={"file": ("BOSS自动招呼助手-Setup-0.2.4.exe", FAKE_EXE, "application/octet-stream")},
        )
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["version"] == "0.2.4" and out["published"] is False
        assert out["file_size"] == len(FAKE_EXE) and out["file_name"] == "0.2.4.exe"
        assert out["in_app_url"] == "https://agentht.jwdo.top/releases/download/" + str(out["id"])
        assert (Path(os.environ["RELEASE_FILES_DIR"]) / "0.2.4.exe").read_bytes() == FAKE_EXE

        rid = out["id"]
        # 公开下载：无需登录，字节数一致，附件名带版本
        d = c.get(f"/releases/download/{rid}")
        assert d.status_code == 200 and d.content == FAKE_EXE
        assert "0.2.4" in d.headers["content-disposition"]
        assert c.head(f"/releases/download/{rid}").status_code == 200

        # 未登录不能下载？—— 安装包公开，无 token 也 200（上面已验证）；但不存在的版本 404
        assert c.get("/releases/download/99999").status_code == 404

        # 草稿状态：客户端拉不到
        assert c.get("/client/latest-release", headers=UH).json() is None

        # 发布后：客户端拿到 in_app_url + file_size
        r = c.post(f"/admin/releases/{rid}/publish", headers=H, json={"published": True})
        assert r.status_code == 200, r.text
        latest = c.get("/client/latest-release", headers=UH).json()
        assert latest["id"] == rid and latest["in_app_url"].endswith(f"/releases/download/{rid}")
        assert latest["file_size"] == len(FAKE_EXE)

        # 列表接口同样带 in_app_url
        items = c.get("/admin/releases", headers=H).json()["items"]
        assert items[0]["file_name"] == "0.2.4.exe"

        # 替换安装包
        bigger = b"MZ" + b"\x01" * 4096
        r = c.post(f"/admin/releases/{rid}/file", headers=H, files={"file": ("x.exe", bigger, "application/octet-stream")})
        assert r.status_code == 200 and r.json()["file_size"] == len(bigger)
        assert c.get(f"/releases/download/{rid}").content == bigger

        # 删除安装包：file_name 置空、文件消失、下载 404（无外链时）
        r = c.request("DELETE", f"/admin/releases/{rid}/file", headers=H)
        assert r.status_code == 200 and r.json()["file_name"] is None
        assert not (Path(os.environ["RELEASE_FILES_DIR"]) / "0.2.4.exe").exists()
        assert c.get(f"/releases/download/{rid}").status_code == 404
        # 已发布但没安装包也没外链 → latest 仍返回但 in_app_url 为空
        latest = c.get("/client/latest-release", headers=UH).json()
        assert latest["id"] == rid and latest["in_app_url"] is None and latest["file_size"] == 0
        return rid


def test_upload_validation_and_fallback(rid):
    with TestClient(app) as c:
        # 非 .exe 拒绝
        r = c.post("/admin/releases/upload", headers=H, data={"version": "0.2.5"}, files={"file": ("a.zip", FAKE_EXE, "application/zip")})
        assert r.status_code == 400 and ".exe" in r.json()["detail"]
        # 不是 MZ 头拒绝
        r = c.post("/admin/releases/upload", headers=H, data={"version": "0.2.5"}, files={"file": ("a.exe", b"notpe" * 10, "application/octet-stream")})
        assert r.status_code == 400
        # 版本号带非法字符拒绝（防路径穿越）
        r = c.post("/admin/releases/upload", headers=H, data={"version": "../evil"}, files={"file": ("a.exe", FAKE_EXE, "application/octet-stream")})
        assert r.status_code in (400, 422)
        # 重复版本号拒绝
        r = c.post("/admin/releases/upload", headers=H, data={"version": "0.2.4"}, files={"file": ("a.exe", FAKE_EXE, "application/octet-stream")})
        assert r.status_code == 400 and "已存在" in r.json()["detail"]
        # 普通用户不能上传
        r = c.post("/admin/releases/upload", headers=UH, data={"version": "0.2.6"}, files={"file": ("a.exe", FAKE_EXE, "application/octet-stream")})
        assert r.status_code == 403

        # 没有安装包但有外链：下载接口 302 跳转外链；客户端 latest 返回 download_url
        r = c.post("/admin/releases", headers=H, json={"version": "0.2.6", "download_url": "https://example.com/setup.exe", "notes": ""})
        assert r.status_code == 200
        ext_id = r.json()["id"]
        c.post(f"/admin/releases/{ext_id}/publish", headers=H, json={"published": True})
        red = c.get(f"/releases/download/{ext_id}", follow_redirects=False)
        assert red.status_code == 302 and red.headers["location"] == "https://example.com/setup.exe"
        latest = c.get("/client/latest-release", headers=UH).json()
        assert latest["version"] == "0.2.6" and latest["in_app_url"] is None and latest["download_url"] == "https://example.com/setup.exe"

        # 既没安装包也没外链 → 不能发布
        r = c.post("/admin/releases", headers=H, json={"version": "0.0.1", "download_url": ""})
        assert r.status_code == 200
        r = c.post(f"/admin/releases/{r.json()['id']}/publish", headers=H, json={"published": True})
        assert r.status_code == 400 and "无法发布" in r.json()["detail"]

        # 删除版本同时删除安装包文件：先给 0.2.4 重新上传，再删版本
        c.post(f"/admin/releases/{rid}/file", headers=H, files={"file": ("a.exe", FAKE_EXE, "application/octet-stream")})
        assert (Path(os.environ["RELEASE_FILES_DIR"]) / "0.2.4.exe").exists()
        r = c.request("DELETE", f"/admin/releases/{rid}", headers=H)
        assert r.status_code == 200
        assert not (Path(os.environ["RELEASE_FILES_DIR"]) / "0.2.4.exe").exists()


def test_migration_adds_columns_to_existing_table():
    """老库：releases 表没有 file_name/file_size，init_db 应自动补列。"""
    from sqlalchemy import text
    from app.db.database import engine
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE releases DROP COLUMN file_name"))
        conn.execute(text("ALTER TABLE releases DROP COLUMN file_size"))
    init_db()
    from sqlalchemy import inspect
    cols = {c["name"] for c in inspect(engine).get_columns("releases")}
    assert {"file_name", "file_size"} <= cols, cols


if __name__ == "__main__":
    rid = test_upload_create_and_download()
    test_upload_validation_and_fallback(rid)
    test_migration_adds_columns_to_existing_table()
    print("3/3 passed (upload/download/latest/validation/migration)")
    print("tmp:", _TMP)
