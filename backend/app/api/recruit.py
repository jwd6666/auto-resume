"""BOSS 招聘助手（企业 HR 端）API 路由。

与求职者投递接口（/api/tasks）完全隔离，前缀统一为 /api/recruit。
"""
from __future__ import annotations

import csv
import io
import urllib.parse
import uuid
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from ..core.cloud_auth import STATUS_ACTIVE, cloud_auth
from ..schemas.recruit import (
    MustRule,
    RecruitJobUpsert,
    RecruitTaskCreate,
    RecruitThresholds,
    default_dimensions_for_kind,
)
from ..schemas.task import AIConfig
from ..services.recruiter import boss_hr_pages as pages
from ..services.recruiter import recruit_store as store
from ..services.recruiter import screener
from ..services.recruiter.boss_hr_actions import clear_stop_latch, read_stop_latch
from ..services.recruiter.recruit_manager import recruit_manager

router = APIRouter(prefix="/api/recruit", tags=["recruit"])


def _normalize_job_payload(body: RecruitJobUpsert, job_id: str) -> dict:
    data = body.model_dump(exclude={"id"})
    data["id"] = job_id
    data["dimensions"] = screener.normalize_weights(data.get("dimensions") or [])
    if not data["dimensions"]:
        data["dimensions"] = screener.normalize_weights(default_dimensions_for_kind("general"))
    return data


def _job_brief(j: dict) -> dict:
    return {"id": j.get("id"), "name": j.get("name"), "boss_job_id": j.get("boss_job_id"), "city": j.get("city"), "salary_desc": j.get("salary_desc")}


# ── 总览与常量 ────────────────────────────────────────────────────────────────


@router.get("/overview")
async def overview(job_ref: str = "") -> dict:
    st = store.stats_overview(job_ref)
    return {
        **st,
        "daily_greet_count": store.get_daily_counter("greet"),
        "daily_search_count": store.get_daily_counter("search"),
        "runtime": recruit_manager.current_runtime_status(),
        "login": recruit_manager.login_status(),
    }


@router.get("/constants")
async def constants() -> dict:
    cities = [{"name": k, "code": v} for k, v in pages.CITY_CODES.items()]
    cities.sort(key=lambda c: (0 if c["code"] == "-2" else 1, c["name"]))
    return {
        "cities": cities,
        "degrees": ["不限", "高中", "中专", "大专", "本科", "硕士", "博士"],
        "dimension_presets": {
            k: [d.model_dump() for d in default_dimensions_for_kind(k)]
            for k in ("tech", "ai", "function", "general")
        },
        "must_defaults": MustRule().model_dump(),
        "thresholds_defaults": RecruitThresholds().model_dump(),
        "source_modes": [
            {"value": "recommend", "label": "推荐牛人"},
            {"value": "search", "label": "搜索牛人"},
            {"value": "greeting", "label": "新招呼（主动投递）"},
        ],
    }


@router.get("/models")
async def available_models() -> dict:
    """返回可用于精评的云端/自定义模型与多模态兜底模型，前端无需拼接口。"""
    from ..services.provider_settings import load_settings
    settings = load_settings()
    text_models: list[dict] = []
    vision_models: list[dict] = []
    for tpl in settings.get("cloud_models") or []:
        provider = f"cloud:{tpl.get('id')}"
        label = tpl.get("display_name") or tpl.get("name") or tpl.get("model_id") or provider
        item = {
            "provider": provider,
            "model": str(tpl.get("model_id") or ""),
            "label": f"官方 · {label}" + ("（多模态）" if tpl.get("multimodal") else ""),
            "multimodal": bool(tpl.get("multimodal")),
            "group": "cloud",
        }
        text_models.append(item)
        if item["multimodal"]:
            vision_models.append(item)
    for cm in settings.get("custom_models") or []:
        provider = f"custom:{cm.get('id')}"
        label = cm.get("display_name") or cm.get("model_id") or provider
        item = {
            "provider": provider,
            "model": str(cm.get("model_id") or ""),
            "label": f"自定义 · {label}" + ("（多模态）" if cm.get("multimodal") else ""),
            "multimodal": bool(cm.get("multimodal")),
            "group": "custom",
        }
        text_models.append(item)
        if item["multimodal"]:
            vision_models.append(item)
    return {
        "text_models": text_models,
        "vision_models": vision_models,
        "current_provider": settings.get("provider", ""),
        "cloud_cached_count": len(settings.get("cloud_models") or []),
        "logged_in": cloud_auth.status == STATUS_ACTIVE,
    }


