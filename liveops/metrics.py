"""指标聚合。口径必须与 `live-session-review` 一致（同一作者，不允许两套口径）。"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime

# 价格带边界（与 examples 的 price_band 保持一致）
BAND_LOW_MAX = 100.0
BAND_MID_MAX = 300.0


def price_band(price: float) -> str:
    if price < BAND_LOW_MAX:
        return "低"
    if price < BAND_MID_MAX:
        return "中"
    return "高"


def sku_count_for_80_percent(products: list[dict]) -> int:
    """贡献 80% GMV 需要多少个 SKU。"""
    if not products:
        return 0
    total = sum(p["gmv"] for p in products)
    if total <= 0:
        return 0
    accumulated = 0.0
    for index, product in enumerate(sorted(products, key=lambda p: p["gmv"], reverse=True), 1):
        accumulated += product["gmv"]
        if accumulated / total >= 0.8:
            return index
    return len(products)


def compute(session: dict, orders: list[dict]) -> dict:
    """把一场直播的订单聚合成完整指标。"""
    gmv = refund = 0.0
    hourly: dict[str, float] = defaultdict(float)
    per_product: dict[tuple[str, str], dict] = {}

    for order in orders:
        paid = float(order["paid"] or 0)
        back = float(order["refund"] or 0)
        gmv += paid
        refund += back

        when = _parse(order["ordered_at"])
        hourly[f"{when.hour:02d}:00"] += paid

        key = (order["product"], order.get("category") or "未分类")
        bucket = per_product.setdefault(key, {"gmv": 0.0, "refund": 0.0, "orders": 0})
        bucket["gmv"] += paid
        bucket["refund"] += back
        bucket["orders"] += 1

    products = [
        {
            "product": product,
            "category": category,
            "gmv": round(values["gmv"], 2),
            "refund": round(values["refund"], 2),
            "orders": values["orders"],
            "net_gmv": round(values["gmv"] - values["refund"], 2),
            "refund_rate": (values["refund"] / values["gmv"]) if values["gmv"] else 0.0,
            "share": (values["gmv"] / gmv) if gmv else 0.0,
        }
        for (product, category), values in per_product.items()
    ]
    products.sort(key=lambda p: p["gmv"], reverse=True)

    order_count = len(orders)
    net_gmv = gmv - refund
    uv = int(session.get("total_viewers") or 0)
    minutes = _minutes(session)

    return {
        "session_id": session["session_id"],
        "gmv": round(gmv, 2),
        "refund": round(refund, 2),
        "net_gmv": round(net_gmv, 2),
        "orders": order_count,
        "refund_rate": (refund / gmv) if gmv else 0.0,
        "avg_order_value": (gmv / order_count) if order_count else 0.0,
        "uv": uv,
        "uv_value": (net_gmv / uv) if uv else 0.0,
        "conversion_rate": (order_count / uv) if uv else 0.0,
        "minutes": minutes,
        "gmv_per_hour": (gmv / (minutes / 60)) if minutes else 0.0,
        "top_product_share": (products[0]["share"] if products else 0.0),
        "sku_80": sku_count_for_80_percent(products),
        "peak_hour": (max(hourly.items(), key=lambda kv: kv[1])[0] if hourly else "-"),
        "hourly": dict(sorted(hourly.items())),
        "products": products,
        "peak_online": int(session.get("peak_online") or 0),
        "new_followers": int(session.get("new_followers") or 0),
    }


def _parse(value: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, fmt)
        except (TypeError, ValueError):
            continue
    raise ValueError(f"时间格式不对：{value!r}")


def _minutes(session: dict) -> int:
    try:
        started = _parse(session["started_at"])
        ended = _parse(session["ended_at"])
    except (KeyError, ValueError):
        return 0
    return max(0, int((ended - started).total_seconds() // 60))
