#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台取数层：从千川与抖店拉真实数据，替代「手工导 CSV」。

为什么这个仓库也要对接层：
原来的入口是 `liveops import --orders orders.csv`，CSV 从哪来没人管。
真实用法是每天从千川导计划报表、从抖店导订单，再喂进来——中间这一步全靠人。
这个模块把「拉数」自动化，后面归因/规则/排品/话术四个引擎完全不用改。

依赖：仅标准库。不引入 requests，是为了让这个仓库保持「零第三方依赖」的承诺。
"""
from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence


class FetchError(RuntimeError):
    """取数失败。调用方只需要 catch 这一个。"""


class APIError(FetchError):
    def __init__(self, status: int, code: Any, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(f"[{status}/{code}] {message}")


# ---------------------------------------------------------------- 传输
@dataclass
class Response:
    status: int
    body: bytes

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 解析失败一律当接口异常
            raise FetchError(f"响应不是合法 JSON：{self.body[:120]!r}") from exc


class Transport:
    def request(self, method: str, url: str, *, params: Optional[Mapping[str, Any]] = None,
                headers: Optional[Mapping[str, str]] = None, timeout: float = 10.0) -> Response:
        raise NotImplementedError


class UrllibTransport(Transport):
    def request(self, method, url, *, params=None, headers=None, timeout=10.0):
        if params:
            sep = "&" if urllib.parse.urlparse(url).query else "?"
            url = f"{url}{sep}{urllib.parse.urlencode(params, doseq=True)}"
        req = urllib.request.Request(url, headers={"Accept": "application/json", **(headers or {})},
                                     method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return Response(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            return Response(exc.code, exc.read())
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FetchError(f"{method} {url} 失败：{exc}") from exc


class FixtureTransport(Transport):
    """离线传输：按 "METHOD path" 取预置响应。CI 与 --dry-run 用。"""

    def __init__(self, fixtures: Mapping[str, Any]):
        self.fixtures = dict(fixtures)
        self.calls: list[tuple[str, str]] = []

    def request(self, method, url, *, params=None, headers=None, timeout=10.0):
        path = urllib.parse.urlparse(url).path
        self.calls.append((method.upper(), path))
        payload = self.fixtures.get(f"{method.upper()} {path}")
        if payload is None:
            return Response(404, b'{"code":404,"message":"fixture not found"}')
        return Response(200, json.dumps(payload, ensure_ascii=False).encode("utf-8"))


# ---------------------------------------------------------------- 客户端
@dataclass
class _Client:
    base_url: str
    transport: Transport = field(default_factory=UrllibTransport)
    timeout: float = 10.0
    max_attempts: int = 4
    base_delay: float = 0.4
    max_delay: float = 6.0
    qps: float = 3.0
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    success_codes: Sequence[Any] = (0, "0")
    _next_at: float = 0.0

    def _throttle(self) -> None:
        interval = 1.0 / max(0.001, self.qps)
        now = self.clock()
        wait = max(0.0, self._next_at - now)
        self._next_at = max(now, self._next_at) + interval
        if wait > 0:
            self.sleep(wait)

    def get(self, path: str, *, headers: Optional[Mapping[str, str]] = None, **params) -> Any:
        url = self.base_url.rstrip("/") + path
        attempt = 0
        while True:
            attempt += 1
            self._throttle()
            try:
                resp = self.transport.request("GET", url, params=params, headers=headers,
                                              timeout=self.timeout)
            except FetchError:
                if attempt >= self.max_attempts:
                    raise
                self.sleep(min(self.base_delay * 2 ** (attempt - 1), self.max_delay) *
                           (1 + random.uniform(-0.2, 0.2)))
                continue

            if resp.status in (408, 425, 429, 500, 502, 503, 504):
                if attempt >= self.max_attempts:
                    raise APIError(resp.status, "http", f"HTTP {resp.status}")
                self.sleep(min(self.base_delay * 2 ** (attempt - 1), self.max_delay) *
                           (1 + random.uniform(-0.2, 0.2)))
                continue

            body = resp.json()
            code = body.get("code", 0) if isinstance(body, Mapping) else 0
            if code not in self.success_codes:
                raise APIError(resp.status, code, str(body.get("message", "") if isinstance(body, Mapping) else ""))
            return body.get("data") if isinstance(body, Mapping) else body


# ---------------------------------------------------------------- 千川
@dataclass
class QianchuanClient:
    """巨量千川投放报表。金额单位是分，这里统一换成元。"""

    access_token: str
    advertiser_id: str = ""
    base_url: str = "https://api.oceanengine.com"
    transport: Optional[Transport] = None

    def __post_init__(self) -> None:
        self._c = _Client(base_url=self.base_url, transport=self.transport or UrllibTransport(),
                          qps=3.0)

    def iter_ad_report(self, *, start_date: str, end_date: str, page_size: int = 100,
                       advertiser_id: str = "") -> Iterator[dict]:
        adv = advertiser_id or self.advertiser_id
        headers = {"Access-Token": self.access_token}
        page = 1
        while True:
            data = self._c.get(
                "/open_api/v1.0/report/ad/get",
                headers=headers,
                advertiser_id=adv,
                start_date=start_date,
                end_date=end_date,
                page=page,
                page_size=page_size,
                group_by=["STAT_GROUP_BY_FIELD_ID", "STAT_GROUP_BY_FIELD_STAT_TIME"],
            )
            rows = (data or {}).get("list") or []
            for row in rows:
                yield normalize_campaign_row(row)
            if len(rows) < page_size:
                return
            page += 1


def normalize_campaign_row(raw: Mapping[str, Any]) -> dict:
    """拍平成 campaigns 表的列：date / plan / spend / revenue / orders。"""
    def fen(v: Any) -> float:
        try:
            return round(float(v) / 100.0, 2)
        except (TypeError, ValueError):
            return 0.0

    dims = raw.get("dimensions") or {}
    metrics = raw.get("metrics") or {}
    return {
        "date": str(dims.get("stat_time") or raw.get("stat_time") or "")[:10],
        "plan": str(dims.get("cdp_project_id") or dims.get("campaign_id") or "未知计划"),
        "spend": fen(metrics.get("stat_cost")),
        "revenue": fen(metrics.get("total_pay_amount") or metrics.get("pay_order_amount")),
        "orders": int(metrics.get("total_pay_order_count") or metrics.get("pay_order_count") or 0),
        "impressions": int(metrics.get("show_cnt") or metrics.get("total_show_cnt") or 0),
    }


# ---------------------------------------------------------------- 抖店
@dataclass
class DoudianClient:
    """抖店订单。成功码是 10000，不是 0。"""

    app_key: str
    app_secret: str
    access_token: str = ""
    base_url: str = "https://openapi-fxg.jinritemai.com"
    transport: Optional[Transport] = None

    def __post_init__(self) -> None:
        self._c = _Client(base_url=self.base_url, transport=self.transport or UrllibTransport(),
                          qps=4.0, success_codes=(10000, "10000"))

    def iter_orders(self, *, start_time: str, end_time: str, page_size: int = 50) -> Iterator[dict]:
        page = 1
        while True:
            data = self._c.get(
                "/order/searchList",
                app_key=self.app_key,
                access_token=self.access_token,
                start_time=start_time,
                end_time=end_time,
                page=page,
                size=page_size,
            )
            rows = (data or {}).get("order_list") or []
            for row in rows:
                yield normalize_order_row(row)
            if len(rows) < page_size:
                return
            page += 1


def normalize_order_row(raw: Mapping[str, Any]) -> dict:
    def num(v: Any) -> float:
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

    items = raw.get("sku_order_list") or []
    product = (items[0].get("sku_id") if items else raw.get("sku_id")) or "未知商品"
    return {
        "order_id": str(raw.get("order_id") or ""),
        "product": str(product),
        "paid": num(raw.get("pay_amount") or raw.get("order_amount")),
        "refund": num(raw.get("refund_amount")),
        "ordered_at": str(raw.get("pay_time") or raw.get("create_time") or ""),
    }
