"""详情页二次过滤（不活跃 HR / 期望最低薪资）测试。

运行：backend/.venv/Scripts/python.exe backend/tests/test_detail_filter.py
兼容 pytest（函数以 test_ 开头），但不依赖 pytest。
数据目录指向临时目录，不污染真实任务数据。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

# 必须在 import app 之前指定独立数据目录
os.environ["AUTORESUME_DATA_DIR"] = tempfile.mkdtemp(prefix="ar-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError  # noqa: E402

from app.schemas.task import JobFilter, SubTask  # noqa: E402
from app.services.boss_automator import (  # noqa: E402
    BossAutomator,
    is_dead_hr_text,
    salary_min_k,
)


def _make_automator(**filter_kwargs) -> BossAutomator:
    f = JobFilter(keyword="Python 后端", **filter_kwargs)
    logs: list[str] = []

    async def on_log(entry) -> None:
        logs.append(str(entry))

    async def on_status(*a, **k) -> None:
        pass

    class _Logger:
        def log(self, level, msg, *a, **k):
            return f"{level}:{msg}"
        def info(self, *a, **k): ...
        def warning(self, *a, **k): ...
        def error(self, *a, **k): ...

    bot = BossAutomator(
        task_id="t-test", name="t", sub_tasks=[SubTask(filter=f, limit=1)],
        greetings=["你好"], interval_seconds=5, daily_limit=1,
        logger=_Logger(), on_log=on_log, on_status=on_status,
    )
    bot._test_logs = logs  # type: ignore[attr-defined]
    return bot


# ── 纯函数 ──

def test_is_dead_hr_text_default() -> None:
    active = ["在线", "刚刚活跃", "今日活跃", "本周活跃", "本月活跃", "3日内活跃", "2月内活跃"]
    dead = ["半年内活跃", "1年前活跃", "近一年活跃", "X年前活跃 "]
    for s in active:
        assert not is_dead_hr_text(s), f"活跃态不应被过滤: {s}"
    for s in dead:
        assert is_dead_hr_text(s), f"不活跃应被过滤: {s}"
    assert not is_dead_hr_text(""), "读不到文案不过滤"
    assert not is_dead_hr_text(None), "None 不过滤"


def test_is_dead_hr_text_custom() -> None:
    # 自定义列表非空时只用自定义列表
    assert is_dead_hr_text("本周活跃", ["本周"])
    assert not is_dead_hr_text("1年前活跃", ["本周"]), "自定义列表不包含「年」时不过滤"
    # 自定义全为空白 → 回退默认
    assert is_dead_hr_text("1年前活跃", ["", "  "])
    # 忽略空格
    assert is_dead_hr_text("1 年前活跃", ["年前"])


def test_salary_min_k() -> None:
    cases = {
        "15-25K": 15.0,
        "15-25K·13薪": 15.0,
        "8-10k": 8.0,
        "1.5-2万": 15.0,
        "1-1.5万·13薪": 10.0,
        "200-300元/天": 200 * 22 / 1000,
        "30-50元/时": 30 * 8 * 22 / 1000,
        "30-50元/小时": 30 * 8 * 22 / 1000,
        "面议": None,
        "": None,
        None: None,
        "10-20": None,  # 无单位，不参与过滤
        "薪资面议": None,
    }
    for desc, want in cases.items():
        got = salary_min_k(desc)
        assert got == want, f"salary_min_k({desc!r}) = {got}, 期望 {want}"


# ── Schema ──

def test_job_filter_defaults_and_validation() -> None:
    f = JobFilter(keyword="x")
    assert f.filter_dead_hr is False
    assert f.dead_hr_keywords == []
    assert f.min_salary_k is None
    f2 = JobFilter(keyword="x", filter_dead_hr=True, min_salary_k=10, dead_hr_keywords=["月前"])
    assert f2.filter_dead_hr and f2.min_salary_k == 10
    try:
        JobFilter(keyword="x", min_salary_k=600)
    except ValidationError:
        pass
    else:
        raise AssertionError("min_salary_k=600 应被拒绝（上限 500）")
    # 老任务 JSON 没有新字段 → 能正常反序列化（向后兼容）
    old = JobFilter.model_validate({"keyword": "x", "exclude_keywords": ["外包"]})
    assert old.filter_dead_hr is False and old.min_salary_k is None


# ── 过滤决策 ──

def _run(coro):
    return asyncio.run(coro)


def test_detail_filter_reason_dead_hr() -> None:
    bot = _make_automator(filter_dead_hr=True)
    assert _run(bot._detail_filter_reason({"active": "在线", "salary": "20-30K"})) is None
    r = _run(bot._detail_filter_reason({"active": "1年前活跃", "salary": "20-30K"}))
    assert r and "HR不活跃" in r, r
    # 读不到活跃度：不过滤 + 只告警一次
    assert _run(bot._detail_filter_reason({"active": None, "salary": "20-30K"})) is None
    assert _run(bot._detail_filter_reason({"active": None, "salary": "20-30K"})) is None
    warns = [l for l in bot._test_logs if "未读到 HR 活跃度" in l]
    assert len(warns) == 1, warns


def test_detail_filter_reason_salary() -> None:
    bot = _make_automator(min_salary_k=12)
    assert _run(bot._detail_filter_reason({"active": "在线", "salary": "15-25K"})) is None
    r = _run(bot._detail_filter_reason({"active": "在线", "salary": "8-12K·13薪"}))
    assert r and "薪资不达标" in r, r
    # 日薪折算：200 元/天 ≈ 4.4K < 12K → 跳过
    r = _run(bot._detail_filter_reason({"active": "在线", "salary": "200-300元/天"}))
    assert r and "薪资不达标" in r, r
    # 面议 / 读不到：不过滤
    assert _run(bot._detail_filter_reason({"active": "在线", "salary": "面议"})) is None
    assert _run(bot._detail_filter_reason({"active": "在线", "salary": None})) is None


def test_detail_filter_reason_disabled_by_default() -> None:
    bot = _make_automator()  # 两个开关都没开
    assert _run(bot._detail_filter_reason({"active": "1年前活跃", "salary": "3-4K"})) is None


def test_detail_filter_reason_custom_keywords() -> None:
    bot = _make_automator(filter_dead_hr=True, dead_hr_keywords=["本周", "本月"])
    assert _run(bot._detail_filter_reason({"active": "本周活跃", "salary": None})) is not None
    # 自定义列表不含「年」→ 一年前活跃也不过滤（尊重用户自定义）
    assert _run(bot._detail_filter_reason({"active": "1年前活跃", "salary": None})) is None


# ── 详情元信息读取（模拟 detail.json 响应 + DOM 兜底） ──

class _FakeResp:
    def __init__(self, payload: dict):
        self._payload = payload
        self.url = "https://www.zhipin.com/wapi/zpgeek/job/detail.json?securityVerifyData="

    async def json(self):
        return self._payload


class _FakePage:
    def __init__(self, dom: dict | None = None):
        self.dom = dom or {}

    async def evaluate(self, script, *args):
        return self.dom


def test_read_detail_meta_from_api() -> None:
    bot = _make_automator()
    payload = {"code": 0, "zpData": {
        "jobInfo": {"salaryDesc": "15-25K·14薪", "postDescription": "JD 文本"},
        "bossInfo": {"activeTimeDesc": "刚刚活跃"},
        "brandComInfo": {"brandName": "某公司"},
    }}
    meta = _run(bot._read_detail_meta(_FakePage(), _FakeResp(payload)))
    assert meta["salary"] == "15-25K·14薪"
    assert meta["active"] == "刚刚活跃"
    assert meta["brand"] == "某公司"
    assert meta["jd"] == "JD 文本"


def test_read_detail_meta_dom_fallback() -> None:
    bot = _make_automator()
    # 接口没抓到（页面缓存/改路径）→ DOM 兜底
    page = _FakePage({"active": "1年前活跃", "salary": ""})
    meta = _run(bot._read_detail_meta(page, None))
    assert meta["active"] == "1年前活跃"
    assert meta["salary"] is None
    # 接口有活跃度但没薪资 → 只用 DOM 补薪资
    resp = _FakeResp({"zpData": {"bossInfo": {"activeTimeDesc": "在线"}}})
    page2 = _FakePage({"active": "1年前活跃", "salary": "9-12K"})
    meta2 = _run(bot._read_detail_meta(page2, resp))
    assert meta2["active"] == "在线" and meta2["salary"] == "9-12K"
    # 响应不是 JSON → 不抛异常，全部 None
    class _BadResp(_FakeResp):
        async def json(self):
            raise ValueError("not json")
    meta3 = _run(bot._read_detail_meta(_FakePage({}), _BadResp({})))
    assert meta3 == {"salary": None, "active": None, "brand": None, "jd": None}


# ── 接口层：POST /api/tasks 新字段能落库并回显 ──

def test_api_create_task_with_new_fields() -> None:
    from fastapi.testclient import TestClient
    from app.core.cloud_auth import STATUS_ACTIVE, cloud_auth
    from app.main import app  # noqa: F401 — 导入即完成路由注册

    # /api/tasks 需要登录态；测试里直接把云端会话置为「已激活」，不打真实云端
    prev_status = cloud_auth.status
    cloud_auth.status = STATUS_ACTIVE
    try:
        with TestClient(app) as client:
            payload = {
                "platform": "boss", "name": "过滤测试",
                "sub_tasks": [{
                    "filter": {
                        "keyword": "Python 后端", "city": "101280600",
                        "filter_dead_hr": True, "dead_hr_keywords": ["月前"], "min_salary_k": 12,
                    },
                    "limit": 3,
                }],
                "greetings": ["您好，对这个岗位很感兴趣"],
                "interval_seconds": 10, "daily_limit": 3, "click_delay_seconds": 5,
                "ai_config": None, "greet_image": None, "resume_name": None,
            }
            r = client.post("/api/tasks", json=payload)
            assert r.status_code == 200, r.text
            info = r.json()
            f = info["sub_tasks"][0]["filter"]
            assert f["filter_dead_hr"] is True
            assert f["dead_hr_keywords"] == ["月前"]
            assert f["min_salary_k"] == 12
            # 列表接口同样回显
            r2 = client.get("/api/tasks")
            items = r2.json()["items"]
            mine = [t for t in items if t["id"] == info["id"]]
            assert mine and mine[0]["sub_tasks"][0]["filter"]["min_salary_k"] == 12
            # 老前端不带新字段也能创建（向后兼容）
            old_payload = dict(payload, name="兼容测试")
            old_payload["sub_tasks"] = [{"filter": {"keyword": "Java"}, "limit": 1}]
            r3 = client.post("/api/tasks", json=old_payload)
            assert r3.status_code == 200, r3.text
            assert r3.json()["sub_tasks"][0]["filter"]["filter_dead_hr"] is False
    finally:
        cloud_auth.status = prev_status


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    print("data dir:", os.environ["AUTORESUME_DATA_DIR"])
    sys.exit(1 if failed else 0)
