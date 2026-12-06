#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把平台数据拉进本地库，替代「手工导 CSV 再 import」。

    # 离线演练（走 fixtures，不联网、不碰真实库）
    python -m liveops.sync --db data.db --since 2026-12-01 --dry-run

    # 真实拉取
    export LIVEOPS_QC_ACCESS_TOKEN=...  LIVEOPS_QC_ADVERTISER_ID=...
    export LIVEOPS_DD_APP_KEY=...       LIVEOPS_DD_APP_SECRET=...  LIVEOPS_DD_ACCESS_TOKEN=...
    python -m liveops.sync --db data.db --since 2026-12-01

为什么单开一个模块而不是塞进 cli：
拉数涉及网络、凭据、重试，和「读库做分析」是两种关注点。
分开之后，归因/规则/排品/话术四个引擎完全不用感知数据从哪来。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from . import db as dbmod
from .connectors import (DoudianClient, FetchError, FixtureTransport, QianchuanClient,
                         APIError)

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures"


def load_fixtures() -> dict[str, Any]:
    """fixtures/<METHOD>__<path__segments>.json → {"METHOD /path": payload}"""
    if not FIXTURE_DIR.exists():
        return {}
    out: dict[str, Any] = {}
    for path in sorted(FIXTURE_DIR.glob("*.json")):
        method, _, rest = path.stem.partition("__")
        route = "/" + rest.replace("__", "/")
        out[f"{method.upper()} {route}"] = json.loads(path.read_text(encoding="utf-8"))
    return out


def build_clients(dry_run: bool) -> dict[str, Any]:
    if dry_run:
        t = FixtureTransport(load_fixtures())
        return {
            "qianchuan": QianchuanClient("dry", "dry", transport=t),
            "doudian": DoudianClient("dry", "dry", "dry", transport=t),
        }
    clients: dict[str, Any] = {}
    qc = os.environ.get("LIVEOPS_QC_ACCESS_TOKEN", "")
    if qc:
        clients["qianchuan"] = QianchuanClient(qc, os.environ.get("LIVEOPS_QC_ADVERTISER_ID", ""))
    dd_key = os.environ.get("LIVEOPS_DD_APP_KEY", "")
    dd_secret = os.environ.get("LIVEOPS_DD_APP_SECRET", "")
    if dd_key and dd_secret:
        clients["doudian"] = DoudianClient(dd_key, dd_secret,
                                           os.environ.get("LIVEOPS_DD_ACCESS_TOKEN", ""))
    return clients


def sync_campaigns(conn, client: QianchuanClient, since: str, until: str) -> dict:
    rows = []
    for rec in client.iter_ad_report(start_date=since, end_date=until):
        rec.setdefault("clicks", 0)
        rows.append(rec)
    stats = dbmod.bulk_upsert(conn, "campaigns", rows) if rows else {"inserted": 0, "updated": 0}
    dbmod.record_import(conn, kind="sync:campaigns", filename=f"qianchuan {since}~{until}",
                        stats=stats)
    return stats


def sync_orders(conn, client: DoudianClient, since: str, until: str) -> dict:
    rows = []
    for rec in client.iter_orders(start_time=since, end_time=until):
        if not rec.get("order_id"):
            continue
        rec.setdefault("session_id", None)
        rec.setdefault("category", "未分类")
        rows.append(rec)
    stats = dbmod.bulk_upsert(conn, "orders", rows) if rows else {"inserted": 0, "updated": 0}
    dbmod.record_import(conn, kind="sync:orders", filename=f"doudian {since}~{until}",
                        stats=stats)
    return stats


def run(db_path: str, sources: list[str], since: str, until: str, dry_run: bool) -> dict:
    conn = dbmod.connect(db_path)
    clients = build_clients(dry_run)
    result: dict[str, Any] = {"dry_run": dry_run, "since": since, "until": until, "sources": {}}
    ok = True
    try:
        for name in sources:
            client = clients.get(name)
            if client is None:
                result["sources"][name] = {"skipped": "凭据未配置"}
                continue
            try:
                if name == "qianchuan":
                    result["sources"][name] = sync_campaigns(conn, client, since, until)
                elif name == "doudian":
                    result["sources"][name] = sync_orders(conn, client, since, until)
            except (FetchError, APIError) as exc:
                ok = False
                result["sources"][name] = {"error": str(exc)[:200]}
        result["counts"] = dbmod.counts(conn)
    finally:
        conn.close()
    result["ok"] = ok
    return result


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="从千川/抖店拉数进本地库")
    ap.add_argument("--db", default=os.environ.get("LIVEOPS_DB", "data.db"))
    ap.add_argument("--source", default="all", help="all / qianchuan / doudian")
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", default=datetime.now().strftime("%Y-%m-%d"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    sources = ["qianchuan", "doudian"] if args.source == "all" else \
        [s.strip() for s in args.source.split(",") if s.strip()]
    out = run(args.db, sources, args.since, args.until, args.dry_run)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
