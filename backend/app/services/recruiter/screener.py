"""BOSS 招聘助手两段式筛选评分器（纯逻辑，不依赖浏览器）。

阶段 1（stage1_gate）：只用列表字段 + 全部招呼留言做 G1–G6 硬门槛/软例外，0 模型成本。
阶段 2（score_candidate_llm / recompute_result）：仅对粗筛通过者调用 LLM 按岗位权重精评；
  - 证据硬约束：每个维度必须给出在简历原文中可核实的逐字引用（quote），找不到原文证据维度强制 0 分；
  - 扣分后置且由代码确定计算（近两段短任期、双方原文均核实的履历矛盾），不信模型口算总分；
  - 分级 S/A/B/C/D 与星级映射，stage1 为 review 的候选人永不进入自动触达。

业务规则参考：bytedance/agentkit-samples（Apache-2.0）招聘技能的 Must+权重法，
以及 boss-recruit-kit 两段式筛选/原文证据/无证据记 0 的规则思想（MIT，见其 LICENSE 附加说明）。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional

from app.core.json_utils import repair_json_args

from ...schemas.recruit import RecruitJob, default_dimensions_for_kind
from ...schemas.task import AIConfig

CompleteFn = Callable[[str, list[dict], Any, int], Awaitable[str]]

DEGREE_RANK: dict[str, int] = {
    "不限": 0,
    "初中": 1,
    "高中": 2,
    "中专": 2,
    "大专": 3,
    "本科": 4,
    "硕士": 5,
    "博士": 6,
}

REVIEW_RECOMMENDATION_MAP = {
    "S": "contact_first",
    "A": "recommend",
    "B": "review",
    "C": "hold",
    "D": "reject",
}


def normalize_degree(text: Any) -> str:
    s = str(text or "").strip()
    if not s or s in ("-1", "0"):
        return ""
    if "不限" in s:
        return "不限"
    if "博士" in s:
        return "博士"
    if "硕士" in s or "研究生" in s or "MBA" in s.upper() or "EMBA" in s.upper():
        return "硕士"
    if "本科" in s or "学士" in s:
        return "本科"
    if "大专" in s or "专科" in s or "高职" in s:
        return "大专"
    if "中专" in s or "职高" in s or "技校" in s:
        return "中专"
    if "高中" in s:
        return "高中"
    if "初中" in s:
        return "初中"
    return s


def parse_salary_range(text: Any) -> tuple[Optional[float], Optional[float]]:
    """解析期望/岗位薪资文本为 (下限K, 上限K)，单位统一为千元/月。

    支持：15-25K·14薪、20~30K、2-3万、15000-25000、300-500元/天、50-80元/时、面议。
    面议/无法解析返回 (None, None)（由调用方决定不误杀）。
    """
    s = str(text or "").strip()
    if not s or "面议" in s or s.lower() in ("none", "null"):
        return None, None

    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]
    if not nums:
        return None, None
    if len(nums) == 1:
        nums = [nums[0], nums[0]]

    lo, hi = nums[0], nums[1]
    is_day = "/天" in s or "元/天" in s or "每天" in s or "日薪" in s
    is_hour = "/时" in s or "元/时" in s or "/小时" in s or "时薪" in s
    is_wan = "万" in s

    def conv(v: float) -> float:
        if is_hour:
            # 每天 8 小时、每月 21.75 个工作日折算
            return v * 8 * 21.75 / 1000.0
        if is_day:
            return v * 21.75 / 1000.0
        if is_wan:
            return v * 10.0
        if v >= 1000:
            return v / 1000.0
        return v

    k_lo, k_hi = conv(lo), conv(hi)
    if k_lo > k_hi:
        k_lo, k_hi = k_hi, k_lo
    return round(k_lo, 2), round(k_hi, 2)


def parse_years(text: Any) -> Optional[float]:
    """解析候选人工龄/工作年限文本为年数。应届/在校生为 0；空串返回 None（不据此误杀）。"""
    s = str(text or "").strip()
    if not s:
        return None
    if "应届" in s or "在校" in s or "实习" in s and "年" not in s:
        return 0.0
    m = re.search(r"(\d+(?:\.\d+)?)\s*年", s)
    if m:
        if "以内" in s[m.end() : m.end() + 4]:
            val = float(m.group(1))
            return min(val, 0.5) if val >= 1 else 0.5
        return float(m.group(1))
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    return None


def _norm_text(text: Any) -> str:
    s = str(text or "").lower()
    # 去空白和常见中英文标点，使逐字引用对换行/缩进差异宽容，但对内容改动严格
    return re.sub(r"[\s，。、；：！？,.;:?!（）()\[\]【】\"'“”‘’·—…\-|/\\<>《》]+", "", s)


def verify_quote(quote: Any, corpus: str) -> bool:
    """验证 quote 是否为语料中的逐字原文（允许空白/标点差异，长度至少 4 个有效字符）。"""
    if not isinstance(quote, str) or not quote.strip():
        return False
    nq = _norm_text(quote.strip(" 「」“”\"'…"))
    if len(nq) < 4:
        return False
    return nq in _norm_text(corpus)


def _pick(raw: dict, *keys: str) -> Any:
    for k in keys:
        if k in raw and raw[k] not in (None, ""):
            return raw[k]
    return ""


def _tag_names(raw: Any) -> list[str]:
    if isinstance(raw, str):
        return [t.strip() for t in re.split(r"[,，、/|\s]+", raw) if t.strip()]
    out: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                name = item.get("name") or item.get("text") or item.get("label") or item.get("value")
                if isinstance(name, str) and name.strip():
                    out.append(name.strip())
    return out


def _contains_any(text: str, keywords: list[str]) -> list[str]:
    hits = []
    low = (text or "").lower()
    for kw in keywords or []:
        k = str(kw or "").strip()
        if k and k.lower() in low:
            hits.append(k)
    return hits


def normalize_geek_card(raw: dict) -> dict:
    """把接口 geek 对象或 DOM 提取行归一化为粗筛/精评统一使用的卡片字段。"""
    tags = _tag_names(_pick(raw, "skills", "geekTags", "skillTags", "tags", "tagNames"))
    lid = str(_pick(raw, "lid", "lidId") or "")
    jid = str(_pick(raw, "jid", "encryptJobId", "jobId") or "")
    job_id = str(_pick(raw, "job_id", "jobId", "encryptJobId") or "")
    salary = str(_pick(raw, "salary", "salaryDesc", "expectSalary", "expectSalaryDesc") or "")
    degree = normalize_degree(_pick(raw, "degree", "degreeCategory", "degreeDesc", "highestDegree"))
    exp_text = str(_pick(raw, "experience_text", "workYearDesc", "workYearsDesc", "experience", "workExpDesc") or "")
    job_status = str(_pick(raw, "job_status", "jobStatusDesc", "activeStatusDesc", "activeTimeDesc", "jobStatus") or "")
    expect_city = str(_pick(raw, "expect_city", "expectCity", "cityName", "expectLocationName", "locationName") or "")
    expect_pos = str(_pick(raw, "expect_position", "positionName", "expectPosition", "expectPositionName", "expectJob") or "")
    company = str(_pick(raw, "company", "currentCompany", "brandName") or "")
    title = str(_pick(raw, "title", "bossTitle", "currentPosition", "positionTitle") or "")
    school = str(_pick(raw, "school", "schoolName") or "")
    major = str(_pick(raw, "major", "majorName") or "")
    summary = str(_pick(raw, "summary", "geekDesc", "advantage", "geekSummary", "desc", "fullText") or "")
    work_desc = str(_pick(raw, "work_desc", "workExpDesc", "recentWorkDesc") or "")
    full_text = " ".join(x for x in [summary, work_desc, " ".join(tags), str(raw.get("text") or "")] if x).strip()
    chat_status = raw.get("chatStatus", raw.get("hasChatted", raw.get("isChat", raw.get("already_contacted", False))))
    already_contacted = bool(chat_status in (True, 1, "1")) or bool(raw.get("already_contacted") is True)
    friend_id = str(_pick(raw, "friend_id", "friendId", "gid") or "")
    if friend_id and not friend_id.isdigit():
        # 非数字 gid 往往是加密 geekId，不当 friendId 使用
        if not raw.get("friend_id"):
            friend_id = ""

    return {
        "encrypt_geek_id": str(_pick(raw, "encrypt_geek_id", "encryptGeekId", "geekId") or ""),
        "expect_id": str(_pick(raw, "expect_id", "expectId") or ""),
        "friend_id": friend_id,
        "security_id": str(_pick(raw, "security_id", "securityId") or ""),
        "lid": lid,
        "jid": jid,
        "job_id": job_id,
        "name": str(_pick(raw, "name", "geekName", "nickName") or "未知候选人"),
        "age_text": str(_pick(raw, "age_text", "ageDesc", "age") or ""),
        "degree": degree,
        "experience_text": exp_text,
        "job_status": job_status,
        "salary": salary,
        "expect_city": expect_city,
        "expect_position": expect_pos,
        "company": company,
        "title": title,
        "school": school,
        "major": major,
        "skills": tags,
        "summary": summary,
        "full_text": full_text or f"{title} {company} {expect_pos} {school} {major}".strip(),
        "already_contacted": already_contacted,
    }


def job_salary_max_k(job: dict) -> Optional[float]:
    desc = str(job.get("salary_desc") or "")
    _, hi = parse_salary_range(desc)
    return hi


def stage1_gate(
    card: dict,
    must: Optional[dict] = None,
    *,
    job_salary_max: Optional[float] = None,
    already_contacted: bool = False,
) -> dict:
    """阶段 1 列表级粗筛（G1–G6 + 已沟通去重 + 留言软例外）。

    返回字段：
      passed (bool: 非硬淘汰), status ('pass'|'reject'|'review'), reasons[], evidence[],
      soft_exceptions[], degree_relax_applied (bool), degree_deduction (int), field_warnings[]

    注意：卡片里没展示的字段（如搜索卡片未展示年龄/薪资/城市）一律记 field_warnings 不误杀。
    """
    must = must or {}
    enabled = must.get("enabled", True)
    reasons: list[str] = []
    evidence: list[str] = []
    review_reasons: list[str] = []
    review_evidence: list[str] = []
    soft_exceptions: list[str] = []
    field_warnings: list[str] = []
    degree_relax = False
    degree_deduction = 0

    greeting = str(card.get("greeting_text") or "")
    expect_text = " ".join([str(card.get("expect_position") or ""), str(card.get("title") or "")])

    if not enabled:
        if must.get("skip_already_contacted", True) and already_contacted:
            return _stage1_result(False, "reject", ["已沟通过（跳过重复触达）"], [f"候选人ID:{card.get('encrypt_geek_id') or card.get('expect_id') or card.get('cand_key') or ''}"], [], [], False, 0, [])
        return _stage1_result(True, "pass", [], [], [], [], False, 0, [])

    review_kws = must["manual_review_keywords"] if must.get("manual_review_keywords") is not None and "manual_review_keywords" in must else ["薪资可谈", "随时到岗", "可议", "可商量", "期望可谈"]
    soft_hits = _contains_any(greeting, review_kws)
    has_soft_override = bool(soft_hits)

    # 已沟通去重（按 encryptGeekId + 职位由调用方判定传入 already_contacted）
    if must.get("skip_already_contacted", True) and already_contacted:
        reasons.append("已沟通过（按候选人ID+职位去重，跳过）")
        evidence.append(f"encryptGeekId={card.get('encrypt_geek_id', '')} / expectId={card.get('expect_id', '')}")

    # G1 学历
    min_deg = normalize_degree(must.get("min_degree", "")) or "不限"
    cand_deg = normalize_degree(card.get("degree") or "")
    min_rank = DEGREE_RANK.get(min_deg, 0)
    cand_rank = DEGREE_RANK.get(cand_deg, -1)
    if min_rank > 0:
        if not cand_deg:
            field_warnings.append(f"G1：列表未展示学历（要求{min_deg}），未按学历硬淘汰")
        elif cand_rank < min_rank:
            diff = min_rank - cand_rank
            relaxable = bool(must.get("degree_relaxable", True))
            # 大专及以上低一档可放宽（如要求本科、候选人大专）
            if relaxable and diff == 1 and cand_rank >= DEGREE_RANK["大专"]:
                degree_relax = True
                degree_deduction = int(must.get("degree_relax_deduction", 5))
                soft_exceptions.append(f"G1 学历放宽：候选人为{cand_deg}，要求{min_deg}，降级通过并扣 {degree_deduction} 分")
            else:
                reasons.append(f"G1 学历不符：候选人{cand_deg}，要求{min_deg}及以上")
                evidence.append(f"学历：{card.get('degree') or cand_deg}（JD/规则要求：{min_deg}）")

    # G2 正式工作年限
    min_years = float(must.get("min_years", 0) or 0)
    exp_text = str(card.get("experience_text") or "")
    if min_years > 0:
        yrs = parse_years(exp_text)
        if yrs is None:
            field_warnings.append(f"G2：列表未展示工作年限（要求≥{min_years}年），未按年限硬淘汰")
        elif yrs < min_years:
            reasons.append(f"G2 年限不足：候选人 {exp_text}（折合 {yrs:g} 年），要求 ≥{min_years:g} 年正式经验")
            evidence.append(f"工作年限：{exp_text}（要求：≥{min_years:g}年）")

    # G3 期望地域
    cities = [c for c in (must.get("cities") or []) if str(c).strip()]
    exp_city = str(card.get("expect_city") or "")
    if cities:
        if not exp_city:
            field_warnings.append("G3：列表未展示期望城市，未按地域硬淘汰")
        elif not _contains_any(exp_city, cities):
            if has_soft_override:
                review_reasons.append(f"G3 地域待确认：期望 {exp_city}，目标城市 {','.join(cities)}，但留言提到{soft_hits}")
                review_evidence.append(f"期望城市：{exp_city}；留言：「{greeting[:80]}」")
            else:
                reasons.append(f"G3 地域不符：期望城市 {exp_city}，目标 {','.join(cities)}")
                evidence.append(f"期望城市：{exp_city}（目标城市：{','.join(cities)}）")

    # G4 期望薪资
    max_salary = must.get("max_salary_k")
    if max_salary is None or max_salary == "":
        max_salary = job_salary_max
    try:
        budget = float(max_salary) if max_salary is not None else None
    except (TypeError, ValueError):
        budget = None
    if budget and budget > 0:
        sal_text = str(card.get("salary") or "")
        s_lo, s_hi = parse_salary_range(sal_text)
        basis = must.get("salary_gate_basis", "min")
        val = s_hi if basis == "max" else s_lo
        label = "期望上限" if basis == "max" else "期望下限"
        if val is None:
            field_warnings.append("G4：期望薪资为面议或未展示，未按薪资硬淘汰")
        elif val > budget:
            tolerance = budget * float(must.get("salary_float_ratio", 0.1) or 0)
            if has_soft_override:
                review_reasons.append(f"G4 薪资超预算但留言可谈：候选人{sal_text}，预算 {budget:g}K，转人工确认")
                review_evidence.append(f"期望薪资：{sal_text}（预算 ≤{budget:g}K）；留言：「{greeting[:80]}」")
            elif val <= budget + tolerance:
                review_reasons.append(f"G4 薪资小幅超出：{label} {val:g}K，预算 {budget:g}K（在 {float(must.get('salary_float_ratio', 0.1))*100:g}% 容忍上浮内），转人工确认")
                review_evidence.append(f"期望薪资：{sal_text}（预算 ≤{budget:g}K，容忍上浮至 ≤{budget+tolerance:.1f}K）")
            else:
                reasons.append(f"G4 薪资超预算：候选人期望{sal_text}（{label} {val:g}K），预算上限 {budget:g}K")
                evidence.append(f"期望薪资：{sal_text}（预算上限：{budget:g}K）")

    # G5 岗位方向/意向排除词
    excl_kws = _contains_any(expect_text, [str(k) for k in (must.get("exclude_keywords") or [])])
    if excl_kws:
        reasons.append(f"G5 意向排除：候选人意向/当前职位命中排除词 {','.join(excl_kws)}")
        evidence.append(f"意向/当前职位：{expect_text.strip()}（命中排除词：{','.join(excl_kws)}）")
    dirs = [d for d in (must.get("required_directions") or []) if str(d).strip()]
    pos_only = str(card.get("expect_position") or "")
    if dirs and pos_only and not _contains_any(pos_only, dirs):
        reasons.append(f"G5 岗位方向不符：候选人期望职位「{pos_only}」，目标方向 {','.join(dirs)}")
        evidence.append(f"期望职位：{pos_only}（要求方向：{','.join(dirs)}）")

    # G6 求职状态/到岗意愿
    status_text = str(card.get("job_status") or "")
    excl_status_default = ["暂不考虑"] if "exclude_status" not in must or must.get("exclude_status") is None else must["exclude_status"]
    excl_status = _contains_any(status_text, [str(k) for k in excl_status_default])
    if excl_status:
        if has_soft_override:
            review_reasons.append(f"G6 状态待确认：状态为「{status_text}」，但留言表达积极意向（{soft_hits}）")
            review_evidence.append(f"当前状态：{status_text}；留言：「{greeting[:80]}」")
        else:
            reasons.append(f"G6 求职状态排除：「{status_text}」命中排除词 {','.join(excl_status)}")
            evidence.append(f"求职状态：{status_text}")

    if reasons:
        status = "reject"
        passed = False
    elif review_reasons:
        status = "review"
        passed = True
    else:
        status = "pass"
        passed = True

    return _stage1_result(passed, status, reasons, evidence, review_reasons, review_evidence, degree_relax, degree_deduction, field_warnings, soft_exceptions)


def _stage1_result(
    passed: bool,
    status: str,
    reasons: list[str],
    evidence: list[str],
    review_reasons: list[str],
    review_evidence: list[str],
    degree_relax: bool,
    degree_deduction: int,
    field_warnings: list[str],
    soft_exceptions: Optional[list[str]] = None,
) -> dict:
    return {
        "passed": passed,
        "status": status,
        "reasons": reasons,
        "evidence": evidence,
        "review_reasons": review_reasons,
        "review_evidence": review_evidence,
        "soft_exceptions": soft_exceptions or [],
        "degree_relax_applied": degree_relax,
        "degree_deduction": degree_deduction if degree_relax else 0,
        "field_warnings": field_warnings,
    }


# ── 简历数据辅助与语料 ────────────────────────────────────────────────────────


def flatten_resume_json(resume: dict) -> str:
    """把结构化简历 JSON 压成紧凑文本（供 LLM 输入与原文核对语料）。"""
    lines: list[str] = []

    def walk(obj: Any, prefix: str = "") -> None:
        if obj is None:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                if v in (None, "", [], {}):
                    continue
                label = f"{prefix}.{k}" if prefix else str(k)
                if isinstance(v, (dict, list)):
                    walk(v, label)
                else:
                    lines.append(f"{label}: {v}")
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                walk(item, f"{prefix}[{i + 1}]")

    walk(resume)
    return "\n".join(lines)


def build_corpus(resume_text: str, resume_json: dict, card: dict, greeting_text: str = "") -> str:
    parts = [
        resume_text or "",
        flatten_resume_json(resume_json or {}),
        str(card.get("full_text") or ""),
        str(card.get("summary") or ""),
        greeting_text or str(card.get("greeting_text") or ""),
    ]
    return "\n".join(p for p in parts if p)


def _parse_ym(text: str) -> Optional[tuple[int, int]]:
    m = re.search(r"(20\d{2}|19\d{2})\s*[.\-/年]\s*(\d{1,2})", str(text or ""))
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    if 1 <= mo <= 12:
        return y, mo
    return None


def _months_between(start_txt: str, end_txt: str) -> Optional[float]:
    s = _parse_ym(start_txt)
    if not s:
        return None
    if any(k in str(end_txt) for k in ("至今", "现在", "present", "Present", "今")) or not str(end_txt).strip():
        now = datetime.now()
        e = (now.year, now.month)
    else:
        e = _parse_ym(end_txt)
        if not e:
            return None
    months = (e[0] - s[0]) * 12 + (e[1] - s[1])
    return max(0.0, float(months))


def _months_from_desc(desc: str) -> Optional[float]:
    s = str(desc or "")
    y = re.search(r"(\d+)\s*年", s)
    m = re.search(r"(\d+)\s*(?:个月|月)", s)
    if not y and not m:
        return None
    yi = int(y.group(1)) if y else 0
    mi = int(m.group(1)) if m else 0
    return float(yi * 12 + mi)


def extract_work_stints(resume_json: dict) -> list[dict]:
    """提取每段正式工作经历的起止与月数（按最近在前排序）。"""
    works = (resume_json or {}).get("work_experience") or (resume_json or {}).get("geekWorkExpList") or []
    out: list[dict] = []
    for w in works:
        if not isinstance(w, dict):
            continue
        start = str(w.get("start") or w.get("startYearMonStr") or w.get("startDate") or "")
        end = str(w.get("end") or w.get("endYearMonStr") or w.get("endDate") or "至今")
        desc = str(w.get("duration") or w.get("workYearDesc") or "")
        months = _months_from_desc(desc)
        if months is None:
            months = _months_between(start, end)
        s_key = _parse_ym(start) or (0, 0)
        e_key = (datetime.now().year, datetime.now().month) if ("至今" in end or not end) else (_parse_ym(end) or (0, 0))
        out.append(
            {
                "company": str(w.get("company") or ""),
                "position": str(w.get("position") or w.get("positionName") or ""),
                "start": start,
                "end": end,
                "duration_text": desc or (f"{start} - {end}" if start else ""),
                "months": months,
                "_sort": (e_key, s_key),
            }
        )
    out.sort(key=lambda x: x["_sort"], reverse=True)
    for item in out:
        item.pop("_sort", None)
    return out


# ── 权重归一化与分档 ──────────────────────────────────────────────────────────


def normalize_weights(dims: list) -> list[dict]:
    """把维度权重归一化为整数且总和严格等于 100（最大余数法）。"""
    cleaned: list[dict] = []
    for d in dims or []:
        obj = d.dict() if hasattr(d, "dict") else dict(d)
        w = float(obj.get("weight", 0) or 0)
        obj["weight"] = max(0.0, w)
        cleaned.append(obj)
    total = sum(d["weight"] for d in cleaned)
    if not cleaned:
        return []
    if total <= 0:
        each = 100 // len(cleaned)
        for i, d in enumerate(cleaned):
            d["weight"] = each if i < len(cleaned) - 1 else 100 - each * (len(cleaned) - 1)
        return cleaned
    raw = [d["weight"] * 100.0 / total for d in cleaned]
    floors = [int(x) for x in raw]
    rem = 100 - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - floors[i], reverse=True)
    for idx in order[: max(0, rem)]:
        floors[idx] += 1
    for i, d in enumerate(cleaned):
        d["weight"] = int(floors[i])
    return cleaned


def tier_of(score: int, thresholds: Optional[dict] = None) -> str:
    th = thresholds or {}
    s_min = int(th.get("s_min", 80))
    a_min = int(th.get("a_min", 65))
    b_min = int(th.get("b_min", 50))
    c_min = int(th.get("c_min", 35))
    if score >= s_min:
        return "S"
    if score >= a_min:
        return "A"
    if score >= b_min:
        return "B"
    if score >= c_min:
        return "C"
    return "D"


def stars_for_tier(tier: str) -> int:
    return {"S": 5, "A": 4, "B": 3, "C": 2, "D": 1}.get(tier, 1)


def _stars_for_score(score: int, must_passed: bool, th: dict) -> int:
    if not must_passed:
        return 1
    return stars_for_tier(tier_of(score, th))


# ── LLM 评分：Prompt、调用与确定性重算 ────────────────────────────────────────


def _job_dict(job: dict | RecruitJob) -> dict:
    if isinstance(job, dict):
        return job
    return job.dict()


def build_score_prompt(job: dict, card: dict, resume_json: dict, resume_text: str, greeting_text: str = "") -> tuple[str, str]:
    dims = normalize_weights(job.get("dimensions") or default_dimensions_for_kind("general"))
    dim_lines = "\n".join(
        f"- key={d['key']} | {d['name']} | 满分 {d['weight']} 分 | 评分要点：{d.get('description', '')}"
        for d in dims
    )
    system = (
        "你是一位严谨的企业招聘官，负责 BOSS 直聘简历精评。必须遵守以下铁律：\n"
        "1. 严格按给定维度和满分打分，分数在 [0, 满分] 之间，可为整数或 0.5。\n"
        "2. 每个维度的得分档位按满分占比：优秀 0.85–1.0（具体可核实成果支撑）；良好 0.65–0.85（相关但细节薄）；"
        "一般 0.4–0.65（只提概念没有实际成果）；弱 0.15–0.4（一笔带过）；无证据必须 0 分。\n"
        "3. 证据铁律：每个维度必须给 evidence 数组，每项含 source（如「在线简历·工作经历·第2段」）和 quote（简历/留言原文逐字摘录，不得改写或总结）。"
        "没有逐字原文证据支撑的维度 score 必须填 0。\n"
        "4. 技术热词（如 AI/RAG/Agent/大模型）本身不加分，只有写出实际业务交付和落地结果才给高分。\n"
        "5. 履历时间线若有矛盾（起止时间重叠、年限对不上），放进 conflicts 数组并给出 quote_a 和 quote_b 两段原文，绝不自行猜测原因。\n"
        "6. 把在线简历无法验证、需要面试确认的点整理成 3-5 条 interview_questions（面试验证清单）。\n"
        "7. 只输出合法 JSON，不要 Markdown 代码围栏，不要多余解释。\n"
        "输出 JSON 结构：\n"
        '{"dimensions":[{"key":"...","name":"...","score":0,"rationale":"一句话理由","evidence":[{"source":"...","quote":"原文逐字引用"}]}],'
        '"conflicts":[{"reason":"...","quote_a":"原文1","quote_b":"原文2"}],'
        '"strengths":["亮点1"],"risks":["风险点1"],"summary":"不超过80字的总评","interview_questions":["问题1","问题2","问题3"]}'
    )
    cand_brief = {
        "姓名": card.get("name"),
        "学历": card.get("degree"),
        "经验": card.get("experience_text"),
        "期望职位": card.get("expect_position"),
        "期望城市": card.get("expect_city"),
        "期望薪资": card.get("salary"),
        "当前公司": card.get("company"),
        "当前职位": card.get("title"),
        "学校": card.get("school"),
        "专业": card.get("major"),
        "活跃/求职状态": card.get("job_status"),
        "技能标签": card.get("skills"),
    }
    user = (
        f"【招聘职位】{job.get('name', '')}（工作城市：{job.get('city', '') or '未注明'}，薪资：{job.get('salary_desc', '') or '未注明'}）\n"
        f"【职位 JD】\n{(job.get('jd_text') or '')[:8000]}\n\n"
        f"【评分维度与满分】\n{dim_lines}\n\n"
        f"【列表卡片信息】\n{json.dumps(cand_brief, ensure_ascii=False)}\n\n"
        f"【候选人全部招呼留言（可能分多条，已按顺序拼接）】\n{(greeting_text or card.get('greeting_text') or '')[:4000]}\n\n"
        f"【在线简历正文】\n{(resume_text or flatten_resume_json(resume_json))[:22000]}\n"
    )
    return system, user


def _extract_json_obj(raw: str) -> Optional[dict]:
    if not raw:
        return None
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    obj = repair_json_args(s)
    if isinstance(obj, dict):
        return obj
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        obj = repair_json_args(m.group(0))
        if isinstance(obj, dict):
            return obj
    return None


def recompute_result(job: dict, stage1: dict, llm_raw: dict, corpus: str, resume_json: dict) -> dict:
    """对 LLM 原始 JSON 做证据核验、扣分与总分的确定性重算（纯函数）。"""
    th = job.get("thresholds") or {}
    dims_cfg = normalize_weights(job.get("dimensions") or default_dimensions_for_kind("general"))
    raw_dims = llm_raw.get("dimensions") if isinstance(llm_raw, dict) else []
    if not isinstance(raw_dims, list):
        raw_dims = []
    by_key: dict[str, dict] = {}
    by_name: dict[str, dict] = {}
    for d in raw_dims:
        if not isinstance(d, dict):
            continue
        if d.get("key"):
            by_key[str(d["key"])] = d
        if d.get("name"):
            by_name[str(d["name"])] = d

    out_dims: list[dict] = []
    sum_scores = 0
    missing_evidence_notes: list[str] = []
    for cfg in dims_cfg:
        key = cfg["key"]
        max_w = int(cfg["weight"])
        item = by_key.get(key) or by_name.get(cfg["name"]) or {}
        try:
            sc = float(item.get("score", 0) or 0)
        except (TypeError, ValueError):
            sc = 0.0
        sc = max(0.0, min(float(max_w), sc))
        score_int = int(round(sc))

        raw_ev = item.get("evidence") or []
        if isinstance(raw_ev, str):
            raw_ev = [{"source": "简历原文", "quote": raw_ev}]
        ev_list: list[dict] = []
        verified_count = 0
        for e in raw_ev[:4]:
            if isinstance(e, str):
                q, src = e, "简历/留言原文"
            elif isinstance(e, dict):
                q, src = str(e.get("quote") or ""), str(e.get("source") or "简历/留言原文")
            else:
                continue
            ok = verify_quote(q, corpus)
            if ok:
                verified_count += 1
            ev_list.append({"source": src, "quote": q[:300], "verified": ok})

        evidence_ok = verified_count > 0
        note = ""
        if score_int > 0 and not evidence_ok:
            note = "无简历原文证据支撑，按证据铁律强制记 0 分"
            missing_evidence_notes.append(f"{cfg['name']}：{note}")
            score_int = 0
        elif not evidence_ok and score_int == 0:
            note = "无原文证据，记 0 分"

        sum_scores += score_int
        out_dims.append(
            {
                "key": key,
                "name": cfg["name"],
                "max": max_w,
                "score": score_int,
                "rationale": str(item.get("rationale") or "")[:300],
                "evidence": ev_list,
                "evidence_ok": evidence_ok,
                "note": note,
            }
        )

    # 确定性扣分项（全部可复核）
    deductions: list[dict] = []
    risk_flags: list[str] = []
    if stage1.get("degree_relax_applied") and int(stage1.get("degree_deduction", 0) or 0) > 0:
        deductions.append(
            {
                "reason": "G1 学历放宽降档",
                "points": int(stage1["degree_deduction"]),
                "evidence": [f"学历：{(resume_json.get('basic') or {}).get('degree') or '见候选人卡片'}"],
            }
        )

    stints = extract_work_stints(resume_json)
    short_pen = int(job.get("short_stint_penalty", 10) or 0)
    if len(stints) >= 2 and stints[0]["months"] is not None and stints[1]["months"] is not None:
        if stints[0]["months"] < 12 and stints[1]["months"] < 12 and short_pen > 0:
            s0 = stints[0]["duration_text"] or f"{stints[0]['company']} {stints[0]['start']}-{stints[0]['end']}"
            s1 = stints[1]["duration_text"] or f"{stints[1]['company']} {stints[1]['start']}-{stints[1]['end']}"
            deductions.append(
                {
                    "reason": "近两段正式工作经历每段均不足 12 个月（稳定性扣分）",
                    "points": short_pen,
                    "evidence": [f"最近一段：{stints[0]['company']} {s0}", f"上一段：{stints[1]['company']} {s1}"],
                }
            )

    conflicts = llm_raw.get("conflicts") or []
    conflict_pen = int(job.get("conflict_penalty", 15) or 0)
    conflict_applied = False
    if isinstance(conflicts, list):
        for c in conflicts[:5]:
            if not isinstance(c, dict):
                continue
            qa, qb = str(c.get("quote_a") or ""), str(c.get("quote_b") or "")
            reason = str(c.get("reason") or "履历时间线疑似矛盾")[:200]
            if verify_quote(qa, corpus) and verify_quote(qb, corpus):
                risk_flags.append(f"履历矛盾（双方原文已核实，转人工复核）：{reason}")
                if not conflict_applied and conflict_pen > 0:
                    deductions.append(
                        {
                            "reason": f"履历时间线矛盾（{reason}）",
                            "points": conflict_pen,
                            "evidence": [f"原文A：{qa}", f"原文B：{qb}"],
                        }
                    )
                    conflict_applied = True
            else:
                risk_flags.append(f"待核实疑点（证据不足未扣分）：{reason}")

    for r in (llm_raw.get("risks") or [])[:5]:
        s = str(r).strip()[:150]
        if s and s not in risk_flags:
            risk_flags.append(s)
    for note in missing_evidence_notes[:3]:
        risk_flags.append(note)
    for w in (stage1.get("field_warnings") or [])[:3]:
        risk_flags.append(w)

    sum_ded = sum(int(d["points"]) for d in deductions)
    total = max(0, min(100, sum_scores - sum_ded))
    must_passed = bool(stage1.get("passed", True))
    stage1_status = stage1.get("status", "pass")

    if not must_passed or stage1_status == "reject":
        tier = "D"
        total = 0
        rec = "reject"
        stars = 1
    else:
        tier = tier_of(total, th)
        stars = stars_for_tier(tier)
        rec = REVIEW_RECOMMENDATION_MAP.get(tier, "review")
        if stage1_status == "review":
            rec = "review"
            flag = "命中粗筛人工复核条件，只允许人工确认后触达（禁止自动打招呼）"
            if flag not in risk_flags:
                risk_flags.append(flag)

    strengths = [str(s)[:120] for s in (llm_raw.get("strengths") or [])[:5] if str(s).strip()]
    iq = [str(s)[:200] for s in (llm_raw.get("interview_questions") or [])[:6] if str(s).strip()]

    return {
        "scored_by": "llm",
        "must_passed": must_passed,
        "stage1_status": stage1_status,
        "stage1_reasons": stage1.get("reasons") or [],
        "stage1_review_reasons": stage1.get("review_reasons") or [],
        "total_score": total,
        "raw_sum_scores": sum_scores,
        "sum_deductions": sum_ded,
        "stars": stars,
        "tier": tier,
        "recommendation": rec,
        "dimensions": out_dims,
        "deductions": deductions,
        "strengths": strengths,
        "risk_flags": risk_flags,
        "summary": str(llm_raw.get("summary") or "").strip()[:300],
        "interview_questions": iq,
    }


def stage1_rejected_result(job: dict, stage1: dict) -> dict:
    """粗筛硬淘汰结果（0 模型成本，不跑 LLM）。"""
    all_reasons = list(stage1.get("reasons") or [])
    return {
        "scored_by": "rules",
        "must_passed": False,
        "stage1_status": "reject",
        "stage1_reasons": all_reasons,
        "stage1_review_reasons": [],
        "total_score": 0,
        "raw_sum_scores": 0,
        "sum_deductions": 0,
        "stars": 1,
        "tier": "D",
        "recommendation": "reject",
        "dimensions": [],
        "deductions": [],
        "strengths": [],
        "risk_flags": all_reasons + list(stage1.get("evidence") or []),
        "summary": "；".join(all_reasons) or "未通过粗筛硬门槛",
        "interview_questions": [],
    }


# ── 0 模型成本的规则预估分（关闭 LLM 或粗筛报告模式） ─────────────────────────


_SKILL_DICT = [
    "Python", "Java", "C++", "C#", "Go", "Golang", "JavaScript", "TypeScript", "Vue", "React", "Angular",
    "Node.js", "Spring", "SpringBoot", "Django", "Flask", "FastAPI", "MySQL", "PostgreSQL", "Oracle", "SQL",
    "Redis", "MongoDB", "Kafka", "RabbitMQ", "Docker", "Kubernetes", "K8s", "Linux", "Git", "CI/CD", "Jenkins",
    "AWS", "Azure", "阿里云", "腾讯云", "微服务", "分布式", "高并发", "Redis", "Elasticsearch", "ES",
    "PyTorch", "TensorFlow", "机器学习", "深度学习", "NLP", "CV", "大模型", "LLM", "RAG", "Agent", "微调",
    "Figma", "Sketch", "Photoshop", "CAD", "SolidWorks", "AutoCAD", "PLC", "财务", "会计", "税务", "审计",
    "HRBP", "招聘", "薪酬", "绩效", "销售", "客户开发", "渠道", "大客户", "运营", "用户增长", "新媒体",
    "产品经理", "需求分析", "原型设计", "项目管理", "PMP", "供应链", "采购", "物流", "跨境电商", "Amazon",
]


def extract_jd_skills(jd_text: str, job_name: str = "") -> list[str]:
    hay = f"{job_name}\n{jd_text}".lower()
    found: list[str] = []
    for kw in _SKILL_DICT:
        k = kw.lower()
        if k in hay and kw not in found:
            # 避免短英文单词误匹配长单词内部（如 go in logo）——对纯英文技能做边界检查
            if re.search(r"[a-zA-Z]", kw) and re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", hay) is None:
                continue
            found.append(kw)
    # 中文岗位名补充
    for tok in re.split(r"[\s/、，,（）()]+", job_name or ""):
        if 2 <= len(tok) <= 8 and tok not in found:
            found.append(tok)
    return found[:15]


def rule_prescore(job: dict, card: dict, stage1: dict, resume_text: str = "") -> dict:
    """无 LLM 时的透明规则预估分（标记 scored_by='rule_heuristic'）。"""
    th = job.get("thresholds") or {}
    dims_cfg = normalize_weights(job.get("dimensions") or default_dimensions_for_kind("general"))
    hay = f"{card.get('full_text', '')} {card.get('skills', [])} {resume_text}".lower()
    skills = extract_jd_skills(job.get("jd_text", ""), job.get("name", ""))
    hits = [s for s in skills if s.lower() in hay]
    overlap = (len(hits) / max(1, min(len(skills), 5))) if skills else 0.6
    overlap = max(0.15, min(1.0, overlap))

    yrs = parse_years(card.get("experience_text")) or 0.0
    min_y = float((job.get("must") or {}).get("min_years", 1) or 1)
    exp_ratio = max(0.2, min(1.0, yrs / max(min_y, 2.0))) if yrs else 0.3

    deg_ratio = 0.9 if stage1.get("degree_relax_applied") else (0.85 if card.get("degree") else 0.6)
    city_sal_ratio = 0.9 if not stage1.get("field_warnings") else 0.75
    act_ratio = 0.95 if any(k in str(card.get("job_status") or "") for k in ("活跃", "在线", "今日")) else 0.65

    out_dims = []
    raw_sum = 0
    for d in dims_cfg:
        k = d["key"]
        max_w = int(d["weight"])
        if k in ("skill_match", "tech_stack", "algo_ability"):
            ratio = overlap
        elif k in ("project_impact", "project_exp", "proj_paper", "exp_result"):
            ratio = max(0.25, min(1.0, overlap * 0.6 + exp_ratio * 0.4))
        elif k in ("experience_relevance",):
            ratio = exp_ratio
        elif k == "education":
            ratio = deg_ratio
        elif k == "activity_willingness":
            ratio = act_ratio
        else:
            ratio = city_sal_ratio
        sc = int(round(max_w * ratio))
        raw_sum += sc
        out_dims.append(
            {
                "key": k,
                "name": d["name"],
                "max": max_w,
                "score": sc,
                "rationale": f"规则预估（关键词命中 {len(hits)} 个）" if "skill" in k or "tech" in k else "基于列表卡片字段的规则预估",
                "evidence": [{"source": "候选人卡片", "quote": card.get("skills") and "、".join(card["skills"][:5]) or str(card.get("degree") or card.get("experience_text") or "")[:60], "verified": True}],
                "evidence_ok": True,
                "note": "规则预估分，未经 LLM 精评",
            }
        )
    pen = int(stage1.get("degree_deduction", 0) or 0)
    total = max(0, min(100, raw_sum - pen))
    must_passed = bool(stage1.get("passed", True))
    if not must_passed:
        total, tier, stars, rec = 0, "D", 1, "reject"
    else:
        tier = tier_of(total, th)
        stars = stars_for_tier(tier)
        rec = REVIEW_RECOMMENDATION_MAP[tier]
        if stage1.get("status") == "review":
            rec = "review"
    return {
        "scored_by": "rule_heuristic",
        "must_passed": must_passed,
        "stage1_status": stage1.get("status", "pass"),
        "stage1_reasons": stage1.get("reasons") or [],
        "stage1_review_reasons": stage1.get("review_reasons") or [],
        "total_score": total,
        "raw_sum_scores": raw_sum,
        "sum_deductions": pen,
        "stars": stars,
        "tier": tier,
        "recommendation": rec,
        "dimensions": out_dims,
        "deductions": ([{"reason": "G1 学历放宽降档", "points": pen}] if pen else []),
        "strengths": (["技能匹配：" + "、".join(hits[:5])] if hits else []),
        "risk_flags": (["当前为规则预估分（未开启 LLM 精评），仅供参考"] + list(stage1.get("field_warnings") or [])),
        "summary": f"规则预估分 {total}，命中技能：{('、'.join(hits[:5]) or '未明显命中')}",
        "interview_questions": [],
    }


# ── 默认 LLM 调用与容错重试 ───────────────────────────────────────────────────


async def default_complete(system: str, messages: list[dict], ai_config: Optional[AIConfig], max_tokens: int, source: str = "hr_screen") -> str:
    from ...services.provider_core import complete_response, complete_response_with_provider
    from ...services.provider_settings import load_settings

    provider = (ai_config.provider if ai_config and ai_config.provider else "") or ""
    model = (ai_config.model if ai_config and ai_config.model else "") or ""

    # NewTaskModal / AIConfig 的 provider 默认值是 "deepseek"（历史兼容值）：
    # 如果用户没有在招聘页显式选择模型，则优先用「模型管理」里当前激活的 provider（支持 cloud:/custom:）。
    explicit = bool(provider and (provider.startswith("cloud:") or provider.startswith("custom")))
    if not explicit:
        settings = load_settings()
        cur = settings.get("provider", "")
        if cur and (cur.startswith("cloud:") or cur.startswith("custom")):
            provider = cur
            model = settings.get("model", "") or model
        else:
            return await complete_response(system, messages, source=source)

    return await complete_response_with_provider(provider, model, system, messages, max_tokens=max_tokens, source=source)


async def score_candidate_llm(
    job: dict,
    card: dict,
    resume_json: dict,
    resume_text: str,
    ai_config: Optional[AIConfig],
    greeting_text: str = "",
    complete_fn: Optional[Callable[..., Awaitable[str]]] = None,
) -> dict:
    system, user = build_score_prompt(job, card, resume_json, resume_text, greeting_text)
    corpus = build_corpus(resume_text, resume_json, card, greeting_text)
    fn = complete_fn or default_complete

    last_err = ""
    for attempt in range(2):
        prompt_user = user if attempt == 0 else user + f"\n\n注意：上一次输出解析失败（{last_err}），这次请只输出严格合法的 JSON 对象。"
        try:
            raw = await fn(system, [{"role": "user", "content": prompt_user}], ai_config, 4096)
            obj = _extract_json_obj(raw)
            if obj and isinstance(obj.get("dimensions"), list) and obj["dimensions"]:
                return recompute_result(job, card.get("_stage1") or {"passed": True, "status": "pass"}, obj, corpus, resume_json)
            last_err = "返回中未找到有效 dimensions 数组"
        except Exception as exc:  # 网络/额度/JSON 错误
            last_err = str(exc)[:200]
            if attempt == 0:
                continue
    raise RuntimeError(f"AI 简历精评失败（已重试 1 次）：{last_err}")


async def generate_job_profile(
    jd_text: str,
    job_name: str = "",
    ai_config: Optional[AIConfig] = None,
    complete_fn: Optional[Callable[..., Awaitable[str]]] = None,
) -> dict:
    """根据 JD 生成「人才画像」草案：岗位分类、Must 粗筛规则与加权维度（字节 jd-optimization 思路）。"""
    fn = complete_fn or default_complete
    system = (
        "你是资深招聘负责人。请把给定招聘 JD 拆解为「显性要求 + 隐性筛选规则」，只输出合法 JSON：\n"
        '{"job_kind":"tech|ai|function|general 四选一",'
        '"city":"工作城市（没有则空串）","salary_desc":"薪资范围（没有则空串）",'
        '"min_degree":"大专|本科|硕士|不限","min_years":0,'
        '"direction_keywords":["核心方向词1","方向词2"],'
        '"dimensions":[{"key":"英文短key","name":"中文维度名","weight":整数满分,"description":"这个维度考察什么"}],'
        '"interview_focus":["建议面试重点核实的问题1","问题2","问题3"]}\n'
        "要求：dimensions 4-7 个，weight 之和必须等于 100；技术栈/项目成果权重要高；"
        "min_degree 和 min_years 只从 JD 明确写出的硬性要求提取，JD 没写就填 不限 / 0。"
    )
    user = f"【职位名称】{job_name}\n【JD 正文】\n{jd_text[:12000]}"
    raw = await fn(system, [{"role": "user", "content": user}], ai_config, 3000)
    obj = _extract_json_obj(raw) or {}
    kind = str(obj.get("job_kind") or "general")
    if kind not in ("tech", "ai", "function", "general"):
        kind = "general"
    dims = obj.get("dimensions") if isinstance(obj.get("dimensions"), list) and obj.get("dimensions") else default_dimensions_for_kind(kind)
    dims_norm = normalize_weights(dims)

    min_deg = normalize_degree(obj.get("min_degree")) or "不限"
    try:
        min_y = max(0.0, min(50.0, float(obj.get("min_years") or 0)))
    except (TypeError, ValueError):
        min_y = 0.0
    dirs = [str(x).strip() for x in (obj.get("direction_keywords") or []) if str(x).strip()][:6]
    focus = [str(x).strip()[:200] for x in (obj.get("interview_focus") or []) if str(x).strip()][:5]

    return {
        "job_kind": kind,
        "city": str(obj.get("city") or "")[:50],
        "salary_desc": str(obj.get("salary_desc") or "")[:50],
        "must_suggestion": {
            "min_degree": min_deg,
            "min_years": min_y,
            "required_directions": dirs,
        },
        "dimensions": dims_norm,
        "interview_focus": focus,
    }


async def generate_opener(
    job: dict,
    card: dict,
    resume_data: dict,
    ai_config: Optional[AIConfig] = None,
    complete_fn: Optional[Callable[..., Awaitable[str]]] = None,
) -> str:
    """生成招聘者首次打招呼文案。默认走职位模板；job.auto_greeting=True 时由 AI 结合简历亮点生成。"""
    template = job.get("greeting_template") or (
        "您好，看到您在{direction}方面的经历，和我们{job}比较匹配。方便发一份简历过来吗？我这边可以同步看下细节。"
    )
    direction = (card.get("expect_position") or card.get("title") or "相关领域").strip() or "相关领域"
    fallback = template.replace("{direction}", direction).replace("{job}", job.get("name", "") or "在招岗位")

    if not job.get("auto_greeting"):
        return fallback[:200]

    fn = complete_fn or default_complete
    system = (
        "你是企业招聘者，给 BOSS 候选人写第一条招呼消息。要求：\n"
        "1. 一两句话，不超过 90 字；一句真实具体的认可（来自对方经历，不吹嘘），加一个明确、低门槛的请求。\n"
        "2. 只提一个问题/请求；开场白不要追问到岗时间、不要压薪、不要发外链。\n"
        "3. 只输出纯文本招呼语，不要引号和解释。"
    )
    user = (
        f"在招岗位：{job.get('name', '')}（{job.get('city', '')}）\n"
        f"岗位亮点/JD 摘要：{(job.get('jd_text') or '')[:800]}\n"
        f"候选人方向：{direction}，公司：{card.get('company', '')}，职位：{card.get('title', '')}\n"
        f"候选人简历摘要：{flatten_resume_json(resume_data)[:1200] or (resume_text_safe(card))[:600]}\n"
        f"默认参考话术：{fallback}"
    )
    try:
        raw = await fn(system, [{"role": "user", "content": user}], ai_config, 300)
        text = raw.strip().strip('"“”')
        if 8 <= len(text) <= 120 and "http" not in text.lower():
            return text
    except Exception:
        pass
    return fallback[:200]


def resume_text_safe(card: dict) -> str:
    return str(card.get("full_text") or card.get("summary") or "")
