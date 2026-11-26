#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告渲染测试：内容完整、XSS 转义、三种格式。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import support  # noqa: E402
from liveops import report, review  # noqa: E402


def build(tmp: str):
    from liveops import db
    conn = support.temp_db(tmp)
    support.load_samples(conn)
    return review.build_review(conn, "20261120-晚场")


class TestHtml(unittest.TestCase):
    def test_包含核心内容(self):
        with tempfile.TemporaryDirectory() as tmp:
            html = report.render_html(build(tmp))
            for token in ("直播场次复盘", "核心指标", "归因", "诊断结论",
                          "排品建议", "话术审计", "投流计划"):
                self.assertIn(token, html)

    def test_自包含无外链(self):
        with tempfile.TemporaryDirectory() as tmp:
            html = report.render_html(build(tmp))
            self.assertIn("<style>", html)
            self.assertNotIn("http://", html.split("<footer>")[0].replace("<!DOCTYPE html>", ""))
            self.assertNotIn("<script src=", html)

    def test_含关键数字(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = build(tmp)
            html = report.render_html(data)
            self.assertIn(f"{data['metrics']['gmv']:,.0f}", html)

    def test_XSS被转义(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = build(tmp)
            data["metrics"]["products"][0]["product"] = "<script>alert(1)</script>"
            data["findings"] = [{"level": "risk", "title": "<b>x</b>", "detail": "", "action": ""}]
            html = report.render_html(data)
            self.assertNotIn("<script>alert(1)</script>", html)
            self.assertIn("&lt;script&gt;", html)
            self.assertNotIn("<b>x</b>", html)


class TestMarkdown(unittest.TestCase):
    def test_结构完整(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = report.render_markdown(build(tmp))
            for token in ("# 直播复盘", "## 归因", "## 诊断结论", "## 下一场排品建议",
                          "## 话术审计", "## 投流"):
                self.assertIn(token, md)

    def test_包含诊断与排品(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = build(tmp)
            md = report.render_markdown(data)
            if data["findings"]:
                self.assertIn(data["findings"][0]["title"], md)
            if data["assortment"]["picks"]:
                self.assertIn(data["assortment"]["picks"][0]["name"], md)


class TestCsv(unittest.TestCase):
    def test_表头与BOM(self):
        rows = [{"order_id": "SO1", "session_id": "S1", "product": "面膜",
                 "category": "护肤", "paid": 89.0, "refund": 0.0,
                 "ordered_at": "2026-11-20 20:00:00"}]
        text = report.render_csv(rows)
        self.assertTrue(text.startswith("\ufeff"))
        lines = text.lstrip("\ufeff").splitlines()
        self.assertEqual(lines[0].split(",")[0], "订单号")
        self.assertIn("SO1", lines[1])
        self.assertIn("89.00", lines[1])

    def test_空数据只有表头(self):
        text = report.render_csv([])
        self.assertEqual(len(text.lstrip("\ufeff").strip().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
