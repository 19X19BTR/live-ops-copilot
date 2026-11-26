#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""规则引擎测试：校验、触发、同族去重、多条件、占位符渲染。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import support  # noqa: E402
from liveops import rules  # noqa: E402

METRICS = {
    "gmv": 8000.0, "net_gmv": 5000.0, "refund": 3000.0, "refund_rate": 0.375,
    "orders": 60, "avg_order_value": 133.0, "uv": 3000, "uv_value": 1.67,
    "conversion_rate": 0.02, "minutes": 240, "gmv_per_hour": 2000.0,
    "top_product_share": 0.4, "sku_80": 3, "peak_online": 900, "new_followers": 0,
}


def write_rules(tmp: str, payload) -> str:
    path = Path(tmp) / "rules.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return str(path)


class TestLoadRules(unittest.TestCase):
    def test_默认规则可加载(self):
        loaded = rules.load_rules()
        self.assertGreaterEqual(len(loaded), 10)

    def test_文件不存在(self):
        with self.assertRaises(rules.RulesError):
            rules.load_rules("/tmp/不存在规则.json")

    def test_非法JSON(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.json"
            path.write_text("{bad", encoding="utf-8")
            with self.assertRaises(rules.RulesError):
                rules.load_rules(path)

    def test_未知指标必须报错(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_rules(tmp, {"rules": [{
                "code": "x", "level": "warn",
                "when": {"metric": "gmv_per_second", "op": ">", "value": 1}}]})
            with self.assertRaises(rules.RulesError) as ctx:
                rules.load_rules(path)
            self.assertIn("未知指标", str(ctx.exception))

    def test_不支持的运算符(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_rules(tmp, {"rules": [{
                "code": "x", "level": "warn",
                "when": {"metric": "gmv", "op": "≈", "value": 1}}]})
            with self.assertRaises(rules.RulesError):
                rules.load_rules(path)

    def test_级别非法(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_rules(tmp, {"rules": [{
                "code": "x", "level": "panic",
                "when": {"metric": "gmv", "op": ">", "value": 1}}]})
            with self.assertRaises(rules.RulesError):
                rules.load_rules(path)

    def test_缺字段(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_rules(tmp, {"rules": [{"level": "warn"}]})
            with self.assertRaises(rules.RulesError):
                rules.load_rules(path)


class TestEvaluate(unittest.TestCase):
    def _rule(self, code="r", level="warn", metric="refund_rate", op=">=", value=0.3, **extra):
        return {"code": code, "level": level,
                "when": {"metric": metric, "op": op, "value": value}, **extra}

    def test_命中与不命中(self):
        hits = rules.evaluate(METRICS, [self._rule(value=0.3)])
        self.assertEqual(len(hits), 1)
        hits = rules.evaluate(METRICS, [self._rule(value=0.9)])
        self.assertEqual(hits, [])

    def test_占位符替换成实际值(self):
        rule = self._rule(title="退款率 {refund_rate} 偏高", detail="GMV {gmv}",
                          action="看 {refund} 元")
        hit = rules.evaluate(METRICS, [rule])[0]
        self.assertIn("37.5%", hit["title"])
        self.assertIn("8,000 元", hit["detail"])
        self.assertIn("3,000 元", hit["action"])

    def test_同族只留最严重(self):
        rule_list = [
            self._rule(code="a", level="warn", value=0.2, family="refund"),
            self._rule(code="b", level="risk", value=0.3, family="refund"),
        ]
        hits = rules.evaluate(METRICS, rule_list)
        self.assertEqual([h["code"] for h in hits], ["b"])

    def test_非同族都保留(self):
        rule_list = [self._rule(code="a", family="refund"),
                     self._rule(code="b", metric="uv_value", op="<", value=2.0)]
        hits = rules.evaluate(METRICS, rule_list)
        self.assertEqual(len(hits), 2)

    def test_排序_risk在前(self):
        rule_list = [
            self._rule(code="good", level="good", metric="refund_rate", op="<", value=1.0),
            self._rule(code="risk", level="risk"),
        ]
        hits = rules.evaluate(METRICS, rule_list)
        self.assertEqual(hits[0]["level"], "risk")

    def test_多条件all(self):
        rule = {"code": "both", "level": "warn",
                "when": {"all": [{"metric": "sku_80", "op": "<=", "value": 3},
                                 {"metric": "top_product_share", "op": "<", "value": 0.45}]},
                "title": "健康"}
        self.assertEqual(len(rules.evaluate(METRICS, [rule])), 1)
        # 改一个条件让它不成立
        metrics = dict(METRICS, top_product_share=0.8)
        self.assertEqual(rules.evaluate(metrics, [rule]), [])

    def test_指标缺失时报错(self):
        with self.assertRaises(rules.RulesError):
            rules.evaluate({"gmv": 1}, [self._rule(metric="refund_rate")])


class TestFormatting(unittest.TestCase):
    def test_百分比(self):
        self.assertEqual(rules.format_metric("refund_rate", 0.375), "37.5%")

    def test_金额(self):
        self.assertEqual(rules.format_metric("gmv", 8000), "8,000 元")

    def test_小数(self):
        self.assertEqual(rules.format_metric("uv_value", 1.666), "1.67")

    def test_整数与字符串(self):
        self.assertEqual(rules.format_metric("orders", 60.0), "60")
        self.assertEqual(rules.format_metric("peak_hour", "20:00"), "20:00")


class TestDefaultRulesOnSamples(unittest.TestCase):
    def test_默认规则在示例数据上可跑(self):
        with tempfile.TemporaryDirectory() as tmp:
            from liveops import review
            conn = support.temp_db(tmp)
            support.load_samples(conn)
            data = review.build_review(conn, "20261120-晚场")
            self.assertTrue(data["findings"])
            levels = {item["level"] for item in data["findings"]}
            self.assertIn("risk", levels, "退款率 50% 的场次应该触发风险规则")


if __name__ == "__main__":
    unittest.main()
