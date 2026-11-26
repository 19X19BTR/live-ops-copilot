#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""话术审计测试：结构评分、绝对化用语、多段汇总。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from liveops import script_audit  # noqa: E402

GOOD = ("姐妹们有没有跟我一样，夏天一出门就一身汗？这件防晒衣 UPF50+，"
        "实测 35 度穿 3 小时不闷汗，有检测报告第 2026A11 号，"
        "今天限时 99，前 50 单送冰袖，扣 1 上车。")


class TestAudit(unittest.TestCase):
    def test_优质话术分数高(self):
        result = script_audit.audit(GOOD)
        self.assertGreaterEqual(result["score"], 75)
        self.assertEqual(result["banned"], [])
        hit = {item["name"]: item["hit"] for item in result["items"]}
        self.assertTrue(all(hit.values()), f"四类结构都应命中：{hit}")

    def test_四类结构齐全(self):
        result = script_audit.audit(GOOD)
        self.assertEqual([item["name"] for item in result["items"]],
                         ["钩子", "卖点", "信任", "促单"])

    def test_空話术报错(self):
        with self.assertRaises(script_audit.AuditError):
            script_audit.audit("   ")

    def test_没有钩子扣分并给建议(self):
        result = script_audit.audit("这件衣服很好，面料舒服。")
        hook = next(i for i in result["items"] if i["name"] == "钩子")
        self.assertFalse(hook["hit"])
        self.assertTrue(any("开场" in s for s in result["suggestions"]))

    def test_绝对化用语被标记(self):
        result = script_audit.audit("这个全网最低，绝对好用，100% 有效。")
        self.assertIn("全网最低", result["banned"])
        self.assertIn("绝对", result["banned"])
        self.assertIn("100%", result["banned"])
        self.assertTrue(any("广告法" in s for s in result["suggestions"]))

    def test_违规词扣分(self):
        clean = script_audit.audit(GOOD)
        dirty = script_audit.audit(GOOD + "这是全网最低价，绝对第一。")
        self.assertLess(dirty["score"], clean["score"])

    def test_分数不低于零(self):
        result = script_audit.audit("最好最强第一 100% 绝对 唯一 顶级 永久 根治")
        self.assertGreaterEqual(result["score"], 0)

    def test_返回长度(self):
        result = script_audit.audit("短句")
        self.assertEqual(result["length"], 2)


class TestAuditScripts(unittest.TestCase):
    def test_多段加权平均(self):
        rows = [{"segment": "开场", "text": GOOD},
                {"segment": "促单", "text": "全网最低，绝对好用。"}]
        result = script_audit.audit_scripts(rows)
        self.assertIsNotNone(result["score"])
        self.assertIn("全网最低", result["banned"])
        self.assertEqual(len(result["segments"]), 2)

    def test_空列表(self):
        result = script_audit.audit_scripts([])
        self.assertIsNone(result["score"])
        self.assertTrue(result["suggestions"])

    def test_全是空白话术(self):
        result = script_audit.audit_scripts([{"segment": "a", "text": "  "}])
        self.assertIsNone(result["score"])

    def test_建议去重(self):
        rows = [{"segment": "1", "text": "这件衣服很好。"},
                {"segment": "2", "text": "这条裤子很好。"}]
        result = script_audit.audit_scripts(rows)
        self.assertEqual(len(result["suggestions"]), len(set(result["suggestions"])))


if __name__ == "__main__":
    unittest.main()
