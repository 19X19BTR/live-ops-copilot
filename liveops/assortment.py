"""排品建议：在约束下给出下一场的货盘顺序。

约束（来自需求 FR-5）：
1. 低/中/高三个价格带各至少 1 个
2. 单品净贡献占比 ≤ 45%（防止押注单品）
3. 退款率 ≥ 30% 的品不入选（卖了也留不住钱）
4. 选出 N 个

算法：打分后两阶段贪心（先保价格带覆盖，再按分数填充）。
为什么不是最优解：SKU 数量小、约束简单，贪心结果可解释——每个品都能说出为什么进。
"""
from __future__ import annotations

from .metrics import price_band

BANDS = ("低", "中", "高")
DEFAULT_QTY_ESTIMATE = 5          # 预估每 SKU 可售件数（库存足够时）
DEFAULT_MAX_SHARE = 0.45
DEFAULT_MAX_REFUND_RATE = 0.30


def score_candidate(product: dict, history: dict | None) -> dict:
    """给候选 SKU 打分：期望净贡献 = 均价 × 可售估计 × (1 - 退款率)。"""
    history = history or {}
    aov = float(history.get("aov") or 0)
    if aov <= 0:
        # 没有历史数据的新品，用成本反推一个保守值
        aov = float(product.get("cost") or 0) * 1.8
    stock = int(product.get("stock") or 0)
    qty = min(stock, DEFAULT_QTY_ESTIMATE)
    refund_rate = float(history.get("refund_rate") or 0)
    expected_gmv = aov * qty
    net = expected_gmv * (1 - refund_rate)
    band = product.get("price_band") or price_band(aov or float(product.get("cost") or 0))
    return {
        "name": product.get("name", ""),
        "category": product.get("category", "未分类"),
        "band": band,
        "aov": round(aov, 2),
        "stock": stock,
        "qty_estimate": qty,
        "refund_rate": round(refund_rate, 4),
        "expected_gmv": round(expected_gmv, 2),
        "score": round(net, 2),
        "has_history": bool(history),
    }


