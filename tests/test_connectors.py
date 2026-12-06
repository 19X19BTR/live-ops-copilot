#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台取数层测试：金额单位、成功码、分页参数、幂等同步。

全部离线跑（FixtureTransport），CI 里不联外网。
"""
from __future__ import annotations

import pytest

from liveops import db as dbmod
from liveops.connectors import (APIError, DoudianClient, FetchError, FixtureTransport,
                                QianchuanClient, Response, UrllibTransport,
                                normalize_campaign_row, normalize_order_row)
from liveops import sync as S


# ---------------------------------------------------------------- 归一化
def test_campaign_money_fen_to_yuan():
    """千川金额是分。不除 100，ROI 会差 100 倍，而且报表看起来「有数」。"""
    row = normalize_campaign_row({
        "dimensions": {"stat_time": "2026-12-01", "cdp_project_id": "P1"},
        "metrics": {"stat_cost": 150000, "total_pay_amount": 420000, "total_pay_order_count": 26},
    })
    assert row["spend"] == 1500.0
    assert row["revenue"] == 4200.0
    assert row["orders"] == 26
    assert row["date"] == "2026-12-01"


def test_campaign_missing_fields_fall_back():
    row = normalize_campaign_row({})
    assert row["spend"] == 0.0 and row["orders"] == 0
    assert row["plan"] == "未知计划"


def test_order_row_takes_sku_as_product():
    row = normalize_order_row({
        "order_id": "O1", "pay_amount": "299.00",
        "sku_order_list": [{"sku_id": "SKU-1", "item_num": 1}],
    })
    assert row["product"] == "SKU-1"
    assert row["paid"] == 299.0


def test_order_row_without_items():
    row = normalize_order_row({"order_id": "O2", "sku_id": "SKU-9", "pay_amount": 10})
    assert row["product"] == "SKU-9"


# ---------------------------------------------------------------- 客户端
def test_qianchuan_uses_header_token():
    seen = {}

    class Spy:
        def request(self, method, url, *, params=None, headers=None, timeout=10.0):
            seen.update(headers or {})
            return Response(200, b'{"code":0,"data":{"list":[]}}')

    c = QianchuanClient("tok123", "adv1", transport=Spy())
    list(c.iter_ad_report(start_date="2026-12-01", end_date="2026-12-01"))
    assert seen.get("Access-Token") == "tok123"


def test_doudian_accepts_code_10000():
    """抖店成功码是 10000；写死 0 会把成功当失败。"""
    payload = {"code": 10000, "data": {"order_list": [
        {"order_id": "D1", "pay_amount": "9.9", "sku_order_list": [{"sku_id": "K"}]}]}}
    t = FixtureTransport({"GET /order/searchList": payload})
    c = DoudianClient("k", "s", "t", transport=t)
    rows = list(c.iter_orders(start_time="a", end_time="b"))
    assert rows[0]["order_id"] == "D1"


def test_doudian_rejects_code_0():
    t = FixtureTransport({"GET /order/searchList": {"code": 0, "data": {"order_list": []}}})
    c = DoudianClient("k", "s", "t", transport=t)
    with pytest.raises(APIError):
        list(c.iter_orders(start_time="a", end_time="b"))


def test_retries_on_429_then_succeeds():
    class Flaky:
        def __init__(self):
            self.n = 0

        def request(self, method, url, *, params=None, headers=None, timeout=10.0):
            self.n += 1
            if self.n == 1:
                return Response(429, b'{"code":429}')
            return Response(200, b'{"code":0,"data":{"list":[]}}')

    slept = []
    c = QianchuanClient("t", "a", transport=Flaky())
    c._c.sleep = slept.append
    list(c.iter_ad_report(start_date="2026-12-01", end_date="2026-12-01"))
    assert slept, "重试之间应该有退避等待"


def test_connection_error_raises_fetch_error():
    with pytest.raises(FetchError):
        UrllibTransport().request("GET", "http://127.0.0.1:1/x", timeout=0.2)


# ---------------------------------------------------------------- 同步
@pytest.fixture()
def tmpdb(tmp_path):
    p = tmp_path / "t.db"
    conn = dbmod.connect(p)
    yield str(p), conn
    conn.close()


def test_sync_twice_is_idempotent(tmpdb):
    path, conn = tmpdb
    conn.close()
    first = S.run(path, ["qianchuan", "doudian"], "2026-12-01", "2026-12-01", dry_run=True)
    second = S.run(path, ["qianchuan", "doudian"], "2026-12-01", "2026-12-01", dry_run=True)
    assert first["sources"]["qianchuan"]["inserted"] == 2
    assert second["sources"]["qianchuan"]["inserted"] == 0
    assert second["sources"]["qianchuan"]["updated"] == 2

    conn = dbmod.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
    conn.close()


def test_sync_records_import_history(tmpdb):
    path, conn = tmpdb
    conn.close()
    S.run(path, ["qianchuan"], "2026-12-01", "2026-12-01", dry_run=True)
    conn = dbmod.connect(path)
    rows = conn.execute("SELECT kind FROM imports").fetchall()
    assert any("sync:campaigns" in r["kind"] for r in rows)
    conn.close()


def test_dry_run_missing_credentials_skips(tmp_path, monkeypatch):
    for k in ("LIVEOPS_QC_ACCESS_TOKEN", "LIVEOPS_DD_APP_KEY", "LIVEOPS_DD_APP_SECRET"):
        monkeypatch.delenv(k, raising=False)
    out = S.run(str(tmp_path / "x.db"), ["qianchuan"], "2026-12-01", "2026-12-01", dry_run=False)
    assert out["sources"]["qianchuan"]["skipped"] == "凭据未配置"
    assert out["ok"] is True


def test_fixtures_loaded_with_double_underscore():
    fx = S.load_fixtures()
    assert "GET /open_api/v1.0/report/ad/get" in fx
    assert "GET /order/searchList" in fx
