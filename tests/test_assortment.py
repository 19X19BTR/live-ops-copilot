#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""排品建议测试：约束、可行性、理由可解释。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from liveops import assortment  # noqa: E402


def product(name, cost=50, stock=50, band="中", category="护肤"):
    return {"name": name, "category": category, "cost": cost, "stock": stock,
            "price_band": band}


def history(aov=100.0, refund_rate=0.1):
    return {"aov": aov, "refund_rate": refund_rate, "orders": 10, "gmv": aov * 10}


class TestScore(unittest.TestCase):
    def test_有新历史时用历史均价(self):
        candidate = assortment.score_candidate(product("甲"), history(aov=200, refund_rate=0.2))
        self.assertAlmostEqual(candidate["aov"], 200.0)
        self.assertAlmostEqual(candidate["refund_rate"], 0.2)
        self.assertGreater(candidate["score"], 0)

    def test_没历史时按成本估算(self):
        candidate = assortment.score_candidate(product("新品", cost=100), None)
        self.assertAlmostEqual(candidate["aov"], 180.0)
        self.assertFalse(candidate["has_history"])

    def test_库存封顶(self):
        candidate = assortment.score_candidate(product("甲", stock=2), history())
        self.assertEqual(candidate["qty_estimate"], 2)

    def test_退款率拉低得分(self):
        low = assortment.score_candidate(product("甲"), history(refund_rate=0.05))
        high = assortment.score_candidate(product("甲"), history(refund_rate=0.25))
        self.assertGreater(low["score"], high["score"])


class TestBuildPlan(unittest.TestCase):
    def _pool(self):
        """价格相对均衡的候选池：约束（含 45% 占比）在 pick=3/5 时都可满足。"""
        return [
            product("低价洗脸巾", cost=40, band="低", category="个护"),
            product("中价面膜", cost=45, band="中", category="护肤"),
            product("中价精华", cost=50, band="中", category="护肤"),
            product("高价美容仪", cost=55, band="高", category="美容仪器"),
            product("高价按摩仪", cost=60, band="高", category="美容仪器"),
        ]

    def test_覆盖三个价格带(self):
        plan = assortment.build_plan(self._pool(), {}, pick=3)
        self.assertTrue(plan["feasible"], plan["violations"])
        bands = plan["price_bands"]
        self.assertEqual(set(bands), {"低", "中", "高"})
        self.assertTrue(all(count >= 1 for count in bands.values()))

    def test_数量符合要求(self):
        plan = assortment.build_plan(self._pool(), {}, pick=5)
        self.assertEqual(len(plan["picks"]), 5)

    def test_每个入选都有理由(self):
        plan = assortment.build_plan(self._pool(), {}, pick=3)
        for pick in plan["picks"]:
            self.assertTrue(pick["reason"])
            self.assertIn("价格带", pick["reason"])

    def test_退款率过高被剔除(self):
        pool = self._pool()
        history_map = {"高价美容仪": history(refund_rate=0.5)}
        plan = assortment.build_plan(pool, history_map, pick=3)
        names = [p["name"] for p in plan["picks"]]
        self.assertNotIn("高价美容仪", names)
        self.assertTrue(any("退款率" in v for v in plan["violations"]))

    def test_库存为零不入选(self):
        pool = [product("断货品", stock=0, band="高", cost=300)]
        plan = assortment.build_plan(pool, {}, pick=3)
        self.assertFalse(plan["feasible"])
        self.assertEqual(plan["picks"], [])

    def test_缺少价格带时不可行(self):
        pool = [product("只有低价1", band="低"), product("只有低价2", band="低")]
        plan = assortment.build_plan(pool, {}, pick=3)
        self.assertFalse(plan["feasible"])
        self.assertTrue(plan["violations"])

    def test_选品数小于价格带数时直接不可行(self):
        plan = assortment.build_plan(self._pool(), {}, pick=2)
        self.assertFalse(plan["feasible"])
        self.assertTrue(any("少于价格带数量" in v for v in plan["violations"]))

    def test_可用SKU不足(self):
        pool = [product("甲", band="低"), product("乙", band="中")]
        plan = assortment.build_plan(pool, {}, pick=5)
        self.assertFalse(plan["feasible"])
        self.assertTrue(any("选不出" in v for v in plan["violations"]))

    def test_单品独大时不可行并给放宽建议(self):
        # 一个高价品远超其他 → 45% 占比约束无法满足，必须报不可行 + 给出放宽方案
        pool = self._pool() + [product(f"补充{i}", cost=20, band="中") for i in range(4)]
        history_map = {"高价美容仪": history(aov=2000, refund_rate=0.0)}
        plan = assortment.build_plan(pool, history_map, pick=5)
        self.assertFalse(plan["feasible"])
        self.assertIsNotNone(plan["relaxation"])
        self.assertTrue(plan["relaxation"]["suggestions"])
        self.assertGreater(plan["relaxation"]["max_share_actual"], 0.45)

    def test_同品类降权(self):
        pool = [product("护肤甲", cost=100, band="高", category="护肤"),
                product("护肤乙", cost=100, band="高", category="护肤"),
                product("个护丙", cost=100, band="高", category="个护"),
                product("低价", cost=95, band="低"),
                product("中价", cost=98, band="中")]
        plan = assortment.build_plan(pool, {}, pick=4)
        names = [p["name"] for p in plan["picks"]]
        # 同分情况下，已完成品类（护肤）的品应被降权，让位给另一个品类
        self.assertIn("个护丙", names)
        self.assertNotIn("护肤乙", names)


if __name__ == "__main__":
    unittest.main()
