"""版本管理 API（管理员）+ 客户端最新版本查询（需登录）+ 安装包上传/下载。

站内更新链路：
  管理员在 /admin 上传 Setup.exe → 保存在 RELEASE_FILES_DIR → /client/latest-release 返回 in_app_url
  → 桌面端从 in_app_url 下载安装包 → 静默安装 → 自动重启。
  没上传安装包的版本仍可用 download_url 外链（客户端跳浏览器下载）。
"""
from __future__ import annotations

import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..core.config import MAX_RELEASE_UPLOAD_BYTES, PUBLIC_BASE_URL, RELEASE_FILES_DIR
from ..core.deps import get_admin_user, get_current_user, get_db, utcnow
from ..db.models import Release, User
from ..schemas.auth import (
    PublishRequest,
    ReleaseCreateRequest,
    ReleaseOut,
    ReleaseUpdateRequest,
)

admin_router = APIRouter(prefix="/admin/releases", tags=["admin"], dependencies=[Depends(get_admin_user)])
client_router = APIRouter(prefix="/client", tags=["client"])
# 安装包下载不需要登录：安装器本身不含账号数据，客户端主进程直接下载也带不了 token
public_router = APIRouter(prefix="/releases", tags=["releases-public"])

# 文件名只用安全字符：版本号 + 固定后缀，杜绝路径穿越
_SAFE_VERSION = re.compile(r"^[0-9A-Za-z.\-]{1,32}$")


def _compare_versions(a: str, b: str) -> int:
    """语义化版本比较：a>b 返回 1，a<b 返回 -1，相等返回 0。"""
    def norm(v: str) -> list[int]:
        core = v.split("-")[0]
        return [int(x) for x in core.split(".")]

    na, nb = norm(a), norm(b)
    length = max(len(na), len(nb))
    na += [0] * (length - len(na))
    nb += [0] * (length - len(nb))
    for x, y in zip(na, nb):
        if x != y:
            return 1 if x > y else -1
    return 0


def _public_base(request: Request | None) -> str:
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    if request is None:
        return ""
    return str(request.base_url).rstrip("/")


def _file_path(release: Release):
    if not release.file_name:
        return None
    return RELEASE_FILES_DIR / release.file_name


def _to_out(r: Release, request: Request | None = None) -> ReleaseOut:
    out = ReleaseOut.model_validate(r, from_attributes=True)
    if r.file_name and _file_path(r) and _file_path(r).is_file():
        out.in_app_url = f"{_public_base(request)}/releases/download/{r.id}"
        # 老客户端（<0.2.4）只认 download_url：没有外链时把公开下载地址填进去，老版本也能在浏览器里下载到安装包
        if not out.download_url:
            out.download_url = out.in_app_url
    else:
        out.file_name = None
        out.file_size = 0
    return out


@admin_router.get("", response_model=dict)
def list_releases(db: Session = Depends(get_db), request: Request = None):
    items = db.query(Release).order_by(Release.id.desc()).all()
    return {"items": [_to_out(r, request) for r in items]}


@admin_router.post("", response_model=ReleaseOut)
def create_release(body: ReleaseCreateRequest, db: Session = Depends(get_db), request: Request = None):
    if db.query(Release).filter(Release.version == body.version).first():
        raise HTTPException(status_code=400, detail="该版本号已存在")
    release = Release(
        version=body.version,
        notes=body.notes,
        download_url=body.download_url.strip(),
        force=body.force,
        published=False,
    )
    db.add(release)
    db.commit()
    db.refresh(release)
    return _to_out(release, request)


@admin_router.put("/{release_id}", response_model=ReleaseOut)
def update_release(release_id: int, body: ReleaseUpdateRequest, db: Session = Depends(get_db), request: Request = None):
    release = db.get(Release, release_id)
    if release is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    if body.notes is not None:
        release.notes = body.notes
    if body.download_url is not None:
        release.download_url = body.download_url.strip()
    if body.force is not None:
        release.force = body.force
    db.commit()
    db.refresh(release)
    return _to_out(release, request)


