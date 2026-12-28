"""跨平台通用本地筛选工具：黑名单、薪资下限解析（K/月）、城市文本匹配。

各平台 URL 薪资/城市编码体系不同，本地按卡片文本再过滤一层是确定性的兜底，
不依赖第三方编码字典也能保证「不低于期望月薪」「不投错城市」。
"""
from __future__ import annotations

import re
from typing import List, Optional


def matches_blacklist(text: str, keywords: List[str]) -> bool:
    t = (text or "").lower()
    return any(k.strip().lower() in t for k in (keywords or []) if k and k.strip())


def parse_salary_range_k(text: str) -> Optional[tuple[float, float]]:
    """把常见薪资文案解析成 (下限K/月, 上限K/月)，解析失败（如面议）返回 None。

    支持：15-25K、15k-25k·14薪、1.5-2.5万、2万-3万、8千-1.2万、6-8千、年薪20-40万。
    """
    s = (text or "").strip()
    if not s or "面议" in s:
        return None
    # 统一小数点/连接符
    s = s.replace("－", "-").replace("—", "-").replace("~", "-").replace("～", "-").replace("至", "-")
    is_annual = ("年" in s and ("薪" in s or "万" in s)) and not ("/月" in s or "·月" in s)

    # 形如 A-B + 单位（单位可挂在 A 后、B 后或两端都挂）
    m = re.search(r"(\d+(?:\.\d+)?)\s*(万|千|[kK])?\s*-\s*(\d+(?:\.\d+)?)\s*(万|千|[kK])?", s)
    if m:
        a, b = float(m.group(1)), float(m.group(3))
        unit_a, unit_b = m.group(2) or "", m.group(4) or ""
        unit = unit_b or unit_a
        lo, hi = _to_k(a, unit_a or unit), _to_k(b, unit)
    else:
        # 形如 15K以上 / 20K起
        m2 = re.search(r"(\d+(?:\.\d+)?)\s*(万|千|[kK])\s*(?:以上|起|\+)", s)
        if not m2:
            return None
        lo = hi = _to_k(float(m2.group(1)), m2.group(2))
    if lo > hi:
        lo, hi = hi, lo
    if is_annual:
        lo, hi = lo / 12.0, hi / 12.0
    return (round(lo, 2), round(hi, 2))


def _to_k(val: float, unit: str) -> float:
    if unit == "万":
        return val * 10.0
    if unit == "千":
        return val
    # 纯数字默认按 K 处理（若数值极小 <1.5 且无单位，多半是万）
    if not unit and val < 1.5:
        return val * 10.0
    return val


def meets_min_salary(salary_text: str, min_salary_k: Optional[int]) -> bool:
    """最低月薪过滤：面议/解析失败时不误杀（与 BOSS 现有口径一致）。"""
    if not min_salary_k or min_salary_k <= 0:
        return True
    rng = parse_salary_range_k(salary_text)
    if rng is None:
        return True
    return rng[0] >= min_salary_k


def city_text_matches(area_text: str, target_city: Optional[str]) -> bool:
    """卡片工作地与目标城市是否匹配（目标为空/全国则恒真）。

    area_text 例：「深圳-南山区」「上海」「深圳·南山」。
    """
    t = (target_city or "").strip().removesuffix("市")
    if not t or t == "全国" or t.isdigit():
        return True
    area = (area_text or "").strip()
    if not area:
        return False
    return t in area
