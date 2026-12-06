"""SQLite 数据层：建表、幂等写入、查询。

设计要点（详见 docs/DESIGN.md）：
- 订单以 order_id 为主键，靠 ON CONFLICT 实现导入幂等
- 一次导入 = 一个事务，任一行失败整批回滚
- 金额用 REAL 存储（SQLite 无 Decimal），输出时统一保留两位
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    started_at    TEXT NOT NULL,
    ended_at      TEXT NOT NULL,
    peak_online   INTEGER DEFAULT 0,
    total_viewers INTEGER DEFAULT 0,
    new_followers INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS orders (
    order_id   TEXT PRIMARY KEY,
    session_id TEXT,
    product    TEXT NOT NULL,
    category   TEXT DEFAULT '未分类',
    paid       REAL NOT NULL DEFAULT 0,
    refund     REAL NOT NULL DEFAULT 0,
    ordered_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_session ON orders(session_id);

CREATE TABLE IF NOT EXISTS products (
    name       TEXT PRIMARY KEY,
    category   TEXT DEFAULT '未分类',
    cost       REAL DEFAULT 0,
    stock      INTEGER DEFAULT 0,
    price_band TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS campaigns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT NOT NULL,
    plan        TEXT NOT NULL,
    spend       REAL DEFAULT 0,
    revenue     REAL DEFAULT 0,
    orders      INTEGER DEFAULT 0,
    impressions INTEGER DEFAULT 0,
    clicks      INTEGER DEFAULT 0,
    UNIQUE(date, plan)
);

CREATE TABLE IF NOT EXISTS scripts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    segment    TEXT NOT NULL,
    text       TEXT NOT NULL,
    UNIQUE(session_id, segment)
);

CREATE TABLE IF NOT EXISTS findings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    level      TEXT NOT NULL,
    code       TEXT,
    title      TEXT,
    detail     TEXT,
    action     TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_findings_session ON findings(session_id);

CREATE TABLE IF NOT EXISTS imports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    filename    TEXT,
    rows        INTEGER DEFAULT 0,
    inserted    INTEGER DEFAULT 0,
    updated     INTEGER DEFAULT 0,
    sha256      TEXT,
    imported_at TEXT NOT NULL
);
"""


class PgConnection:
    """把 PostgreSQL 连接包装成 sqlite3.Connection 的样子。

    业务代码里大量 `conn.execute("... ?", (...))` 与 `:name` 命名参数，
    如果为了支持 PG 全部改一遍，改动面比收益大。这里做两层转译：
      - `?` → `%s`，`:name` → `%(name)s`
      - 返回的行包成 dict，让 `row["col"]` 继续可用
    代价是每行多一层字典，分析场景（几千行）可以接受。
    """

    def __init__(self, raw):
        self._raw = raw

    @staticmethod
    def _adapt(sql: str) -> str:
        import re
        sql = re.sub(r":([a-zA-Z_][a-zA-Z0-9_]*)", r"%()s", sql)   # 命名参数
        return sql.replace("?", "%s")                                # 位置参数

    def execute(self, sql: str, params=()):
        cur = self._raw.cursor()
        cur.execute(self._adapt(sql), params)
        return _PgCursor(cur)

    def executemany(self, sql: str, seq):
        cur = self._raw.cursor()
        cur.executemany(self._adapt(sql), seq)
        return _PgCursor(cur)

    def executescript(self, script: str) -> None:
        cur = self._raw.cursor()
        cur.execute(script)
        self._raw.commit()

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        self._raw.close()


