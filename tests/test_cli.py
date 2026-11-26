#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI 测试：子命令行为、返回码、落盘产物。"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import support  # noqa: E402
from liveops import cli  # noqa: E402


def run(argv) -> tuple[int, str]:
    """跑一次 CLI 并捕获输出。"""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        code = cli.main(argv)
    return code, buffer.getvalue()


class CliBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.db = str(self.dir / "cli.db")
        self._cwd = os.getcwd()
        os.chdir(self.dir)      # doctor 会往当前目录写 data/

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()


class TestInitAndImport(CliBase):
    def test_init(self):
        code, out = run(["init", "--db", self.db])
        self.assertEqual(code, 0)
        self.assertIn("数据库已初始化", out)
        self.assertTrue(Path(self.db).exists())

    def test_import_samples(self):
        run(["init", "--db", self.db])
        code, out = run(["import", "--db", self.db, "--samples"])
        self.assertEqual(code, 0)
        self.assertIn("sessions", out)
        self.assertIn("共处理", out)

    def test_import_no_source(self):
        code, out = run(["import", "--db", self.db])
        self.assertEqual(code, 1)
        self.assertIn("没有指定要导入的文件", out)

    def test_import_missing_file(self):
        code, out = run(["import", "--db", self.db, "--orders", str(self.dir / "nope.csv")])
        self.assertEqual(code, 1)
        self.assertIn("文件不存在", out)

    def test_import_schema_error(self):
        bad = self.dir / "bad.csv"
        bad.write_text("a,b\n1,2\n", encoding="utf-8")
        code, out = run(["import", "--db", self.db, "--orders", str(bad)])
        self.assertEqual(code, 1)
        self.assertIn("实际读到的列", out)


class TestReviewAndExport(CliBase):
    def setUp(self):
        super().setUp()
        run(["init", "--db", self.db])
        run(["import", "--db", self.db, "--samples"])

    def test_review输出关键内容(self):
        code, out = run(["review", "--db", self.db, "--session", "20261120-晚场"])
        self.assertEqual(code, 0)
        for token in ("GMV", "归因", "诊断", "排品建议"):
            self.assertIn(token, out)

    def test_review生成报告文件(self):
        html = self.dir / "out" / "r.html"
        md = self.dir / "out" / "r.md"
        code, out = run(["review", "--db", self.db, "--session", "20261121-晚场",
                         "--html", str(html), "--md", str(md)])
        self.assertEqual(code, 0)
        self.assertTrue(html.exists() and html.stat().st_size > 1000)
        self.assertTrue(md.exists() and "直播复盘" in md.read_text(encoding="utf-8"))

    def test_review场次不存在(self):
        code, out = run(["review", "--db", self.db, "--session", "没有这场"])
        self.assertEqual(code, 1)
        self.assertIn("场次不存在", out)

    def test_review规则文件损坏(self):
        bad_rules = self.dir / "rules.json"
        bad_rules.write_text("{broken", encoding="utf-8")
        code, out = run(["review", "--db", self.db, "--session", "20261120-晚场",
                         "--rules", str(bad_rules)])
        self.assertEqual(code, 2)
        self.assertIn("规则文件", out)

    def test_export(self):
        out_csv = self.dir / "orders.csv"
        code, out = run(["export", "--db", self.db, "--session", "20261120-晚场",
                         "--csv", str(out_csv)])
        self.assertEqual(code, 0)
        self.assertTrue(out_csv.exists())
        self.assertIn("订单号", out_csv.read_text(encoding="utf-8-sig").splitlines()[0])

    def test_export场次不存在(self):
        code, out = run(["export", "--db", self.db, "--session", "无"])
        self.assertEqual(code, 1)


class TestAuditAndDoctor(CliBase):
    def test_audit_text(self):
        code, out = run(["audit", "--text", "这个全网最低，限时 99，扣 1 上车"])
        self.assertEqual(code, 0)
        self.assertIn("评分", out)
        self.assertIn("绝对化用语", out)

    def test_audit_file(self):
        path = self.dir / "s.txt"
        path.write_text("姐妹们有没有同款烦恼？UPF50+，实测 3 小时，限时 99。", encoding="utf-8")
        code, out = run(["audit", "--file", str(path)])
        self.assertEqual(code, 0)
        self.assertIn("评分", out)

    def test_audit_缺参数(self):
        code, out = run(["audit"])
        self.assertEqual(code, 1)
        self.assertIn("需要 --text 或 --file", out)

    def test_doctor(self):
        code, out = run(["doctor"])
        self.assertIn("环境自检", out)
        self.assertIn("Python 版本", out)
        self.assertIn(code, (0, 1))     # 端口可能被占用，但不该崩溃


class TestServeGuards(CliBase):
    def test_对外监听无token返回2(self):
        code, out = run(["serve", "--db", self.db, "--host", "0.0.0.0", "--port", "0"])
        self.assertEqual(code, 2)
        self.assertIn("--token", out)


if __name__ == "__main__":
    unittest.main()
