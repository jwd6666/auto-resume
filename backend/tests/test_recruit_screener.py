"""招聘端两段式筛选器（screener）单元测试（可直接 python 运行，兼容 pytest）。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

os.environ["AUTORESUME_DATA_DIR"] = tempfile.mkdtemp(prefix="ar-hr-screener-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.recruiter import screener  # noqa: E402
from app.schemas.recruit import RecruitTaskCreate, default_dimensions_for_kind  # noqa: E402


def test_salary_parse_variants():
    assert screener.parse_salary_range("15-25K·14薪") == (15.0, 25.0)
    assert screener.parse_salary_range("20~30K") == (20.0, 30.0)
    assert screener.parse_salary_range("2-3万") == (20.0, 30.0)
    assert screener.parse_salary_range("15000-25000") == (15.0, 25.0)
    lo, hi = screener.parse_salary_range("300-500元/天")
    assert lo and hi and 6 < lo < 7 and 10 < hi < 11
    h_lo, h_hi = screener.parse_salary_range("50-80元/时")
    assert h_lo and h_hi and h_hi > h_lo
    assert screener.parse_salary_range("面议") == (None, None)
    assert screener.parse_salary_range("") == (None, None)
    assert screener.parse_salary_range("25-15K") == (15.0, 25.0)


def test_degree_and_years_normalization():
    assert screener.normalize_degree("硕士研究生") == "硕士"
    assert screener.normalize_degree("本科（全日制）") == "本科"
    assert screener.normalize_degree("专科") == "大专"
    assert screener.normalize_degree("") == ""
    assert screener.parse_years("应届生") == 0.0
    assert screener.parse_years("在校/应届") == 0.0
    assert screener.parse_years("3年经验") == 3.0
    assert screener.parse_years("5年以内") == 0.5
    assert screener.parse_years("") is None


def test_verify_quote_punctuation_and_length():
    corpus = "负责 Python 后端开发，主导 SpringBoot + MySQL 微服务架构落地。"
    assert screener.verify_quote("负责 Python 后端开发，主导 SpringBoot + MySQL 微服务架构落地", corpus) is True
    assert screener.verify_quote("负责Python\n后端开发", corpus) is True
    assert screener.verify_quote("主导了字节跳动全链路大模型重构", corpus) is False
    assert screener.verify_quote("Pyt", corpus) is False  # 有效长度不足 4 个字符不采信


def test_stage1_g1_degree_relax_and_hard_reject():
    must = {"min_degree": "本科", "degree_relaxable": True, "degree_relax_deduction": 6}
    s1 = screener.stage1_gate({"degree": "大专"}, must)
    assert s1["passed"] is True and s1["status"] == "pass"
    assert s1["degree_relax_applied"] is True and s1["degree_deduction"] == 6
    s1b = screener.stage1_gate({"degree": "高中"}, must)
    assert s1b["status"] == "reject" and s1b["passed"] is False
    s1c = screener.stage1_gate({"degree": "大专"}, dict(must, degree_relaxable=False))
    assert s1c["status"] == "reject"


def test_stage1_salary_float_soft_exception_and_missing_fields():
    base_must = {"min_degree": "大专", "max_salary_k": 20.0, "salary_float_ratio": 0.1, "salary_gate_basis": "min"}
    s1 = screener.stage1_gate({"degree": "本科", "salary": "21-25K"}, base_must)
    assert s1["status"] == "review" and s1["passed"] is True
    s2 = screener.stage1_gate({"degree": "本科", "salary": "30-35K"}, base_must)
    assert s2["status"] == "reject"
    s3 = screener.stage1_gate({"degree": "本科", "salary": "30-35K", "greeting_text": "您好，我对贵司岗位很感兴趣，薪资可谈"}, base_must)
    assert s3["status"] == "review" and s3["passed"] is True
    s4 = screener.stage1_gate({"degree": "本科", "salary": "面议"}, base_must)
    assert s4["passed"] is True and len(s4["field_warnings"]) >= 1


def test_stage1_status_city_keywords_and_contacted():
    must = {"cities": ["深圳"], "exclude_status": ["暂不考虑"], "exclude_keywords": ["销售"], "required_directions": ["Java"]}
    ok = screener.stage1_gate({"expect_city": "深圳·南山区", "job_status": "今日活跃", "expect_position": "Java后端"}, must)
    assert ok["status"] == "pass"
    assert screener.stage1_gate({"expect_city": "北京", "expect_position": "Java"}, must)["status"] == "reject"
    assert screener.stage1_gate({"expect_city": "深圳", "job_status": "暂不考虑", "expect_position": "Java"}, must)["status"] == "reject"
    assert screener.stage1_gate({"expect_city": "深圳", "expect_position": "大客户销售"}, must)["status"] == "reject"
    assert screener.stage1_gate({"degree": "本科"}, {}, already_contacted=True)["status"] == "reject"


def test_recompute_result_evidence_and_deductions():
    job = {
        "id": "j1", "name": "Python后端",
        "thresholds": {"s_min": 80, "a_min": 65, "b_min": 50, "c_min": 35},
        "dimensions": [
            {"key": "tech", "name": "技术栈", "weight": 60, "description": ""},
            {"key": "proj", "name": "项目落地", "weight": 40, "description": ""},
        ],
        "short_stint_penalty": 10, "conflict_penalty": 15,
    }
    from datetime import datetime
    now = datetime.now()
    # 动态计算最近两段均 <12 个月的任职时间，避免依赖固定“当前日期”
    y1 = (now.year * 12 + now.month - 10)
    s1_txt = f"{y1 // 12}.{y1 % 12:02d}"
    y2s = (now.year * 12 + now.month - 15)
    y2e = (now.year * 12 + now.month - 11)
    s2_txt, e2_txt = f"{y2s // 12}.{y2s % 12:02d}", f"{y2e // 12}.{y2e % 12:02d}"
    resume_json = {
        "basic": {"degree": "本科"},
        "work_experience": [
            {"company": "甲公司", "position": "后端", "start": s1_txt, "end": "至今", "duration": ""},
            {"company": "乙公司", "position": "后端", "start": s2_txt, "end": e2_txt, "duration": ""},
        ],
    }
    resume_text = f"{s1_txt} 至今 甲公司；{s2_txt}-{e2_txt} 乙公司。负责 Python FastAPI 开发，独立完成订单系统重构"
    corpus = screener.build_corpus(resume_text, resume_json, {})
    llm_raw = {
        "dimensions": [
            {"key": "tech", "score": 55, "rationale": "Python 匹配", "evidence": [{"quote": "负责 Python FastAPI 开发"}]},
            {"key": "proj", "score": 35, "rationale": "有项目", "evidence": [{"quote": "这段引用是编造的原文不存在"}]},
        ],
        "summary": "整体尚可",
        "strengths": ["Python 栈匹配"],
    }
    s1 = {"passed": True, "status": "pass", "degree_relax_applied": False}
    out = screener.recompute_result(job, s1, llm_raw, corpus, resume_json)
    tech_d = next(d for d in out["dimensions"] if d["key"] == "tech")
    proj_d = next(d for d in out["dimensions"] if d["key"] == "proj")
    assert tech_d["score"] == 55 and proj_d["score"] == 0
    assert any("不足 12 个月" in d["reason"] for d in out["deductions"])
    assert out["total_score"] == 55 - 10

    # 未核实矛盾不扣分只记风险；核实双方原文矛盾只扣一次
    corpus2 = corpus + " 2024.05-2024.09 在丙公司任职 2025.01-2025.06 在丁公司任职"
    llm_unver = dict(llm_raw, conflicts=[{"reason": "疑似时间矛盾", "quote_a": "不存在甲", "quote_b": "不存在乙"}])
    out_u = screener.recompute_result(job, s1, llm_unver, corpus2, resume_json)
    assert not any("矛盾" in d["reason"] for d in out_u["deductions"])
    assert any("待核实疑点" in r for r in out_u["risk_flags"])

    llm_ver = dict(llm_raw, conflicts=[
        {"reason": "时间重叠A", "quote_a": "2024.05-2024.09", "quote_b": "2025.01-2025.06"},
        {"reason": "时间重叠B", "quote_a": "2025.01-2025.06", "quote_b": "2024.05-2024.09"},
    ])
    out_v = screener.recompute_result(job, s1, llm_ver, corpus2, resume_json)
    c_deds = [d for d in out_v["deductions"] if "矛盾" in d["reason"]]
    assert len(c_deds) == 1 and c_deds[0]["points"] == 15

    out_review = screener.recompute_result(job, {"passed": True, "status": "review"}, llm_raw, corpus, resume_json)
    assert out_review["recommendation"] == "review"
    out_rej = screener.recompute_result(job, {"passed": False, "status": "reject"}, llm_raw, corpus, resume_json)
    assert out_rej["total_score"] == 0 and out_rej["tier"] == "D"


def test_score_candidate_llm_retry_and_failure():
    job = {"name": "后端", "dimensions": [{"key": "tech", "name": "技术", "weight": 100, "description": ""}]}
    card = {"name": "张三", "_stage1": {"passed": True, "status": "pass"}}
    rj = {"basic": {"name": "张三"}}
    calls = {"n": 0}

    async def fake_complete(system, messages, ai_config, max_tokens):
        calls["n"] += 1
        if calls["n"] == 1:
            return "这不是合法JSON，只有一段废话"
        return '{"dimensions":[{"key":"tech","name":"技术","score":90,"rationale":"匹配","evidence":[{"quote":"独立负责过 Python 订单微服务开发"}]}],"summary":"不错"}'

    corpus = "独立负责过 Python 订单微服务开发"
    out = asyncio.run(screener.score_candidate_llm(job, card, rj, corpus, None, complete_fn=fake_complete))
    assert calls["n"] == 2 and out["total_score"] == 90 and out["scored_by"] == "llm"

    async def always_bad(system, messages, ai_config, max_tokens):
        raise RuntimeError("模拟接口超时")

    try:
        asyncio.run(screener.score_candidate_llm(job, card, rj, corpus, None, complete_fn=always_bad))
        raise AssertionError("应当在两次失败后抛出 RuntimeError")
    except RuntimeError as e:
        assert "AI 简历精评失败" in str(e)


def test_generate_job_profile_and_opener():
    async def fake_profile(system, messages, ai_config, max_tokens):
        return '{"job_kind":"tech","min_degree":"本科","min_years":3,"direction_keywords":["Python"],"dimensions":[{"key":"a","name":"技术","weight":10,"description":""},{"key":"b","name":"项目","weight":10,"description":""}]}'

    prof = asyncio.run(screener.generate_job_profile("招聘 Python 后端开发工程师，要求 3 年以上经验，本科学历" * 3, "Python开发", None, complete_fn=fake_profile))
    assert sum(d["weight"] for d in prof["dimensions"]) == 100
    assert prof["must_suggestion"]["min_degree"] == "本科" and prof["must_suggestion"]["min_years"] == 3

    job_t = {"name": "Java后端", "greeting_template": "您好，看到您在{direction}的经历，和我们{job}岗位很匹配，方便发份简历吗？", "auto_greeting": False}
    opener = asyncio.run(screener.generate_opener(job_t, {"expect_position": "后端开发"}, {}, None))
    assert "后端开发" in opener and "Java后端" in opener and "{direction}" not in opener

    job_ai = dict(job_t, auto_greeting=True)

    async def bad_opener(system, messages, ai_config, max_tokens):
        return "快加我微信 http://evil.example.com"

    assert "http" not in asyncio.run(screener.generate_opener(job_ai, {}, {}, None, complete_fn=bad_opener))

    async def good_opener(system, messages, ai_config, max_tokens):
        return "您好，看到您主导过高并发交易系统重构，和我们 Java 交易架构岗很契合，方便聊聊吗？"

    assert "高并发交易系统重构" in asyncio.run(screener.generate_opener(job_ai, {}, {}, None, complete_fn=good_opener))

    for kind in ("tech", "ai", "function", "general"):
        assert sum(d.weight for d in default_dimensions_for_kind(kind)) == 100
    cfg = RecruitTaskCreate(job_ref="j1")
    assert cfg.exec_mode == "dry_run" and cfg.interval_seconds >= 15 and cfg.allow_mark_read_in_greeting is False


if __name__ == "__main__":
    import traceback
    tests = [(name, fn) for name, fn in sorted(globals().items()) if name.startswith("test_") and callable(fn)]
    passed = 0
    for name, fn in tests:
        try:
            fn()
            passed += 1
            print(f"  PASS {name}")
        except Exception:
            print(f"  FAIL {name}")
            traceback.print_exc()
    print(f"\nSCREENER TESTS: {passed}/{len(tests)} passed")
    if passed != len(tests):
        sys.exit(1)