class _PgCursor:
    def __init__(self, cur):
        self._cur = cur

    def fetchall(self):
        cols = [d[0] for d in (self._cur.description or [])]
        return [dict(zip(cols, row)) for row in self._cur.fetchall()]

    def fetchone(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in (self._cur.description or [])]
        return dict(zip(cols, row))

    def __iter__(self):
        return iter(self.fetchall())


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开（或创建）数据库，并确保表结构存在。

    参数可以是本地路径（SQLite），也可以是 `postgresql://user:pw@host/db`。
    后者需要 `pip install "psycopg[binary]"`。
    """
    target = str(db_path)
    if target.startswith(("postgresql://", "postgres://")):
        dsn = "postgresql://" + target[len("postgres://"):] if target.startswith("postgres://") else target
        try:
            import psycopg  # type: ignore
            raw = psycopg.connect(dsn)
        except ImportError:
            try:
                import psycopg2  # type: ignore
                raw = psycopg2.connect(dsn)
            except ImportError as exc:
                raise RuntimeError(
                    '连 PostgreSQL 需要驱动：pip install "psycopg[binary]"'
                ) from exc
        conn = PgConnection(raw)
        PgConnection.executescript(conn, SCHEMA)
        return conn

    path = Path(db_path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False：HTTP 服务的 serve_forever 跑在另一个线程，
    # 连接在启动线程创建。服务本身单线程处理请求，所以不需要额外加锁。
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


# ---------------- 写入 ----------------
UPSERT_SQL = {
    "sessions": (
        "INSERT INTO sessions (session_id, started_at, ended_at, peak_online, total_viewers, new_followers)"
        " VALUES (:session_id, :started_at, :ended_at, :peak_online, :total_viewers, :new_followers)"
        " ON CONFLICT(session_id) DO UPDATE SET started_at=excluded.started_at,"
        " ended_at=excluded.ended_at, peak_online=excluded.peak_online,"
        " total_viewers=excluded.total_viewers, new_followers=excluded.new_followers",
        "session_id",
    ),
    "orders": (
        "INSERT INTO orders (order_id, session_id, product, category, paid, refund, ordered_at)"
        " VALUES (:order_id, :session_id, :product, :category, :paid, :refund, :ordered_at)"
        " ON CONFLICT(order_id) DO UPDATE SET session_id=excluded.session_id,"
        " product=excluded.product, category=excluded.category, paid=excluded.paid,"
        " refund=excluded.refund, ordered_at=excluded.ordered_at",
        "order_id",
    ),
    "products": (
        "INSERT INTO products (name, category, cost, stock, price_band)"
        " VALUES (:name, :category, :cost, :stock, :price_band)"
        " ON CONFLICT(name) DO UPDATE SET category=excluded.category, cost=excluded.cost,"
        " stock=excluded.stock, price_band=excluded.price_band",
        "name",
    ),
    "campaigns": (
        "INSERT INTO campaigns (date, plan, spend, revenue, orders, impressions, clicks)"
        " VALUES (:date, :plan, :spend, :revenue, :orders, :impressions, :clicks)"
        " ON CONFLICT(date, plan) DO UPDATE SET spend=excluded.spend, revenue=excluded.revenue,"
        " orders=excluded.orders, impressions=excluded.impressions, clicks=excluded.clicks",
        None,   # 复合主键，用 exists 判断新旧
    ),
    "scripts": (
        "INSERT INTO scripts (session_id, segment, text)"
        " VALUES (:session_id, :segment, :text)"
        " ON CONFLICT(session_id, segment) DO UPDATE SET text=excluded.text",
        "id",
    ),
}


def _exists(conn: sqlite3.Connection, kind: str, record: dict, key: str | None) -> bool:
    if kind == "campaigns":
        row = conn.execute("SELECT 1 FROM campaigns WHERE date=? AND plan=?",
                           (record["date"], record["plan"])).fetchone()
    elif kind == "scripts":
        row = conn.execute("SELECT 1 FROM scripts WHERE session_id=? AND segment=?",
                           (record["session_id"], record["segment"])).fetchone()
    elif key:
        row = conn.execute(f"SELECT 1 FROM {kind} WHERE {key}=?", (record[key],)).fetchone()
    else:
        row = None
    return row is not None


def bulk_upsert(conn: sqlite3.Connection, kind: str, records: list[dict]) -> dict:
    """在一个事务里写入一批记录，返回 {inserted, updated, rows}。"""
    if kind not in UPSERT_SQL:
        raise ValueError(f"未知数据类型：{kind}")
    sql, key = UPSERT_SQL[kind]
    inserted = updated = 0
    try:
        for record in records:
            existed = _exists(conn, kind, record, key)
            conn.execute(sql, record)
            inserted += 0 if existed else 1
            updated += 1 if existed else 0
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    return {"rows": len(records), "inserted": inserted, "updated": updated}


def record_import(conn: sqlite3.Connection, *, kind: str, filename: str, stats: dict,
                  sha256: str = "") -> None:
    conn.execute(
        "INSERT INTO imports (kind, filename, rows, inserted, updated, sha256, imported_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (kind, filename, stats.get("rows", 0), stats.get("inserted", 0),
         stats.get("updated", 0), sha256, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()


def save_findings(conn: sqlite3.Connection, session_id: str, findings: list[dict]) -> None:
    """每次复盘把诊断结论存一份，便于以后看趋势。"""
    conn.execute("DELETE FROM findings WHERE session_id=?", (session_id,))
    now = datetime.now().isoformat(timespec="seconds")
    for item in findings:
        conn.execute(
            "INSERT INTO findings (session_id, level, code, title, detail, action, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (session_id, item.get("level", ""), item.get("code", ""), item.get("title", ""),
             item.get("detail", ""), item.get("action", ""), now),
        )
    conn.commit()


# ---------------- 查询 ----------------
def list_sessions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM sessions ORDER BY started_at").fetchall()


def get_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()


def session_orders(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM orders WHERE session_id=? ORDER BY ordered_at", (session_id,)
    ).fetchall()


def all_products(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM products ORDER BY name").fetchall()


def product_history(conn: sqlite3.Connection) -> dict[str, dict]:
    """按商品名汇总历史表现：订单数、GMV、退款、退款率、平均客单价。"""
    rows = conn.execute(
        "SELECT product, COUNT(*) AS orders, SUM(paid) AS gmv, SUM(refund) AS refund,"
        " AVG(paid) AS aov FROM orders GROUP BY product"
    ).fetchall()
    history: dict[str, dict] = {}
    for row in rows:
        gmv = float(row["gmv"] or 0)
        refund = float(row["refund"] or 0)
        history[row["product"]] = {
            "orders": int(row["orders"] or 0),
            "gmv": gmv,
            "refund": refund,
            "refund_rate": (refund / gmv) if gmv else 0.0,
            "aov": float(row["aov"] or 0),
        }
    return history


def campaigns_on(conn: sqlite3.Connection, date: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM campaigns WHERE date=? ORDER BY spend DESC", (date,)).fetchall()


def scripts_for(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM scripts WHERE session_id=? ORDER BY id", (session_id,)
    ).fetchall()


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    result = {}
    for table in ("sessions", "orders", "products", "campaigns", "scripts"):
        result[table] = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
    return result


def imports_history(conn: sqlite3.Connection, limit: int = 20) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM imports ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
