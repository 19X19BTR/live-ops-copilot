"""归因：把 GMV 变化拆成流量 × 转化率 × 客单价三个因子。

原理：GMV = UV × CVR × AOV，取对数后可加：
    ln GMV = ln UV + ln CVR + ln AOV
所以 Δln GMV 天然等于三个 Δln 之和，可以直接当作各因子贡献。

退化：任一因子 ≤ 0（数据异常）时改用绝对差分 ΔX × 其他因子，并标注 method="absolute"。
"""
from __future__ import annotations

import math

FACTORS = (("UV", "uv", "流量"), ("CVR", "conversion_rate", "转化率"), ("AOV", "avg_order_value", "客单价"))


def _safe_log_ratio(new: float, old: float) -> float | None:
    if new <= 0 or old <= 0:
        return None
    return math.log(new / old)


def decompose(current: dict, base: dict) -> dict:
    """current 相对 base 的归因。current/base 都是 metrics.compute 的结果。"""
    current_gmv = float(current.get("gmv") or 0)
    base_gmv = float(base.get("gmv") or 0)

    if base_gmv <= 0:
        return {
            "method": "none",
            "base": base.get("session_id", ""),
            "delta_pct": 0.0,
            "factors": [],
            "note": "基准场 GMV 为 0，无法做归因",
        }

    delta_pct = current_gmv / base_gmv - 1
    if abs(delta_pct) < 1e-9:
        return {
            "method": "none",
            "base": base.get("session_id", ""),
            "delta_pct": 0.0,
            "factors": [],
            "note": "两场 GMV 相同，没有变化可拆",
        }

    log_terms = {}
    degraded = False
    for _name, key, _label in FACTORS:
        term = _safe_log_ratio(float(current.get(key) or 0), float(base.get(key) or 0))
        if term is None:
            degraded = True
            break
        log_terms[key] = term

    if not degraded:
        total_log = sum(log_terms.values())
        factors = []
        for name, key, label in FACTORS:
            share = log_terms[key] / total_log if total_log else 0.0
            factors.append({
                "name": name,
                "label": label,
                "contrib_pt": round(share * delta_pct * 100, 2),
                "delta_log": round(log_terms[key], 6),
            })
        return {"method": "log", "base": base.get("session_id", ""),
                "delta_pct": round(delta_pct, 4), "factors": factors}

    # 绝对差分：ΔX × 其他因子（用基准场的其他因子）
    factors = []
    for name, key, label in FACTORS:
        new = float(current.get(key) or 0)
        old = float(base.get(key) or 0)
        others = 1.0
        for _n2, k2, _l2 in FACTORS:
            if k2 != key:
                others *= float(base.get(k2) or 0)
        contribution = (new - old) * others
        factors.append({
            "name": name,
            "label": label,
            "contrib_pt": round((contribution / base_gmv) * 100, 2),
            "delta_abs": round(new - old, 4),
        })
    return {"method": "absolute", "base": base.get("session_id", ""),
            "delta_pct": round(delta_pct, 4), "factors": factors,
            "note": "存在 0 值因子，已退化为绝对差分法"}


def biggest_factor(attribution: dict) -> dict | None:
    """贡献最大的因子（按绝对值），用于一句话结论。"""
    factors = attribution.get("factors") or []
    if not factors:
        return None
    return max(factors, key=lambda f: abs(f.get("contrib_pt", 0)))


def summarize(attribution: dict) -> str:
    """人话结论，例如：『GMV 下降 36.1%，主要来自流量（-28.0pt）』。"""
    delta = attribution.get("delta_pct", 0.0)
    direction = "增长" if delta > 0 else "下降"
    worst = biggest_factor(attribution)
    if not worst:
        return attribution.get("note") or "没有可归因的变化"
    return (f"GMV {direction} {abs(delta) * 100:.1f}%，"
            f"主要来自{worst['label']}（{worst['contrib_pt']:+.1f}pt）")
