"""招聘端 /api/recruit/* 路由集成测试（TestClient + 临时数据目录，不启动真实浏览器）。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["AUTORESUME_DATA_DIR"] = tempfile.mkdtemp(prefix="ar-hr-api-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.core.cloud_auth import STATUS_ACTIVE, cloud_auth  # noqa: E402
from app.services.recruiter import boss_hr_actions as actions  # noqa: E402
from app.services.recruiter import recruit_manager as rm_mod  # noqa: E402
from app.services.recruiter import recruit_store as store  # noqa: E402
from app.services.recruiter import screener  # noqa: E402


def _job_payload(boss_id: str = "BJ_API_1") -> dict:
    return {
        "name": "Python后端工程师",
        "boss_job_id": boss_id,
        "city": "深圳",
        "salary_desc": "15-25K",
        "jd_text": "招聘 Python 后端开发工程师，要求熟悉 FastAPI、MySQL、Redis，3 年以上后端经验。",
    }


def test_recruit_end_to_end_api():
    orig_start = rm_mod.recruit_manager.start_task
    orig_sync = rm_mod.recruit_manager.sync_jobs
    orig_profile = screener.generate_job_profile
    orig_status = cloud_auth.status
    called_starts = []

    async def fake_start_task(task_id: str, confirm_auto_greet: bool = False):
        called_starts.append((task_id, confirm_auto_greet))
        store.update_task(task_id, status="running", last_msg="mock 已启动")
        return store.get_task(task_id)

    async def fake_sync(timeout: float = 95.0):
        return {"ok": True, "message": "同步 1 个职位", "merged": {"added": 1, "updated": 0}, "count": 1}

    async def fake_profile(jd_text, job_name="", ai_config=None, complete_fn=None):
        return {"job_kind": "tech", "must_suggestion": {"min_degree": "本科", "min_years": 3}, "dimensions": [
            {"key": "a", "name": "技术", "weight": 60, "description": ""},
            {"key": "b", "name": "项目", "weight": 40, "description": ""},
        ]}

    with TestClient(app) as client:
        # 1. 常量 / 模型 / 概览 / 登录状态
        r = client.get("/api/recruit/constants")
        assert r.status_code == 200, r.text
        data = r.json()
        assert any(c["name"] == "深圳" for c in data["cities"])
        for kind, dims in data["dimension_presets"].items():
            assert sum(d["weight"] for d in dims) == 100, kind

        r = client.get("/api/recruit/models")
        assert r.status_code == 200 and "text_models" in r.json() and "vision_models" in r.json()
        r = client.get("/api/recruit/overview")
        assert r.status_code == 200 and "runtime" in r.json() and "total" in r.json()
        r = client.get("/api/recruit/login/status")
        assert r.status_code == 200 and "session_state" in r.json() and "latch" in r.json()

        # 2. 职位 CRUD 与权重归一化
        payload = _job_payload()
        payload["dimensions"] = [
            {"key": "tech", "name": "技术", "weight": 3, "description": ""},
            {"key": "exp", "name": "项目", "weight": 1, "description": ""},
        ]
        r = client.post("/api/recruit/jobs", json=payload)
        assert r.status_code == 200, r.text
        job = r.json()
        job_id = job["id"]
        assert sum(d["weight"] for d in job["dimensions"]) == 100

        full_upd = dict(job, must={**job["must"], "min_degree": "本科", "min_years": 3})
        r = client.put(f"/api/recruit/jobs/{job_id}", json=full_upd)
        assert r.status_code == 200 and r.json()["must"]["min_degree"] == "本科"

        # 同步冲突 → 400；正常 → 200 且返回 jobs 列表
        async def busy_sync(timeout: float = 95.0):
            raise ValueError("招聘浏览器正被任务 A 占用，请稍后再试")

        rm_mod.recruit_manager.sync_jobs = busy_sync
        assert client.post("/api/recruit/jobs/sync").status_code == 400
        rm_mod.recruit_manager.sync_jobs = fake_sync
        r = client.post("/api/recruit/jobs/sync")
        assert r.status_code == 200 and isinstance(r.json().get("jobs"), list)

        # AI 画像
        assert client.post("/api/recruit/jobs/ai-profile", json={"jd_text": "太短"}).status_code == 400
        screener.generate_job_profile = fake_profile
        r = client.post("/api/recruit/jobs/ai-profile", json={"jd_text": payload["jd_text"] + "岗位职责与任职要求详细介绍", "job_name": "Python"})
        assert r.status_code == 200 and r.json()["job_kind"] == "tech"

        # 3. 任务创建与启动规则
        r = client.post("/api/recruit/tasks", json={"job_ref": "not_exist", "auto_start": False})
        assert r.status_code == 400

        r = client.post("/api/recruit/tasks", json={"job_ref": job_id, "source_mode": "search", "keywords": "Python", "auto_start": False})
        assert r.status_code == 200 and r.json()["status"] == "draft"
        task_id = r.json()["id"]
        assert r.json()["job_name"] == "Python后端工程师"

        r = client.get("/api/recruit/tasks")
        assert r.status_code == 200 and any(t["id"] == task_id for t in r.json())
        r = client.get(f"/api/recruit/tasks/{task_id}/logs")
        assert r.status_code == 200 and "items" in r.json()

        # auto_greet 未登录软件账号 → 401
        cloud_auth.status = "anonymous" if "STATUS_ACTIVE" in dir(cloud_auth) else "none"
        assert r.status_code == 200
        r = client.post("/api/recruit/tasks", json={"job_ref": job_id, "exec_mode": "auto_greet", "auto_start": False})
        assert r.status_code == 401

        rm_mod.recruit_manager.start_task = fake_start_task
        # dry_run auto_start → 调用 manager 启动
        r = client.post("/api/recruit/tasks", json={"job_ref": job_id, "exec_mode": "dry_run", "auto_start": True})
        assert r.status_code == 200 and r.json()["status"] == "running"
        assert len(called_starts) == 1

        # 已登录软件账号但未勾确认 auto_greet：用真实 start_task（开浏览器前就抛 ValueError → 400）
        rm_mod.recruit_manager.start_task = orig_start
        cloud_auth.status = STATUS_ACTIVE
        r = client.post("/api/recruit/tasks", json={"job_ref": job_id, "exec_mode": "auto_greet", "auto_start": True, "confirm_auto_greet": False})
        assert r.status_code == 400 and "confirm_auto_greet" in r.text
        # 勾上确认但 mock start_task 避免真开浏览器
        rm_mod.recruit_manager.start_task = fake_start_task
        r = client.post("/api/recruit/tasks", json={"job_ref": job_id, "exec_mode": "auto_greet", "auto_start": True, "confirm_auto_greet": True})
        assert r.status_code == 200
        # 草稿任务启动也受 401 登录检查保护
        r_draft = client.post("/api/recruit/tasks", json={"job_ref": job_id, "exec_mode": "auto_greet", "auto_start": False})
        cloud_auth.status = orig_status
        r_start_draft = client.post(f"/api/recruit/tasks/{r_draft.json()['id']}/start", json={"confirm_auto_greet": True})
        assert r_start_draft.status_code == 401
        rm_mod.recruit_manager.start_task = orig_start

        # 4. 候选人查询、含 / + = 特殊字符 cand_key 的详情、本地重算批处理、导出
        card_sp = {"expect_id": "ab+cd/ef==", "name": "测试甲", "degree": "本科", "salary": "15-20K", "expect_position": "Python"}
        special_key = store.candidate_key(card_sp)
        assert "+" in special_key and "/" in special_key
        ck_sp, _ = store.upsert_candidate(job_id, card_sp, "search", "BJ_API_1")
        assert ck_sp == special_key
        store.upsert_candidate(job_id, {"encrypt_geek_id": "G_API_2", "name": "测试乙", "degree": "硕士", "salary": "25-35K"}, "recommend", "BJ_API_1")
        store.update_candidate(job_id, special_key, stage1={"passed": True, "status": "pass"}, score_result={"total_score": 85, "stars": 5, "tier": "S"}, resume_text="精通 Python 与 MySQL 索引优化")

        r = client.get("/api/recruit/candidates", params={"job_ref": job_id, "tier": "S", "min_score": 80})
        assert r.status_code == 200 and r.json()["total"] == 1

        r = client.get("/api/recruit/candidates/detail", params={"job_ref": job_id, "cand_key": special_key})
        assert r.status_code == 200 and r.json()["cand_key"] == special_key and "actions_history" in r.json()

        r = client.post("/api/recruit/candidates/batch-action", json={"action": "rescore", "job_ref": job_id, "cand_keys": [special_key]})
        assert r.status_code == 200 and r.json()["status"] == "completed" and r.json()["done"] == 1
        batch_id = r.json()["batch_id"]
        r = client.get(f"/api/recruit/candidates/batches/{batch_id}")
        assert r.status_code == 200 and r.json()["status"] == "completed"
        # 重算后本地 result 已落库
        det = client.get("/api/recruit/candidates/detail", params={"job_ref": job_id, "cand_key": special_key}).json()
        assert isinstance(det["score"], (int, float)) and det["score"] >= 0

        # 非法批量参数返回 400（不会启动浏览器）
        assert client.post("/api/recruit/candidates/batch-action", json={"action": "delete_all", "cand_keys": [special_key]}).status_code == 400
        assert client.post("/api/recruit/candidates/batch-action", json={"action": "greet", "cand_keys": []}).status_code == 400
        # 不存在的候选人 → valid_items 为空 → 400，不会起浏览器线程
        assert client.post("/api/recruit/candidates/batch-action", json={"action": "greet", "job_ref": job_id, "cand_keys": ["ghost_key"]}).status_code == 400

        r_csv = client.get("/api/recruit/candidates/export", params={"job_ref": job_id, "format": "csv"})
        assert r_csv.status_code == 200 and r_csv.content.startswith(b"\xef\xbb\xbf")
        r_md = client.get("/api/recruit/candidates/export", params={"job_ref": job_id, "format": "md"})
        assert r_md.status_code == 200 and "|" in r_md.text

        # 5. 停止闩锁 API
        assert client.post("/api/recruit/latch/clear", json={"confirm": False}).status_code == 400
        actions.open_stop_latch("API 测试闩锁")
        assert client.get("/api/recruit/latch").json()["open"] is True
        r = client.post("/api/recruit/latch/clear", json={"confirm": True, "note": "已人工完成滑块"})
        assert r.status_code == 200 and r.json()["open"] is False

        # 清理测试职位（验证 DELETE）
        r = client.delete(f"/api/recruit/jobs/{job_id}")
        assert r.status_code == 200

    # 校验真实 start_task 的 auto_greet 未确认拒绝逻辑（不触达浏览器）
    store.create_task("ht_checkconfirm", "确认检查", "any_job", "recommend", {"job_ref": "any_job", "exec_mode": "auto_greet"})
    orig_status2 = cloud_auth.status
    cloud_auth.status = STATUS_ACTIVE
    try:
        import asyncio
        try:
            asyncio.run(orig_start("ht_checkconfirm", confirm_auto_greet=False))
            raise AssertionError("未 confirm_auto_greet 应抛 ValueError")
        except ValueError as e:
            assert "确认" in str(e)
    finally:
        cloud_auth.status = orig_status2



if __name__ == '__main__':
    test_recruit_end_to_end_api()
    print('API TESTS: 1/1 passed')

