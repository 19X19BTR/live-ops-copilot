#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CSV 导入测试：列名兼容、报错可读、时间解析、自动归场。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import support  # noqa: E402
from liveops import db, importers  # noqa: E402


class TestParseTimes(unittest.TestCase):
    def test_多种格式(self):
        for raw in ("2026-11-20 19:00:00", "2026/11/20 19:00", "2026-11-20 19:00",
                    "2026年11月20日 19:00", "2026-11-20T19:00:00"):
            self.assertEqual(importers.parse_time(raw), "2026-11-20 19:00:00", raw)

    def test_空值报错(self):
        with self.assertRaises(importers.CsvSchemaError):
            importers.parse_time("")

    def test_垃圾值报错信息可读(self):
        with self.assertRaises(importers.CsvSchemaError) as ctx:
            importers.parse_time("昨天下午")
        self.assertIn("时间格式不支持", str(ctx.exception))


class TestParseNumbers(unittest.TestCase):
    def test_货币与千分位(self):
        self.assertEqual(importers.parse_number("¥1,299.50"), 1299.5)
        self.assertEqual(importers.parse_number("299元"), 299.0)
        self.assertEqual(importers.parse_number(""), 0.0)
        self.assertEqual(importers.parse_number("-"), 0.0)

    def test_非数字报错(self):
        with self.assertRaises(importers.CsvSchemaError):
            importers.parse_number("一百块")


class TestOrders(unittest.TestCase):
    def test_标准列(self):
        text = ("订单号,商品名称,类目,支付金额,退款金额,下单时间\n"
                "SO1,面膜,护肤,89,0,2026-11-20 20:00:00\n")
        records = importers.parse_csv("orders", text)
        self.assertEqual(records[0]["product"], "面膜")
        self.assertEqual(records[0]["paid"], 89.0)
        self.assertIsNone(records[0]["session_id"])

    def test_别名列(self):
        text = ("订单编号,sku_name,category,实付金额,refund_amount,支付时间\n"
                "A1,精华,护肤,199,199,2026-11-21 21:30\n")
        records = importers.parse_csv("orders", text)
        self.assertEqual(records[0]["refund"], 199.0)
        self.assertEqual(records[0]["ordered_at"], "2026-11-21 21:30:00")

    def test_缺列报错包含实际列名(self):
        text = "订单号,商品名称\nSO1,面膜\n"
        with self.assertRaises(importers.CsvSchemaError) as ctx:
            importers.parse_csv("orders", text)
        message = str(ctx.exception)
        self.assertIn("支付金额", message)
        self.assertIn("实际读到的列", message)
        self.assertIn("订单号", message)

    def test_坏行带行号(self):
        text = ("订单号,商品名称,支付金额,下单时间\n"
                "SO1,面膜,89,2026-11-20 20:00:00\n"
                "SO2,面膜,89,不是时间\n")
        with self.assertRaises(importers.CsvSchemaError) as ctx:
            importers.parse_csv("orders", text)
        self.assertIn("第 3 行", str(ctx.exception))

    def test_空行被跳过(self):
        text = ("订单号,商品名称,支付金额,下单时间\n"
                "SO1,面膜,89,2026-11-20 20:00:00\n"
                ",,,\n")
        self.assertEqual(len(importers.parse_csv("orders", text)), 1)

    def test_没有表头报错(self):
        with self.assertRaises(importers.CsvSchemaError):
            importers.parse_csv("orders", "")


class TestSessionsAndOthers(unittest.TestCase):
    def test_场次时间反了报错(self):
        text = ("场次,开播时间,下播时间\nS1,2026-11-20 23:00,2026-11-20 19:00\n")
        with self.assertRaises(importers.CsvSchemaError) as ctx:
            importers.parse_csv("sessions", text)
        self.assertIn("下播时间早于开播时间", str(ctx.exception))

    def test_场次号缺失时用日期兜底(self):
        text = "开播时间,下播时间\n2026-11-20 19:00,2026-11-20 21:00\n"
        records = importers.parse_csv("sessions", text)
        self.assertEqual(records[0]["session_id"], "2026-11-20")

    def test_货盘与投流(self):
        products = importers.parse_csv("products", "商品名称,成本,库存\n甲,10,5\n")
        self.assertEqual(products[0]["stock"], 5)
        campaigns = importers.parse_csv(
            "campaigns", "日期,计划名称,消耗,成交金额\n2026-11-20,A,100,300\n")
        self.assertEqual(campaigns[0]["date"], "2026-11-20")
        self.assertEqual(campaigns[0]["revenue"], 300.0)

    def test_话术默认段落(self):
        records = importers.parse_csv("scripts", "场次,话术\nS1,一句台词\n")
        self.assertEqual(records[0]["segment"], "未标注")

    def test_未知类型(self):
        with self.assertRaises(importers.CsvSchemaError):
            importers.parse_csv("nope", "a,b\n1,2\n")


class TestAssignSessions(unittest.TestCase):
    def test_按时间自动归场(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            importers.import_text(conn, "sessions",
                                  "场次,开播时间,下播时间\nS1,2026-11-20 19:00,2026-11-20 23:00\n",
                                  "s.csv")
            text = "订单号,商品名称,支付金额,下单时间\nSO1,面膜,89,2026-11-20 20:30:00\n"
            importers.import_text(conn, "orders", text, "o.csv")
            row = conn.execute("SELECT session_id FROM orders WHERE order_id='SO1'").fetchone()
            self.assertEqual(row["session_id"], "S1")

    def test_场次外不归场(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            importers.import_text(conn, "sessions",
                                  "场次,开播时间,下播时间\nS1,2026-11-20 19:00,2026-11-20 23:00\n",
                                  "s.csv")
            text = "订单号,商品名称,支付金额,下单时间\nSO2,面膜,89,2026-11-25 10:00:00\n"
            importers.import_text(conn, "orders", text, "o.csv")
            row = conn.execute("SELECT session_id FROM orders WHERE order_id='SO2'").fetchone()
            self.assertIsNone(row["session_id"])


if __name__ == "__main__":
    unittest.main()
