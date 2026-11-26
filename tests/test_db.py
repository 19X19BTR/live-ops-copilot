#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据层测试：建表、幂等、事务回滚、导入审计。"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import support  # noqa: E402
from liveops import db, importers  # noqa: E402


class TestSchema(unittest.TestCase):
    def test_建表齐全(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            tables = {row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            for expected in ("sessions", "orders", "products", "campaigns", "scripts",
                             "findings", "imports"):
                self.assertIn(expected, tables)

    def test_重复连接不报错(self):
        with tempfile.TemporaryDirectory() as tmp:
            support.temp_db(tmp)
            support.temp_db(tmp)   # 第二次打开同一个库

    def test_目录自动创建(self):
        with tempfile.TemporaryDirectory() as tmp:
            db.connect(Path(tmp) / "nested" / "deep" / "x.db")
            self.assertTrue((Path(tmp) / "nested" / "deep" / "x.db").exists())


class TestUpsert(unittest.TestCase):
    def test_订单幂等(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            support.load_samples(conn)
            first = db.counts(conn)["orders"]
            text = (support.EXAMPLES / "orders.csv").read_text(encoding="utf-8-sig")
            stats = importers.import_text(conn, "orders", text, "orders.csv")
            self.assertEqual(db.counts(conn)["orders"], first)
            self.assertEqual(stats["inserted"], 0)
            self.assertEqual(stats["duplicates"], stats["rows"])

    def test_更新已有记录(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            importers.import_text(conn, "products",
                                  "商品名称,成本,库存\n测试品,10,5\n", "p.csv")
            importers.import_text(conn, "products",
                                  "商品名称,成本,库存\n测试品,12,7\n", "p.csv")
            row = conn.execute("SELECT cost, stock FROM products WHERE name='测试品'").fetchone()
            self.assertEqual(row["cost"], 12)
            self.assertEqual(row["stock"], 7)

    def test_未知类型报错(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            with self.assertRaises(ValueError):
                db.bulk_upsert(conn, "nonsense", [])


class TestTransactions(unittest.TestCase):
    def test_写库失败整批回滚(self):
        """给一批记录里塞一条坏数据（缺字段），应整批回滚。"""
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            good = {"session_id": "S1", "started_at": "2026-01-01 10:00:00",
                    "ended_at": "2026-01-01 12:00:00", "peak_online": 1,
                    "total_viewers": 2, "new_followers": 3}
            bad = {"session_id": None, "started_at": None, "ended_at": None,
                   "peak_online": 0, "total_viewers": 0, "new_followers": 0}
            with self.assertRaises(sqlite3.IntegrityError):
                db.bulk_upsert(conn, "sessions", [good, bad])
            self.assertEqual(db.counts(conn)["sessions"], 0, "失败后不应留下半份数据")

    def test_导入审计记录(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            text = (support.EXAMPLES / "sessions.csv").read_text(encoding="utf-8-sig")
            stats = importers.import_text(conn, "sessions", text, "sessions.csv")
            history = db.imports_history(conn)
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["kind"], "sessions")
            self.assertEqual(history[0]["filename"], "sessions.csv")
            self.assertEqual(history[0]["sha256"], stats["sha256"])

    def test_相同文件sha一致(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            text = (support.EXAMPLES / "products.csv").read_text(encoding="utf-8-sig")
            a = importers.import_text(conn, "products", text, "products.csv")
            b = importers.import_text(conn, "products", text, "products.csv")
            self.assertEqual(a["sha256"], b["sha256"])


class TestQueries(unittest.TestCase):
    def test_场次与订单(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            support.load_samples(conn)
            sessions = db.list_sessions(conn)
            self.assertEqual(len(sessions), 3)
            first = db.get_session(conn, sessions[0]["session_id"])
            self.assertIsNotNone(first)
            self.assertGreater(len(db.session_orders(conn, first["session_id"])), 0)

    def test_商品历史聚合(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            support.load_samples(conn)
            history = db.product_history(conn)
            self.assertTrue(history)
            sample = next(iter(history.values()))
            self.assertIn("refund_rate", sample)
            self.assertGreaterEqual(sample["orders"], 1)
            self.assertLessEqual(sample["refund_rate"], 1.0)

    def test_计数(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            support.load_samples(conn)
            counts = db.counts(conn)
            self.assertEqual(counts["sessions"], 3)
            self.assertGreater(counts["orders"], 100)

    def test_保存诊断结论(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = support.temp_db(tmp)
            support.load_samples(conn)
            db.save_findings(conn, "20261120-晚场", [
                {"level": "risk", "code": "x", "title": "t", "detail": "d", "action": "a"}])
            rows = conn.execute("SELECT * FROM findings WHERE session_id=?",
                                ("20261120-晚场",)).fetchall()
            self.assertEqual(len(rows), 1)
            db.save_findings(conn, "20261120-晚场", [])   # 覆盖写入
            self.assertEqual(len(conn.execute("SELECT * FROM findings").fetchall()), 0)


if __name__ == "__main__":
    unittest.main()