# ── 职位与人才画像 ─────────────────────────────────────────────────────────────


@router.get("/jobs")
async def list_jobs() -> list[dict]:
    return store.list_jobs()


@router.post("/jobs")
async def create_job(body: RecruitJobUpsert) -> dict:
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="职位名称不能为空")
    job_id = body.ensure_local_id()
    if store.get_job(job_id):
        job_id = f"{job_id}_{uuid.uuid4().hex[:4]}"
    store.save_job(_normalize_job_payload(body, job_id))
    return store.get_job(job_id)  # type: ignore[return-value]


@router.put("/jobs/{job_id}")
async def update_job(job_id: str, body: RecruitJobUpsert) -> dict:
    if not store.get_job(job_id):
        raise HTTPException(status_code=404, detail="职位不存在")
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="职位名称不能为空")
    store.save_job(_normalize_job_payload(body, job_id))
    return store.get_job(job_id)  # type: ignore[return-value]


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str) -> dict:
    return {"ok": store.delete_job(job_id)}


@router.post("/jobs/sync")
async def sync_jobs_from_boss() -> dict:
    try:
        res = await recruit_manager.sync_jobs(timeout=95.0)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message") or "同步失败")
    res["jobs"] = store.list_jobs()
    return res


class AIProfileBody(BaseModel):
    jd_text: str = Field(min_length=1)
    job_name: str = ""
    ai_config: Optional[AIConfig] = None


@router.post("/jobs/ai-profile")
async def ai_generate_job_profile(body: AIProfileBody) -> dict:
    if len(body.jd_text.strip()) < 20:
        raise HTTPException(status_code=400, detail="请粘贴完整一点的 JD（至少 20 个字）再生成人才画像")
    try:
        return await screener.generate_job_profile(body.jd_text, body.job_name, body.ai_config)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"AI 人才画像生成失败：{str(e)[:200]}（请确认已登录或已配置可用模型）")


# ── 筛选任务 ──────────────────────────────────────────────────────────────────


class RecruitTaskCreateBody(RecruitTaskCreate):
    auto_start: bool = True
    confirm_auto_greet: bool = False


class TaskStartBody(BaseModel):
    confirm_auto_greet: bool = False


def _with_job_name(t: dict) -> dict:
    job = store.get_job(t.get("job_ref") or "")
    t["job_name"] = (job or {}).get("name") or ""
    return t


@router.get("/tasks")
async def list_tasks() -> list[dict]:
    return [_with_job_name(t) for t in recruit_manager.list_tasks_merged(limit=100)]


@router.post("/tasks")
async def create_and_start_task(body: RecruitTaskCreateBody) -> dict:
    job = store.get_job(body.job_ref)
    if not job:
        raise HTTPException(status_code=400, detail="选择的职位档案不存在，请先创建或同步职位")
    if body.exec_mode == "auto_greet" and cloud_auth.status != STATUS_ACTIVE:
        raise HTTPException(status_code=401, detail="自动打招呼模式需要登录软件账号后使用；未登录时可使用 dry_run 只筛选评分模式")

    task_id = f"ht_{uuid.uuid4().hex[:10]}"
    src_label = {"recommend": "推荐牛人", "search": "搜索牛人", "greeting": "新招呼"}.get(body.source_mode, "筛选")
    name = body.name.strip() or f"{job.get('name', '')} · {src_label}"
    cfg_dict = body.model_dump(exclude={"auto_start", "confirm_auto_greet"})
    store.create_task(task_id, name, body.job_ref, body.source_mode, cfg_dict)

    if body.auto_start:
        try:
            row = await recruit_manager.start_task(task_id, confirm_auto_greet=body.confirm_auto_greet)
            return _with_job_name(row)
        except ValueError as e:
            store.update_task(task_id, status="draft", last_msg=str(e))
            raise HTTPException(status_code=400, detail=str(e))
    store.update_task(task_id, status="draft", last_msg="任务已创建（待手动启动）")
    return _with_job_name(store.get_task(task_id))  # type: ignore[return-value]