async def _save_upload(file: UploadFile, dest_dir, stem: str) -> tuple[str, int]:
    """流式保存上传文件到 dest_dir/stem.exe；校验后缀与大小，返回 (文件名, 字节数)。"""
    original = (file.filename or "").strip()
    if not original.lower().endswith(".exe"):
        raise HTTPException(status_code=400, detail="安装包必须是 .exe 文件（electron-builder 输出的 Setup.exe）")
    dest_dir.mkdir(parents=True, exist_ok=True)
    final_name = f"{stem}.exe"
    part = dest_dir / f"{final_name}.part"
    size = 0
    try:
        with open(part, "wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_RELEASE_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"安装包超过大小上限 {MAX_RELEASE_UPLOAD_BYTES // 1024 // 1024} MB",
                    )
                fh.write(chunk)
        if size <= 0:
            raise HTTPException(status_code=400, detail="上传的文件为空")
        # 不校验 PE 头：electron-builder 的 NSIS 安装包是标准 MZ 开头，这里只做最基本的可执行文件判断
        with open(part, "rb") as fh:
            if fh.read(2) != b"MZ":
                raise HTTPException(status_code=400, detail="文件内容不是 Windows 可执行文件")
        part.replace(dest_dir / final_name)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    return final_name, size


@admin_router.post("/upload", response_model=ReleaseOut)
async def create_release_with_file(
    request: Request,
    version: str = Form(""),
    notes: str = Form(""),
    download_url: str = Form(""),
    force: bool = Form(False),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """一步创建版本并上传安装包（multipart/form-data）。"""
    version = version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="版本号必填")
    if not _SAFE_VERSION.match(version):
        raise HTTPException(status_code=400, detail="版本号只能包含字母、数字、点、横线（如 0.2.4）")
    if db.query(Release).filter(Release.version == version).first():
        raise HTTPException(status_code=400, detail="该版本号已存在")
    file_name, size = await _save_upload(file, RELEASE_FILES_DIR, version)
    release = Release(
        version=version,
        notes=notes,
        download_url=download_url.strip(),
        force=force,
        file_name=file_name,
        file_size=size,
        published=False,
    )
    db.add(release)
    db.commit()
    db.refresh(release)
    return _to_out(release, request)


@admin_router.post("/{release_id}/file", response_model=ReleaseOut)
async def upload_release_file(
    release_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """给已有版本（草稿或已发布）上传/替换安装包。"""
    release = db.get(Release, release_id)
    if release is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    if not _SAFE_VERSION.match(release.version):
        raise HTTPException(status_code=400, detail="该版本号含不支持上传的字符，请新建版本")
    file_name, size = await _save_upload(file, RELEASE_FILES_DIR, release.version)
    old = _file_path(release)
    release.file_name = file_name
    release.file_size = size
    db.commit()
    db.refresh(release)
    if old and old.name != file_name:
        old.unlink(missing_ok=True)
    return _to_out(release, request)


@admin_router.delete("/{release_id}/file", response_model=ReleaseOut)
def delete_release_file(release_id: int, db: Session = Depends(get_db), request: Request = None):
    release = db.get(Release, release_id)
    if release is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    old = _file_path(release)
    release.file_name = None
    release.file_size = 0
    db.commit()
    db.refresh(release)
    if old:
        old.unlink(missing_ok=True)
    return _to_out(release, request)


@admin_router.post("/{release_id}/publish", response_model=ReleaseOut)
def publish_release(release_id: int, body: PublishRequest, db: Session = Depends(get_db), request: Request = None):
    release = db.get(Release, release_id)
    if release is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    if body.published:
        path = _file_path(release)
        if not release.download_url and not (path and path.is_file()):
            raise HTTPException(status_code=400, detail="该版本既没有安装包也没有下载链接，无法发布")
    release.published = body.published
    release.published_at = utcnow() if body.published else None
    db.commit()
    db.refresh(release)
    return _to_out(release, request)


@admin_router.delete("/{release_id}", response_model=dict)
def delete_release(release_id: int, db: Session = Depends(get_db)):
    release = db.get(Release, release_id)
    if release is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    old = _file_path(release)
    db.delete(release)
    db.commit()
    if old:
        old.unlink(missing_ok=True)
    return {"ok": True}


@client_router.get("/latest-release", response_model=ReleaseOut | None)
def latest_release(user: User = Depends(get_current_user), db: Session = Depends(get_db), request: Request = None):
    """客户端拉取最新已发布版本；无已发布版本返回 null。"""
    published = db.query(Release).filter(Release.published).all()
    if not published:
        return None
    latest = published[0]
    for r in published[1:]:
        if _compare_versions(r.version, latest.version) > 0:
            latest = r
    return _to_out(latest, request)


@public_router.get("/download/{release_id}")
def download_release(release_id: int, db: Session = Depends(get_db)):
    """安装包公开下载（桌面端站内更新用）。未上传安装包时跳转到外链。"""
    release = db.get(Release, release_id)
    if release is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    path = _file_path(release)
    if not path or not path.is_file():
        if release.download_url:
            return RedirectResponse(release.download_url, status_code=302)
        raise HTTPException(status_code=404, detail="该版本没有安装包")
    display = f"BOSS自动招呼助手-Setup-{release.version}.exe"
    return FileResponse(
        path,
        media_type="application/vnd.microsoft.portable-executable",
        filename=display,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(display)}"},
    )


@public_router.head("/download/{release_id}")
def head_release(release_id: int, db: Session = Depends(get_db)):
    """HEAD：供客户端探测文件大小。"""
    release = db.get(Release, release_id)
    if release is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    path = _file_path(release)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="该版本没有安装包")
    return FileResponse(path, headers={"Content-Disposition": "attachment"})
