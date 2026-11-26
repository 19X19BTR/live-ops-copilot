"""HTTP API：标准库 http.server 实现的 JSON 接口 + 静态资源。

安全设计（docs/DESIGN.md 第 9 节）：
- 默认只监听 127.0.0.1；对外必须带 token，否则拒绝启动（在 serve() 里校验）
- 导入接口只接受 CSV 文本，不接受服务器路径（防任意文件读取）
- 请求体上限 8 MB；错误统一格式，不泄露堆栈
"""
from __future__ import annotations

import json
import sqlite3
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, db, importers, report, review, rules, script_audit

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_BODY = 8 * 1024 * 1024
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8", ".ico": "image/x-icon"}


class ApiError(Exception):
    """带 HTTP 状态码的业务错误。"""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Handler(BaseHTTPRequestHandler):
    server_version = "liveops/" + __version__
    conn: sqlite3.Connection        # 由 serve() 注入
    db_path: str = ""
    token: str = ""
    quiet: bool = True

    # ---------- 基础 ----------
    def log_message(self, fmt: str, *args) -> None:      # 默认会往 stderr 刷每行访问日志
        if not self.quiet:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload, status: int = 200) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, status: int, code: str, message: str) -> None:
        self._json({"error": {"code": code, "message": message}}, status)

    def _authorized(self, query: dict) -> bool:
        if not self.token:
            return True
        provided = self.headers.get("X-Auth-Token") or (query.get("token") or [""])[0]
        return provided == self.token

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ApiError(413, "payload_too_large",
                           f"请求体 {length / 1024 / 1024:.1f} MB 超过 8 MB 上限")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "bad_request", f"请求体不是合法 JSON：{exc}") from exc
        if not isinstance(payload, dict):
            raise ApiError(400, "bad_request", "请求体顶层必须是对象")
        return payload

    # ---------- 路由 ----------
    def do_GET(self) -> None:            # noqa: N802（http.server 约定）
        parsed = urlparse(self.path)
        path, query = unquote(parsed.path), parse_qs(parsed.query)
        try:
            if path.startswith("/api/"):
                if not self._authorized(query):
                    raise ApiError(401, "unauthorized", "需要 token（X-Auth-Token 头或 ?token=）")
                return self._route_get(path, query)
            return self._route_static(path)
        except ApiError as exc:
            self._error(exc.status, exc.code, exc.message)
        except LookupError as exc:
            self._error(404, "not_found", str(exc))
        except (importers.CsvSchemaError, rules.RulesError, script_audit.AuditError) as exc:
            self._error(400, "schema", str(exc))
        except Exception as exc:                       # 兜底：不把堆栈发给客户端
            traceback.print_exc()
            self._error(500, "internal", f"服务器内部错误：{type(exc).__name__}")

    def do_POST(self) -> None:           # noqa: N802
        parsed = urlparse(self.path)
        path, query = unquote(parsed.path), parse_qs(parsed.query)
        try:
            if not self._authorized(query):
                raise ApiError(401, "unauthorized", "需要 token（X-Auth-Token 头或 ?token=）")
            if path == "/api/import":
                payload = self._read_json()
                kind = str(payload.get("kind") or "").strip()
                content = payload.get("content")
                if not kind or not isinstance(content, str) or not content.strip():
                    raise ApiError(400, "bad_request",
                                   "需要 kind 与 content（CSV 文本）；本接口不接受服务器文件路径")
                stats = importers.import_text(self.conn, kind, content,
                                              filename=str(payload.get("filename") or ""))
                return self._json(stats)

            if path == "/api/audit/script":
                payload = self._read_json()
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip():
                    raise ApiError(400, "bad_request", "text 不能为空")
                return self._json(script_audit.audit(text))

            raise ApiError(404, "not_found", f"没有这个接口：{path}")
        except ApiError as exc:
            self._error(exc.status, exc.code, exc.message)
        except (importers.CsvSchemaError, rules.RulesError, script_audit.AuditError) as exc:
            self._error(400, "schema", str(exc))
        except Exception as exc:
            traceback.print_exc()
            self._error(500, "internal", f"服务器内部错误：{type(exc).__name__}")

    def _route_get(self, path: str, query: dict) -> None:
        if path == "/api/health":
            return self._json(review.health(self.conn, __version__, self.db_path))

        if path == "/api/sessions":
            return self._json({"sessions": review.session_list(self.conn)})

        if path.startswith("/api/review/"):
            session_id = path[len("/api/review/"):]
            base = (query.get("base") or [None])[0]
            return self._json(review.build_review(self.conn, session_id, base_session_id=base))

        if path == "/api/compare":
            a = (query.get("a") or [""])[0]
            b = (query.get("b") or [""])[0]
            if not a or not b:
                raise ApiError(400, "bad_request", "需要 a 与 b 两个场次号")
            return self._json(review.compare(self.conn, a, b))

        if path.startswith("/api/report/") and path.endswith(".html"):
            session_id = path[len("/api/report/"):-len(".html")]
            data = review.build_review(self.conn, session_id)
            return self._send(200, report.render_html(data).encode("utf-8"),
                              "text/html; charset=utf-8")

        if path.startswith("/api/export/") and path.endswith(".csv"):
            session_id = path[len("/api/export/"):-len(".csv")]
            orders = [dict(row) for row in db.session_orders(self.conn, session_id)]
            if not orders:
                raise ApiError(404, "not_found", f"场次不存在或没有订单：{session_id}")
            return self._send(200, report.render_csv(orders).encode("utf-8"),
                              "text/csv; charset=utf-8")

        raise ApiError(404, "not_found", f"没有这个接口：{path}")

    def _route_static(self, path: str) -> None:
        name = "index.html" if path in ("/", "") else path.lstrip("/")
        if name.startswith("static/"):
            name = name[len("static/"):]
        candidate = (WEB_DIR / name).resolve()
        if not str(candidate).startswith(str(WEB_DIR.resolve())) or not candidate.is_file():
            raise ApiError(404, "not_found", f"文件不存在：{path}")
        content_type = STATIC_TYPES.get(candidate.suffix, "application/octet-stream")
        return self._send(200, candidate.read_bytes(), content_type)


def make_server(db_path: str, *, host: str = "127.0.0.1", port: int = 8000,
                token: str = "", quiet: bool = True) -> HTTPServer:
    """构造 server（不启动），方便测试里用随机端口。"""
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        raise ValueError("监听非本机地址时必须提供 --token，否则运营数据会直接暴露到网络")

    conn = db.connect(db_path)
    handler = type("BoundHandler", (Handler,), {
        "conn": conn, "db_path": str(db_path), "token": token, "quiet": quiet,
    })
    return HTTPServer((host, port), handler)


def serve(db_path: str, *, host: str = "127.0.0.1", port: int = 8000,
          token: str = "", quiet: bool = True) -> None:
    server = make_server(db_path, host=host, port=port, token=token, quiet=quiet)
    shown_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    print(f"live-ops-copilot 已启动：http://{shown_host}:{server.server_port}")
    print(f"数据库：{db_path}"
          + ("（已启用 token 鉴权）" if token else "（仅本机访问，无 token）"))
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