@router.get("/tasks/{task_id}")
async def get_task(task_id: str) -> dict:
    row = recruit_manager.get_task_detail(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _with_job_name(row)


@router.get("/tasks/{task_id}/logs")
async def get_task_logs(task_id: str, n: int = Query(default=200, ge=1, le=500)) -> dict:
    if not store.get_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"items": recruit_manager.get_task_logs(task_id, n)}


@router.post("/tasks/{task_id}/start")
async def start_task(task_id: str, body: Optional[TaskStartBody] = None) -> dict:
    t_row = store.get_task(task_id)
    if t_row:
        cfg_row = t_row.get("config") or {}
        if cfg_row.get("exec_mode") == "auto_greet" and cloud_auth.status != STATUS_ACTIVE:
            raise HTTPException(status_code=401, detail="自动打招呼模式需要登录软件账号后使用")
    confirm = body.confirm_auto_greet if body else False
    try:
        row = await recruit_manager.start_task(task_id, confirm_auto_greet=confirm)
        return _with_job_name(row)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/tasks/{task_id}/pause")
async def pause_task(task_id: str) -> dict:
    try:
        return _with_job_name(await recruit_manager.control_task(task_id, "pause"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/tasks/{task_id}/resume")
async def resume_task(task_id: str) -> dict:
    try:
        return _with_job_name(await recruit_manager.control_task(task_id, "resume"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/tasks/{task_id}/stop")
async def stop_task(task_id: str) -> dict:
    try:
        return _with_job_name(await recruit_manager.control_task(task_id, "stop"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── 候选人库、证据详情与批量动作 ────────────────────────────────────────────────


@router.get("/candidates")
async def list_candidates(
    job_ref: str = "",
    tier: str = "",
    pipeline_status: str = "",
    source_mode: str = "",
    keyword: str = "",
    min_score: int = -1,
    page: int = 1,
    page_size: int = 50,
    sort_by: str = "score",
) -> dict:
    return store.list_candidates(
        job_ref=job_ref, tier=tier, pipeline_status=pipeline_status, source_mode=source_mode,
        keyword=keyword, min_score=min_score, page=page, page_size=page_size, sort_by=sort_by,
    )


@router.get("/candidates/detail")
async def candidate_detail(job_ref: str, cand_key: str) -> dict:
    # 注意：cand_key 内含 base64（可能有 / + =），一律走 query 参数不传路径参数
    row = store.get_candidate(job_ref, cand_key)
    if not row:
        raise HTTPException(status_code=404, detail="候选人不存在")
    row["actions_history"] = store.list_actions(job_ref, cand_key, limit=30)
    row["job_info"] = _job_brief(store.get_job(job_ref) or {}) if store.get_job(job_ref) else None
    return row


@router.get("/candidates/export")
async def export_candidates(
    job_ref: str = "",
    tier: str = "",
    pipeline_status: str = "",
    min_score: int = -1,
    format: str = "csv",
) -> Response:
    items: list[dict] = []
    page = 1
    while len(items) < 2000:
        res = store.list_candidates(
            job_ref=job_ref, tier=tier, pipeline_status=pipeline_status,
            min_score=min_score, page=page, page_size=200,
        )
        batch = res.get("items") or []
        items.extend(batch)
        if len(batch) < 200:
            break
        page += 1
    items = items[:2000]
    job_map = {j["id"]: j.get("name", "") for j in store.list_jobs()}

    def _row(r: dict) -> dict:
        res_j = r.get("result") or {}
        strengths = "；".join(res_j.get("strengths") or [])
        risks = "；".join(res_j.get("risk_flags") or [])
        iq = "；".join(res_j.get("interview_questions") or [])
        return {
            "姓名": r.get("name") or "",
            "对应职位": job_map.get(r.get("job_ref"), r.get("job_ref")),
            "来源": {"recommend": "推荐", "search": "搜索", "greeting": "新招呼"}.get(r.get("source_mode"), r.get("source_mode")),
            "粗筛状态": {"pass": "通过", "review": "待复核", "reject": "淘汰"}.get((r.get("stage1") or {}).get("status", ""), ""),
            "总分": r.get("score", -1) if (r.get("score") or 0) >= 0 else "",
            "等级": r.get("tier") or "",
            "星级": r.get("stars") or "",
            "处理建议": res_j.get("recommendation") or "",
            "学历": r.get("degree") or "",
            "经验": r.get("experience_text") or "",
            "期望职位": r.get("expect_position") or "",
            "期望城市": r.get("expect_city") or "",
            "期望薪资": r.get("salary") or "",
            "当前公司": r.get("company") or "",
            "当前职位": r.get("title") or "",
            "优势亮点": strengths,
            "风险与提示": risks,
            "面试验证问题": iq,
            "业务状态": r.get("pipeline_status") or "",
            "最近动作说明": r.get("action_msg") or "",
        }

    rows = [_row(r) for r in items]
    fname_base = f"BOSS候选人筛选报告_{uuid.uuid4().hex[:6]}"
    if format.lower() == "md":
        headers = list(rows[0].keys()) if rows else ["姓名", "等级", "总分"]
        lines = [f"# BOSS 候选人筛选报告（共 {len(rows)} 人）\n", "| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
        for r in rows:
            cells = [str(r.get(h, "")).replace("|", "/").replace("\n", " ") for h in headers]
            lines.append("| " + " | ".join(cells) + " |")
        content = "\n".join(lines).encode("utf-8")
        return Response(
            content=content, media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(fname_base + '.md')}"},
        )

    buf = io.StringIO()
    fields = list(rows[0].keys()) if rows else ["姓名", "总分", "等级"]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    content = buf.getvalue().encode("utf-8-sig")  # 带 BOM，Excel 双击直接打开不乱码
    return Response(
        content=content, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(fname_base + '.csv')}"},
    )


class BatchActionBody(BaseModel):
    action: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    cand_keys: list[str] = Field(default_factory=list)
    job_ref: str = ""
    message: str = ""
    force: bool = False


@router.post("/candidates/batch-action")
async def batch_action(body: BatchActionBody) -> dict:
    if body.action == "export":
        raise HTTPException(status_code=400, detail="导出请使用 GET /api/recruit/candidates/export")

    raw_items = list(body.items or [])
    if not raw_items and body.cand_keys:
        rows = store.get_candidates_by_keys(body.cand_keys)
        seen: dict[str, dict] = {}
        for r in rows:
            ck = r["cand_key"]
            if ck in seen:
                # 同名 cand_key 多职位命中时优先精确指定 job_ref 的那条
                if body.job_ref and r["job_ref"] == body.job_ref and seen[ck]["job_ref"] != body.job_ref:
                    seen[ck] = {"job_ref": r["job_ref"], "cand_key": ck, "action": body.action}
                continue
            seen[ck] = {"job_ref": r["job_ref"], "cand_key": ck, "action": body.action}
        raw_items = list(seen.values())

    try:
        return recruit_manager.start_batch(raw_items, message=body.message, force=body.force)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/candidates/batches/{batch_id}")
async def get_batch_result(batch_id: str) -> dict:
    b = recruit_manager.get_batch(batch_id)
    if not b:
        raise HTTPException(status_code=404, detail="批量任务不存在（服务重启后历史批量记录清空）")
    return b


# ── 企业招聘账号登录与风控停止闩锁 ──────────────────────────────────────────────


@router.get("/login/status")
async def login_status() -> dict:
    return recruit_manager.login_status()


@router.post("/login/start")
async def login_start() -> dict:
    try:
        return await recruit_manager.start_login()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/login/stop")
async def login_stop() -> dict:
    return await recruit_manager.stop_login()


@router.post("/login/logout")
async def login_logout() -> dict:
    try:
        return await recruit_manager.logout()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/latch")
async def get_latch() -> dict:
    return {"open": bool(read_stop_latch().get("open")), "latch": read_stop_latch()}


class ClearLatchBody(BaseModel):
    confirm: bool = False
    note: str = ""


@router.post("/latch/clear")
async def clear_latch(body: ClearLatchBody) -> dict:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="清除停止闩锁前请确认：你已在 BOSS 浏览器人工完成安全验证并核实无异常（confirm=true）")
    clear_stop_latch()
    store.kv_set("latch_last_clear_note", body.note[:200])
    return {"ok": True, "open": False, "message": "停止闩锁已清除，恢复允许写动作"}
