"""招聘端页面解析、简历映射、动作证据、幂等与停止闩锁测试。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["AUTORESUME_DATA_DIR"] = tempfile.mkdtemp(prefix="ar-hr-mods-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import DATA_DIR  # noqa: E402
from app.services.recruiter import boss_hr_actions as actions  # noqa: E402
from app.services.recruiter import boss_hr_collector as col  # noqa: E402
from app.services.recruiter import boss_hr_pages as pages  # noqa: E402
from app.services.recruiter import boss_hr_resume as res_mod  # noqa: E402
from app.services.recruiter import recruit_store as store  # noqa: E402
from app.services.recruiter.boss_hr_automator import dedupe_cards, merge_synced_jobs_into_store  # noqa: E402

store.init_recruit_db()


def test_url_and_domain_safety():
    assert pages.is_boss_https("https://www.zhipin.com/web/chat/index") is True
    assert pages.is_boss_https("http://www.zhipin.com/web/chat") is False
    assert pages.is_boss_https("https://zhipin.com.evil.org/x") is False
    assert pages.is_boss_https("https://www.zhipin.com.evil.com/") is False
    assert pages.is_boss_https("https://www.zhipin.com\\@evil.com/") is False


def test_business_risk_and_auth_codes():
    for code in (9, 31, 32, 36, 37, 429):
        try:
            pages.check_business_payload({"code": code, "message": "环境存在异常"})
            raise AssertionError(f"code={code} 应抛风控异常")
        except pages.RiskControlError as e:
            assert e.code == code
    try:
        pages.check_business_payload({"code": 0, "message": "您的操作过于频繁，请稍后再试"})
        raise AssertionError("频繁文案即使 code=0 也应抛风控异常")
    except pages.RiskControlError:
        pass
    try:
        pages.check_business_payload({"code": 7, "message": "请先登录"})
        raise AssertionError("登录失效文案应抛登录异常")
    except pages.LoginRequiredError:
        pass
    pages.check_business_payload({"code": 0, "message": "ok"})  # 正常不抛


def test_history_and_resume_request_evidence():
    payload = {
        "code": 0,
        "zpData": {
            "messages": [
                {"mid": "m1", "body": '{"text":"您好，我对职位感兴趣"}', "from": {"uid": 123}},
                {"mid": "m2", "body": '{"action":{"aid":37},"cardTitle":"附件简历"}', "isMine": True},
            ]
        },
    }
    msgs = pages.extract_history_messages(payload)
    assert len(msgs) == 2 and msgs[1]["aid"] == 37
    assert pages.is_resume_request_evidence(msgs) is True
    # aid=3 不是求简历动作（type=3 同意简历）
    assert pages.is_resume_request_evidence([{"text": "[卡片]", "aid": 3}]) is False
    for phrase in ("简历请求已发送", "方便发一份简历过来吗", "想要一份您的附件简历"):
        assert pages.is_resume_request_evidence([{"text": phrase}]) is True
    assert pages.is_resume_request_evidence([{"text": "普通聊天内容"}]) is False
    # 空 zpData 回退顶层 list
    assert len(pages.extract_list_records({"code": 0, "zpData": {}, "data": {"geekList": [{"geekInfo": {"name": "小李"}, "expectId": "E1"}]}})) == 1


def test_collector_pure_helpers():
    assert col.has_pua("\ue123-\ue456K") is True
    assert col.has_pua("15-25K") is False

    payload = {"code": 0, "zpData": {"jobList": [
        {"encryptId": "ENCJ1", "jobName": "Java开发工程师", "cityName": "深圳", "salaryDesc": "15-25K", "degreeName": "本科", "experienceName": "3-5年", "postDescription": "负责 Spring Cloud 微服务开发"},
    ]}}
    jobs = col.extract_jobs_from_payload(payload)
    assert len(jobs) == 1 and jobs[0]["boss_job_id"] == "ENCJ1" and jobs[0]["name"] == "Java开发工程师"
    assert "Spring Cloud" in jobs[0]["jd_text"]

    # DOM 薪资含 PUA 乱码时被接口薪资替换，且保留 btn_text
    dom = [{"expect_id": "EX1", "salary": "\ue000-\ue001K", "btn_text": "继续沟通", "name": "张三"}]
    api = [{"expectId": "EX1", "encryptGeekId": "GEEK1", "salaryDesc": "20-30K", "securityId": "SEC1"}]
    merged = col.merge_cards_with_api(dom, api)
    row = next(m for m in merged if m.get("expect_id") == "EX1" or m.get("expectId") == "EX1")
    assert "\ue000" not in str(row.get("salary") or row.get("salaryDesc") or "")
    assert row.get("btn_text") == "继续沟通"

    from app.schemas.recruit import RecruitTaskCreate
    cfg = RecruitTaskCreate(job_ref="j", keywords="Java", city_code="101280600")
    sp = col.build_search_params(cfg, boss_job_id="ENCJ1", page_no=2)
    assert sp["page"] == 2 and sp["city"] == "101280600" and sp["keywords"] == "Java" and sp["jobId"] == "ENCJ1"
    assert sp["gender"] == "-1" and sp["age"] == "-1,-1"  # 不做性别年龄硬筛选

    default_job = {"id": "local_a", "boss_job_id": "BJ_A", "name": "Java岗"}
    other_job = {"id": "local_b", "boss_job_id": "BJ_B", "name": "前端岗"}
    t_job, j_ref, exact = col.resolve_job_for_candidate({"_raw_job_id": "BJ_B"}, default_job, [default_job, other_job])
    assert exact is True and j_ref == "local_b"
    t_job2, j_ref2, exact2 = col.resolve_job_for_candidate({"_raw_job_id": "BJ_UNKNOWN"}, default_job, [default_job, other_job])
    assert exact2 is False and j_ref2 == "local_a"


def test_resume_mapping_pdf_url_and_path():
    info = {
        "geekBaseInfo": {"name": "陈工", "ageDesc": "26岁", "degreeCategory": "本科", "workYearDesc": "4年", "activeTimeDesc": "今日活跃"},
        "showExpectPosition": {"positionName": "Python后端", "salary": "20-30K", "city": "深圳"},
        "advantage": "熟悉高并发与微服务",
        "geekWorkExpList": [
            {"company": "某公司", "positionName": "Python工程师", "startYearMonStr": "2022.07", "endYearMonStr": "", "responsibility": "负责后端服务", "workPerformance": "QPS提升2倍"},
        ],
        "geekEduExpList": [{"schoolName": "某大学", "majorName": "软件工程", "degreeName": "本科"}],
    }
    assert res_mod.is_usable_geek_detail(info) is True
    assert res_mod.is_usable_geek_detail({"geekBaseInfo": {}, "geekWorkExpList": [], "hiddenResume": False}) is False
    assert res_mod.is_usable_geek_detail(dict(info, hiddenResume=True)) is False
    payload = {"code": 0, "zpData": {}, "data": {"geekDetailInfo": info}}
    assert res_mod.extract_geek_detail_from_response(payload) == info
    rj = res_mod.geek_detail_to_resume(info)
    assert rj["work_experience"][0]["company"] == "某公司"
    txt = res_mod.resume_to_text(rj)
    assert "陈工" in txt and "QPS提升2倍" in txt and "至今" in txt

    # 嵌套编码的 pdf-viewer 地址
    inner = "https://www.zhipin.com/wapi/zpchat/attachment/download?file=abc%2B123"
    from urllib.parse import quote
    src = "/pdf-viewer/index.html?url=" + quote(inner, safe="")
    parsed = res_mod.parse_pdf_viewer_url(src)
    assert parsed == inner
    # 非 BOSS 域名一律拒绝
    bad_src = "/pdf-viewer/?url=" + quote("https://evil.example.com/a.pdf", safe="")
    assert res_mod.parse_pdf_viewer_url(bad_src) == ""
    bad_src2 = "/pdf-viewer/?url=" + quote("https://zhipin.com.attacker.net/a.pdf", safe="")
    assert res_mod.parse_pdf_viewer_url(bad_src2) == ""

    p1 = res_mod.safe_pdf_path("../../恶意名字/张三", "g:abcdef123456")
    assert p1.parent.resolve() == (DATA_DIR / "hr_resumes").resolve() or str(p1.parent.resolve()).startswith(str(DATA_DIR.resolve()))
    assert "/" not in p1.name and "\\" not in p1.name

    p1 = res_mod.safe_pdf_path("../../恶意名字/张三", "g:abcdef123456")
    assert p1.parent.resolve() == (DATA_DIR / "hr_resumes").resolve()


def test_action_button_and_send_outcome_classifiers():
    for t in ("打招呼", "立即沟通", " 沟通 "):
        assert actions.classify_contact_button(t) == "new"
    for t in ("继续沟通", "已沟通", "沟通中"):
        assert actions.classify_contact_button(t) == "already"
    assert actions.classify_contact_button("") == "other"

    # 发送确认双证据：输入框已清空 + 会话里出现该文本
    assert actions.classify_send_outcome("", ["您好，方便聊聊吗"], "您好，方便聊聊吗") == "sent"
    # 输入框还有字，即使历史里有类似文本也不能确认本次已发
    assert actions.classify_send_outcome("您好，方便聊聊吗", ["您好，方便聊聊吗"], "您好，方便聊聊吗") == "unknown"
    # 输入框清了但会话里没出现这条消息 → unknown
    assert actions.classify_send_outcome("", ["昨天发的别的消息"], "今天刚发的新内容") == "unknown"


def test_stop_latch_persistence_and_corrupt_fallback():
    actions.clear_stop_latch()
    assert actions.read_stop_latch() == {}
    actions.assert_not_latched()  # 关闭时不抛
    data = actions.open_stop_latch("测试触发滑块安全验证", code=31)
    assert data["open"] is True
    try:
        actions.assert_not_latched()
        raise AssertionError("闩锁打开时 assert_not_latched 应抛 RiskControlError")
    except pages.RiskControlError:
        pass
    # 文件损坏保守视为打开
    latch_file = DATA_DIR / "hr_recruiter_stop_latch.json"
    latch_file.write_text("{broken json", encoding="utf-8")
    assert actions.read_stop_latch().get("open") is True
    actions.clear_stop_latch()
    assert actions.read_stop_latch() == {}


def test_store_idempotency_pending_recovery_and_candidate_merge():
    store.init_recruit_db()
    ok1, row1 = store.reserve_action("greet:job1:c1:abc", "job1", "c1", "greet", {"text": "hi"})
    assert ok1 is True and row1["status"] == "pending"
    ok2, row2 = store.reserve_action("greet:job1:c1:abc", "job1", "c1", "greet")
    assert ok2 is False and row2["action_key"] == "greet:job1:c1:abc"
    # 模拟上次进程崩溃重启后 init_recruit_db：残留 pending 必须转成 unknown 禁止重发
    store.init_recruit_db()
    rec = store.get_action("greet:job1:c1:abc")
    assert rec["status"] == "unknown"
    ok3, _ = store.reserve_action("greet:job1:c1:abc", "job1", "c1", "greet")
    assert ok3 is False  # unknown 也不允许自动重试
    store.finish_action("greet:job1:c1:abc", "failed", "人工确认失败")

    card = {"encrypt_geek_id": "GEEK_ABC", "name": "周同学", "degree": "本科", "salary": "15-20K", "experience_text": "3年"}
    ck1, is_new1 = store.upsert_candidate("job_store_1", card, "recommend", "BJ1")
    ck2, is_new2 = store.upsert_candidate("job_store_1", card, "recommend", "BJ1")
    assert ck1 == ck2 and is_new1 is True and is_new2 is False

    s1 = {"passed": True, "status": "pass"}
    score_res = {"total_score": 82, "stars": 5, "tier": "S", "recommendation": "greet"}
    store.update_candidate("job_store_1", ck1, stage1=s1, score_result=score_res, resume_text="独立负责 Python 后端系统", resume_fetched=True, pipeline_status="scored")
    # 再次 upsert 卡片不冲掉已有评分与简历缓存
    store.upsert_candidate("job_store_1", {"encrypt_geek_id": "GEEK_ABC", "name": "周同学", "job_status": "今日活跃"}, "recommend")
    got = store.get_candidate("job_store_1", ck1)
    assert got["score"] == 82 and got["tier"] == "S" and got["degree"] == "本科"
    assert got["resume_text"] and got["card"]["job_status"] == "今日活跃"

    assert store.is_already_contacted("job_store_1", ck1) is False
    store.update_candidate("job_store_1", ck1, pipeline_status="greet_sent")
    assert store.is_already_contacted("job_store_1", ck1) is True

    lst = store.list_candidates(job_ref="job_store_1", tier="S", min_score=80)
    assert lst["total"] == 1 and lst["items"][0]["salary"] == "15-20K"
    ov = store.stats_overview("job_store_1")
    assert ov["total"] == 1 and ov["tiers"]["S"] == 1 and ov["greeted_total"] == 1


def test_dedupe_and_merge_synced_jobs_preserves_custom_rules():
    cards = [
        {"encrypt_geek_id": "G1", "name": "张三", "degree": ""},
        {"encrypt_geek_id": "G1", "name": "张三", "degree": "本科", "salary": "15-20K"},
        {"encrypt_geek_id": "G2", "name": "李四"},
    ]
    dd = dedupe_cards(cards)
    assert len(dd) == 2 and dd[0]["degree"] == "本科"

    synced = [{"boss_job_id": "SYNC_JID_1", "name": "Python后端开发", "city": "中山", "salary_desc": "12-20K", "jd_text": "职位：Python后端开发\n熟悉 Django"}]
    r1 = merge_synced_jobs_into_store(synced)
    assert r1["added"] == 1
    jobs = [j for j in store.list_jobs() if j.get("boss_job_id") == "SYNC_JID_1"]
    assert len(jobs) == 1
    job = jobs[0]
    assert sum(d["weight"] for d in job["dimensions"]) == 100

    # 用户自定义 Must 与权重后再次同步，不能被覆盖
    custom_must = dict(job["must"])
    custom_must["min_degree"] = "硕士"
    custom_must["min_years"] = 5
    job["must"] = custom_must
    job["greeting_template"] = "自定义招呼语"
    store.save_job(job)
    merge_synced_jobs_into_store(synced)
    after = store.get_job(job["id"])
    assert after["must"]["min_degree"] == "硕士" and after["must"]["min_years"] == 5
    assert after["greeting_template"] == "自定义招呼语"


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
    print(f"\nMODULES TESTS: {passed}/{len(tests)} passed")
    if passed != len(tests):
        sys.exit(1)
