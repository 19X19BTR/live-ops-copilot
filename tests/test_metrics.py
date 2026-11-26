#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""指标与归因测试：口径正确性、除零、对数分解可加性。"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from liveops import attribution, metrics  # noqa: E402


def session(sid="S1", start="2026-11-20 19:00:00", end="2026-11-20 21:00:00",
            uv=1000, peak=100, fans=10):
    return {"session_id": sid, "started_at": start, "ended_at": end,
            "peak_online": peak, "total_viewers": uv, "new_followers": fans}


def order(paid, refund=0.0, product="甲", category="护肤", when="2026-11-20 19:30:00"):
    return {"order_id": "x", "session_id": "S1", "product": product, "category": category,
            "paid": paid, "refund": refund, "ordered_at": when}


class TestCompute(unittest.TestCase):
    def test_基础指标(self):
        result = metrics.compute(session(uv=1000), [order(100), order(200), order(300, refund=100)])
        self.assertEqual(result["gmv"], 600)
        self.assertEqual(result["refund"], 100)
        self.assertEqual(result["net_gmv"], 500)
        self.assertEqual(result["orders"], 3)
        self.assertAlmostEqual(result["refund_rate"], 100 / 600, places=4)
        self.assertAlmostEqual(result["avg_order_value"], 200.0, places=2)
        self.assertAlmostEqual(result["uv_value"], 0.5, places=2)
        self.assertAlmostEqual(result["conversion_rate"], 0.003, places=4)

    def test_时均与时长(self):
        result = metrics.compute(session(), [order(600)])
        self.assertEqual(result["minutes"], 120)
        self.assertAlmostEqual(result["gmv_per_hour"], 300.0, places=2)

    def test_时段聚合与峰值(self):
        result = metrics.compute(session(end="2026-11-20 23:00:00"), [
            order(100, when="2026-11-20 19:05:00"),
            order(200, when="2026-11-20 19:50:00"),
            order(300, when="2026-11-20 21:10:00"),
        ])
        self.assertEqual(list(result["hourly"]), ["19:00", "21:00"])
        self.assertEqual(result["hourly"]["19:00"], 300)
        self.assertEqual(result["peak_hour"], "19:00")

    def test_商品与集中度(self):
        result = metrics.compute(session(), [order(700, product="A"), order(300, product="B")])
        self.assertEqual([p["product"] for p in result["products"]], ["A", "B"])
        self.assertAlmostEqual(result["top_product_share"], 0.7, places=4)

    def test_空订单不炸(self):
        result = metrics.compute(session(uv=0), [])
        self.assertEqual(result["gmv"], 0)
        self.assertEqual(result["refund_rate"], 0.0)
        self.assertEqual(result["uv_value"], 0.0)
        self.assertEqual(result["gmv_per_hour"], 0.0)
        self.assertEqual(result["peak_hour"], "-")
        self.assertEqual(result["products"], [])

    def test_帕累托(self):
        products = [{"product": "a", "gmv": 80}, {"product": "b", "gmv": 15},
                    {"product": "c", "gmv": 5}]
        self.assertEqual(metrics.sku_count_for_80_percent(products), 1)
        self.assertEqual(metrics.sku_count_for_80_percent([]), 0)
        even = [{"product": str(i), "gmv": 25} for i in range(4)]
        self.assertEqual(metrics.sku_count_for_80_percent(even), 4)

    def test_价格带(self):
        self.assertEqual(metrics.price_band(50), "低")
        self.assertEqual(metrics.price_band(150), "中")
        self.assertEqual(metrics.price_band(399), "高")


class TestAttribution(unittest.TestCase):
    def _pair(self, uv_a, cvr_a, aov_a, uv_b, cvr_b, aov_b):
        base = {"session_id": "A", "gmv": uv_a * cvr_a * aov_a, "uv": uv_a,
                "conversion_rate": cvr_a, "avg_order_value": aov_a}
        current = {"session_id": "B", "gmv": uv_b * cvr_b * aov_b, "uv": uv_b,
                   "conversion_rate": cvr_b, "avg_order_value": aov_b}
        return base, current

    def test_对数分解可加(self):
        base, current = self._pair(3000, 0.02, 120, 5000, 0.03, 150)
        result = attribution.decompose(current, base)
        self.assertEqual(result["method"], "log")
        total_pt = sum(f["contrib_pt"] for f in result["factors"])
        self.assertAlmostEqual(total_pt, result["delta_pct"] * 100, delta=0.05)
        # 单独校验对数项之和 ≈ ln(GMV 比值)
        log_sum = sum(f["delta_log"] for f in result["factors"])
        self.assertAlmostEqual(log_sum, math.log(current["gmv"] / base["gmv"]), places=5)

    def test_只有流量变化(self):
        base, current = self._pair(3000, 0.02, 100, 6000, 0.02, 100)
        result = attribution.decompose(current, base)
        factors = {f["name"]: f["contrib_pt"] for f in result["factors"]}
        self.assertAlmostEqual(factors["UV"], 100.0, delta=0.1)
        self.assertAlmostEqual(factors["CVR"], 0.0, delta=0.1)
        self.assertAlmostEqual(factors["AOV"], 0.0, delta=0.1)

    def test_零值退化为绝对差分(self):
        # 基准场正常，本场客单价为 0 → 对数无定义，应退化为绝对差分
        base = {"session_id": "A", "gmv": 6000.0, "uv": 3000, "conversion_rate": 0.02,
                "avg_order_value": 100.0}
        current = {"session_id": "B", "gmv": 0.0, "uv": 3000, "conversion_rate": 0.02,
                   "avg_order_value": 0.0}
        result = attribution.decompose(current, base)
        self.assertEqual(result["method"], "absolute")
        self.assertIn("退化", result["note"])

    def test_基准为零(self):
        result = attribution.decompose({"gmv": 100, "session_id": "B"},
                                       {"gmv": 0, "session_id": "A"})
        self.assertEqual(result["method"], "none")
        self.assertEqual(result["factors"], [])

    def test_无变化(self):
        base, current = self._pair(1000, 0.02, 100, 1000, 0.02, 100)
        result = attribution.decompose(current, base)
        self.assertEqual(result["method"], "none")

    def test_最大因子与结论(self):
        base, current = self._pair(3000, 0.02, 120, 1500, 0.02, 120)
        result = attribution.decompose(current, base)
        worst = attribution.biggest_factor(result)
        self.assertEqual(worst["name"], "UV")
        summary = attribution.summarize(result)
        self.assertIn("下降", summary)
        self.assertIn("流量", summary)

    def test_无因子时给说明(self):
        self.assertIn("没有可归因", attribution.summarize(
            {"method": "none", "note": "没有可归因的变化", "delta_pct": 0.0, "factors": []}))


if __name__ == "__main__":
    unittest.main()
