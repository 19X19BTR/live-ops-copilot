#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTTP API 测试：真实起服务、打全套接口、验证鉴权与错误码。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import support  # noqa: E402
from liveops import api, db  # noqa: E402


class ApiTestBase(unittest.TestCase):
    token = ""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "api.db"
        self.conn = db.connect(self.db_path)
        support.load_samples(self.conn)
        self.fixture = support.ServerFixture(self.db_path, token=self.token)
        self.fixture.__enter__()

    def tearDown(self):
        self.fixture.__exit__()
        self._tmp.cleanup()

    def get_json(self, path, token=""):
        status, body = self.fixture.get(path, token=token)
        return status, support.json_of(body) if body.startswith(b"{") else body

    def post_json(self, path, payload, token=""):
        status, body = self.fixture.post(path, json.dumps(payload).encode(), token=token)
        return status, support.json_of(body) if body.startswith(b"{") else body


class TestReadEndpoints(ApiTestBase):
    def test_health(self):
        status, data = self.get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["sessions"], 3)
        self.assertGreater(data["orders"], 100)

    def test_sessions(self):
        status, data = self.get_json("/api/sessions")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["sessions"]), 3)
        self.assertIn("gmv", data["sessions"][0])

    def test_review(self):
        status, data = self.get_json("/api/review/20261120-晚场")
        self.assertEqual(status, 200)
        for key in ("session", "metrics", "attribution", "findings", "assortment",
                    "script_audit", "campaigns"):
            self.assertIn(key, data)
        self.assertGreater(data["metrics"]["gmv"], 0)

    def test_review带base(self):
        status, data = self.get_json("/api/review/20261121-晚场?base=20261120-晚场")
        self.assertEqual(status, 200)
        self.assertEqual(data["attribution"]["method"], "log")

    def test_compare(self):
        status, data = self.get_json("/api/compare?a=20261120-晚场&b=20261121-晚场")
        self.assertEqual(status, 200)
        self.assertIn("summary", data)
        self.assertEqual(data["attribution"]["method"], "log")

    def test_compare缺参数(self):
        status, data = self.get_json("/api/compare?a=20261120-晚场")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_request")

    def test_report_html(self):
        status, body = self.fixture.get("/api/report/20261120-晚场.html")
        self.assertEqual(status, 200)
        self.assertIn("直播场次复盘".encode(), body)

    def test_export_csv(self):
        status, body = self.fixture.get("/api/export/20261120-晚场.csv")
        self.assertEqual(status, 200)
        self.assertIn("订单号".encode(), body)

    def test_export不存在的场次(self):
        status, _ = self.fixture.get("/api/export/nope.csv")
        self.assertEqual(status, 404)

    def test_review不存在的场次(self):
        status, data = self.get_json("/api/review/不存在的场次")
        self.assertEqual(status, 404)
        self.assertEqual(data["error"]["code"], "not_found")

    def test_未知接口(self):
        status, _ = self.fixture.get("/api/nope")
        self.assertEqual(status, 404)


class TestStatic(ApiTestBase):
    def test_首页(self):
        status, body = self.fixture.get("/")
        self.assertEqual(status, 200)
        self.assertIn("直播运营智能分析".encode(), body)

    def test_js与css(self):
        for path, token in (("/static/app.js", b"function"), ("/static/style.css", b"--bg")):
            status, body = self.fixture.get(path)
            self.assertEqual(status, 200)
            self.assertIn(token, body)

    def test_目录穿越被拒(self):
        status, _ = self.fixture.get("/static/../api.py")
        self.assertIn(status, (400, 404))


class TestWriteEndpoints(ApiTestBase):
    def test_导入幂等(self):
        text = (support.EXAMPLES / "orders.csv").read_text(encoding="utf-8-sig")
        status, data = self.post_json("/api/import",
                                      {"kind": "orders", "filename": "orders.csv",
                                       "content": text})
        self.assertEqual(status, 200)
        self.assertEqual(data["inserted"], 0)
        self.assertGreater(data["duplicates"], 0)

    def test_导入新增(self):
        content = ("订单号,商品名称,支付金额,下单时间\n"
                   "NEW1,新商品,100,2026-11-20 20:00:00\n")
        status, data = self.post_json("/api/import",
                                      {"kind": "orders", "filename": "o.csv",
                                       "content": content})
        self.assertEqual(status, 200)
        self.assertEqual(data["inserted"], 1)

    def test_缺列返回400并带实际列名(self):
        status, data = self.post_json("/api/import",
                                      {"kind": "orders", "content": "a,b\n1,2\n"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "schema")
        self.assertIn("实际读到的列", data["error"]["message"])

    def test_只接受文本不接受路径(self):
        status, data = self.post_json("/api/import",
                                      {"kind": "orders", "path": "/etc/passwd"})
        self.assertEqual(status, 400)
        self.assertIn("不接受服务器文件路径", data["error"]["message"])

    def test_非法JSON(self):
        status, body = self.fixture.post("/api/import", b"{bad")
        self.assertEqual(status, 400)
        self.assertEqual(support.json_of(body)["error"]["code"], "bad_request")

    def test_话术审计(self):
        status, data = self.post_json("/api/audit/script",
                                      {"text": "全网最低，限时 99 元，扣 1 上车"})
        self.assertEqual(status, 200)
        self.assertIn("全网最低", data["banned"])
        self.assertLessEqual(data["score"], 100)

    def test_话术为空返回400(self):
        status, data = self.post_json("/api/audit/script", {"text": "   "})
        self.assertEqual(status, 400)

    def test_请求体过大返回413(self):
        with mock.patch.object(api, "MAX_BODY", 10):
            status, body = self.fixture.post("/api/import", b'{"kind":"orders"}')
        self.assertEqual(status, 413)
        self.assertEqual(support.json_of(body)["error"]["code"], "payload_too_large")

    def test_未知POST接口(self):
        status, _ = self.fixture.post("/api/nope", b"{}")
        self.assertEqual(status, 404)


class TestAuth(ApiTestBase):
    token = "s3cret"

    def test_无token被拒(self):
        status, data = self.get_json("/api/health")
        self.assertEqual(status, 401)
        self.assertEqual(data["error"]["code"], "unauthorized")

    def test_错误token被拒(self):
        status, _ = self.get_json("/api/health", token="wrong")
        self.assertEqual(status, 401)

    def test_正确header通过(self):
        status, data = self.get_json("/api/health", token="s3cret")
        self.assertEqual(status, 200)

    def test_query传token也可(self):
        status, _ = self.fixture.get("/api/health?token=s3cret")
        self.assertEqual(status, 200)

    def test_首页不需要token(self):
        status, _ = self.fixture.get("/")
        self.assertEqual(status, 200)

    def test_写入也需要token(self):
        status, _ = self.fixture.post("/api/audit/script", b'{"text":"x"}')
        self.assertEqual(status, 401)


class TestServerGuards(unittest.TestCase):
    def test_对外监听无token拒绝构造(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as ctx:
                api.make_server(str(Path(tmp) / "x.db"), host="0.0.0.0", port=0)
            self.assertIn("--token", str(ctx.exception))

    def test_对外监听带token可以构造(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = api.make_server(str(Path(tmp) / "x.db"), host="0.0.0.0", port=0,
                                     token="t")
            server.server_close()


if __name__ == "__main__":
    unittest.main()
