"""测试公共工具：临时数据库、示例数据、起一个真实 HTTP 服务。"""
from __future__ import annotations

import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from liveops import api, db, importers  # noqa: E402

EXAMPLES = ROOT / "examples"
SAMPLES = ["sessions", "products", "orders", "campaigns", "scripts"]


def temp_db(tmpdir: str, name: str = "test.db"):
    return db.connect(Path(tmpdir) / name)


def load_samples(conn) -> None:
    for kind in SAMPLES:
        text = (EXAMPLES / f"{kind}.csv").read_text(encoding="utf-8-sig")
        importers.import_text(conn, kind, text, f"{kind}.csv")


class ServerFixture:
    """起一个真实 server（随机端口），测试完关掉。"""

    def __init__(self, db_path, token: str = ""):
        self.server = api.make_server(str(db_path), host="127.0.0.1", port=0, token=token)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self) -> "ServerFixture":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    @staticmethod
    def _url(path: str) -> str:
        # 中文场次号要 percent-encode 才能放进请求行（浏览器也是这么做的）
        return urllib.parse.quote(path, safe="/?=&%")

    def get(self, path: str, token: str = ""):
        request = urllib.request.Request(self.base + self._url(path))
        if token:
            request.add_header("X-Auth-Token", token)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def post(self, path: str, payload: bytes, token: str = ""):
        request = urllib.request.Request(self.base + self._url(path), data=payload, method="POST")
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("X-Auth-Token", token)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()


def json_of(body: bytes):
    import json

    return json.loads(body.decode("utf-8"))