def build_plan(products: list[dict], history: dict[str, dict], *,
               pick: int = 5, max_share: float = DEFAULT_MAX_SHARE,
               max_refund_rate: float = DEFAULT_MAX_REFUND_RATE,
               bands: tuple[str, ...] = BANDS) -> dict:
    """生成排品建议。products 为货盘行，history 为 {商品名: 历史表现}。"""
    candidates = [score_candidate(p, history.get(p.get("name", ""))) for p in products]
    candidates = [c for c in candidates if c["stock"] > 0 and c["score"] > 0]
    violations: list[str] = []

    if pick < len(bands):
        return _infeasible(candidates, violations + [
            f"要选的品数 {pick} 少于价格带数量 {len(bands)}，无法保证每档覆盖"
        ])

    # 退款率过高的直接剔除（但要告诉用户剔了谁）
    filtered, dropped = [], []
    for candidate in candidates:
        if candidate["refund_rate"] >= max_refund_rate:
            dropped.append(candidate["name"])
        else:
            filtered.append(candidate)
    if dropped:
        violations.append(f"以下 SKU 退款率 ≥ {max_refund_rate:.0%}，未纳入：{'、'.join(dropped)}")

    if len(filtered) < pick:
        return _infeasible(filtered, violations + [
            f"可用 SKU 只有 {len(filtered)} 个，选不出 {pick} 个"
        ])

    # 阶段一：每个价格带先取分最高的
    picks: list[dict] = []
    used: set[str] = set()
    for band in bands:
        pool = [c for c in filtered if c["band"] == band and c["name"] not in used]
        if not pool:
            continue
        best = max(pool, key=lambda c: c["score"])
        picks.append(best)
        used.add(best["name"])

    missing_bands = [b for b in bands if not any(p["band"] == b for p in picks)]
    if missing_bands:
        violations.append(f"以下价格带没有可用 SKU：{'、'.join(missing_bands)}")

    # 阶段二：按分数补充，同品类做 10% 惩罚（避免整盘都是同一种货）
    remaining = [c for c in filtered if c["name"] not in used]

    # 函数工厂放在循环外：闭包捕获的是参数而不是循环变量，
    # 既避开 B023（不绑定循环变量），也避开 B006（可变默认参数）
    def _make_adjuster(picked: frozenset):
        def adjusted(c: dict) -> float:
            return c["score"] * (0.9 if c["category"] in picked else 1.0)
        return adjusted

    while len(picks) < pick and remaining:
        picked_categories = {p["category"] for p in picks}
        adjusted = _make_adjuster(frozenset(picked_categories))
        remaining.sort(key=adjusted, reverse=True)
        candidate = remaining.pop(0)
        trial = picks + [candidate]
        if _max_share(trial) > max_share + 1e-9:
            continue
        picks.append(candidate)
        used.add(candidate["name"])

    # 收缩：如果超了人数上限，从分数最低的开始删（不破坏价格带覆盖）
    picks.sort(key=lambda c: c["score"], reverse=True)
    while len(picks) > pick:
        picks.pop()

    share = _shares(picks)
    if _max_share(picks) > max_share + 1e-9:
        violations.append(f"候选组合里单品占比超过 {max_share:.0%}，已尽量分散")

    feasible = len(picks) == pick and not missing_bands and _max_share(picks) <= max_share + 1e-9
    relaxation = None
    if not feasible and picks:
        actual_max = _max_share(picks)
        tips = []
        if actual_max > max_share + 1e-9:
            tips.append(f"把单品占比上限从 {max_share:.0%} 放宽到 {actual_max:.0%} 以上")
        if len(picks) < pick:
            tips.append(f"把选品数量从 {pick} 降到 {len(picks)}，或补充更多同价格带候选")
        if missing_bands:
            tips.append(f"补货到{'、'.join(missing_bands)}价格带，或允许缺档")
        relaxation = {"suggestions": tips, "max_share_actual": round(actual_max, 4)}

    return {
        "feasible": feasible,
        "picks": [
            {
                **{k: p[k] for k in ("name", "category", "band", "aov", "refund_rate", "score")},
                "share": round(share.get(p["name"], 0.0), 4),
                "reason": _reason(p, share.get(p["name"], 0.0)),
                "order": index + 1,
            }
            for index, p in enumerate(picks)
        ],
        "price_bands": {band: sum(1 for p in picks if p["band"] == band) for band in bands},
        "candidates": len(candidates),
        "violations": violations,
        "relaxation": relaxation,
        "constraints": {"pick": pick, "max_share": max_share,
                        "max_refund_rate": max_refund_rate},
    }


def _shares(picks: list[dict]) -> dict[str, float]:
    total = sum(p["score"] for p in picks)
    if total <= 0:
        return {p["name"]: 0.0 for p in picks}
    return {p["name"]: p["score"] / total for p in picks}


def _max_share(picks: list[dict]) -> float:
    shares = _shares(picks)
    return max(shares.values()) if shares else 0.0


def _reason(candidate: dict, share: float) -> str:
    parts = [f"期望净贡献 {candidate['score']:,.0f} 元"]
    parts.append(f"退款率 {candidate['refund_rate']:.1%}")
    parts.append(f"{candidate['band']}价格带")
    if share > 0:
        parts.append(f"占货盘 {share:.0%}")
    if not candidate["has_history"]:
        parts.append("新品（无历史数据，按成本估算）")
    parts.append("同品类已有入选时优先级下调 10%")
    return "｜".join(parts)


def _infeasible(candidates: list[dict], violations: list[str]) -> dict:
    return {
        "feasible": False,
        "picks": [],
        "price_bands": {band: 0 for band in BANDS},
        "candidates": len(candidates),
        "violations": violations,
        "constraints": {},
    }
