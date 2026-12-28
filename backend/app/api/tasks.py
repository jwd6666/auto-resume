"""任务 REST 路由。"""
from __future__ import annotations

import time
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..core.config import GREET_IMAGES_DIR
from ..core.logger import get_logger
from ..schemas.task import TaskCreate
from ..services import storage
from ..services.task_manager import manager

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

# 打招呼固定图片：允许的 mime → 扩展名；文件名后缀做兼容兑底
_GREET_IMAGE_MIME_EXT = {
    "image/jpeg": "jpg", "image/png": "png", "image/gif": "gif",
    "image/webp": "webp", "image/bmp": "bmp",
}
_GREET_IMAGE_EXT_ALLOWED = {"jpg", "jpeg", "png", "gif", "webp", "bmp"}


@router.get("")
async def list_tasks() -> dict:
    return {"items": manager.list()}


@router.post("")
async def create_task(payload: TaskCreate) -> dict:
    info = await manager.create(payload)
    return info.model_dump()


@router.post("/upload-greet-image")
async def upload_greet_image(file: UploadFile = File(...)) -> dict:
    """上传打招呼固定图片：AI 招呼语发送成功后由自动化追加发送给对方。

    保存到安装目录 data/greet_images，返回文件名；任务配置只存文件名。
    """
    content = await file.read()
    if not content:
        raise HTTPException(400, "图片文件为空")
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(400, "图片超过 10MB 限制")

    ext = _GREET_IMAGE_MIME_EXT.get((file.content_type or "").lower())
    if not ext:
        # 兑底按文件名后缀判断（部分运行环境对 content_type 判定不一致）
        name_ext = Path(file.filename or "").suffix.lstrip(".").lower()
        if name_ext in _GREET_IMAGE_EXT_ALLOWED:
            ext = "jpg" if name_ext == "jpeg" else name_ext
        else:
            raise HTTPException(400, "仅支持 jpg / png / gif / webp / bmp 格式图片")

    GREET_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    img_file = GREET_IMAGES_DIR / f"greet_{int(time.time() * 1000)}.{ext}"
    img_file.write_bytes(content)
    return {"filename": img_file.name}


@router.get("/greet-image/{filename}")
def get_greet_image(filename: str):
    """输出打招呼图片，供前端 <img> 预览（无法携带请求头，令牌走 ?token= 查询参数）。"""
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(400, "Invalid filename")
    p = GREET_IMAGES_DIR / filename
    if not p.is_file():
        raise HTTPException(404, "Image not found")
    return FileResponse(p)


@router.get("/greeted-recent")
async def greeted_recent(days: int = 3) -> dict:
    return {"items": storage.list_greeted_recent(days)}


class BatchDeleteGreetedRequest(BaseModel):
    ids: List[int]


@router.post("/greeted-batch-delete")
async def batch_delete_greeted(req: BatchDeleteGreetedRequest) -> dict:
    deleted = storage.batch_delete_greeted(req.ids)
    return {"ok": True, "deleted": deleted}


@router.put("/{task_id}")
async def update_task(task_id: str, payload: TaskCreate) -> dict:
    """编辑任务：覆盖 sub_tasks/招呼语/间隔/上限/延迟等；运行中会先自动停止。"""
    try:
        info = await manager.update(task_id, payload)
        return info.model_dump()
    except KeyError:
        raise HTTPException(404, "task not found")


@router.get("/{task_id}")
async def get_task(task_id: str) -> dict:
    rt = manager.get(task_id)
    if not rt: raise HTTPException(404, "task not found")
    return rt.to_dict()


@router.delete("/{task_id}")
async def delete_task(task_id: str) -> dict:
    await manager.remove(task_id)
    return {"ok": True}


@router.post("/{task_id}/start")
async def start_task(task_id: str, platform: Optional[str] = None) -> dict:
    try:
        return await manager.start(task_id, only_platform=platform)
    except KeyError:
        raise HTTPException(404, "task not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/{task_id}/login")
@router.post("/{task_id}/start-login")
async def login_task(task_id: str, platform: Optional[str] = None) -> dict:
    """仅打开浏览器登录指定平台（默认计划首个平台），登录后关闭浏览器并保存 cookie。"""
    try:
        return await manager.start_login(task_id, platform=platform)
    except KeyError:
        raise HTTPException(404, "task not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/{task_id}/pause")
async def pause_task(task_id: str) -> dict:
    await manager.pause(task_id); return {"ok": True}


@router.post("/{task_id}/resume")
async def resume_task(task_id: str) -> dict:
    await manager.resume(task_id); return {"ok": True}


@router.post("/{task_id}/stop")
async def stop_task(task_id: str) -> dict:
    await manager.stop(task_id); return {"ok": True}


@router.post("/{task_id}/stop-platform/{platform}")
async def stop_task_platform(task_id: str, platform: str) -> dict:
    try:
        await manager.stop_platform(task_id, platform)
    except KeyError:
        raise HTTPException(404, "task not found")
    return {"ok": True}


@router.get("/{task_id}/logs")
async def task_logs(task_id: str, n: int = 200) -> dict:
    return {"items": get_logger(task_id).tail(n)}


@router.get("/{task_id}/greeted")
async def task_greeted(task_id: str, limit: int = 100) -> dict:
    keys = manager.get_run_keys(task_id)
    if len(keys) > 1:
        return {"items": storage.list_greeted_today_multi(keys, limit)}
    return {"items": storage.list_greeted_today(task_id, limit)}


@router.get("/{task_id}/resumes")
async def get_task_resumes(task_id: str, platform: Optional[str] = None) -> dict:
    """读取该平台账号的简历缓存（不触发抓取）。"""
    from ..services import resume_catalog
    from ..services.platforms.base import platform_profile_key
    from ..services.platforms.registry import normalize_platform

    rt = manager.get(task_id)
    if not rt:
        raise HTTPException(404, "task not found")
    p = normalize_platform(platform or rt.info.platform)
    return resume_catalog.load_cache(p, platform_profile_key(p))


@router.post("/{task_id}/resumes/refresh")
async def refresh_task_resumes(task_id: str, platform: Optional[str] = None) -> dict:
    """抓取该平台账号下的简历列表（优先借用平台正在运行的浏览器）。"""
    from ..services import resume_catalog

    try:
        return await manager.fetch_resumes(task_id, platform=platform)
    except KeyError:
        raise HTTPException(404, "task not found")
    except resume_catalog.ProfileBusy as e:
        raise HTTPException(409, str(e))


@router.post("/{task_id}/reset-ai-judged")
async def reset_ai_judged(task_id: str) -> dict:
    """清除该任务（或计划下所有平台）今日所有 AI 判断缓存。"""
    deleted = sum(storage.reset_ai_judged(k) for k in manager.get_run_keys(task_id))
    return {"ok": True, "deleted": deleted}


@router.websocket("/ws/{task_id}")
async def task_ws(ws: WebSocket, task_id: str) -> None:
    await ws.accept()
    if not manager.get(task_id):
        await ws.send_json({"type": "error", "msg": "task not found"})
        await ws.close(); return
    manager.subscribe(task_id, ws)
    try:
        await ws.send_json({"type": "snapshot", "task_id": task_id, "info": manager.get(task_id).to_dict(), "logs": get_logger(task_id).tail(200)})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        manager.unsubscribe(task_id, ws)
