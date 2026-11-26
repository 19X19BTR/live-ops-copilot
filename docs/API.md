# API 契约（API）

Base URL：`http://127.0.0.1:8000`（默认只绑本机）

统一约定：

- 请求/响应均为 `application/json; charset=utf-8`
- 错误格式：`{"error": {"code": "...", "message": "..."}}`
- 若启动时带了 `--token`，所有 `/api/*` 请求必须带 `X-Auth-Token` 头（或 `?token=`）
- 请求体上限 8 MB，超限返回 `413`

## 1. 健康检查

`GET /api/health` → `200`

```json
{"status": "ok", "version": "1.0.0", "db": "/var/lib/liveops/data.db",
 "sessions": 3, "orders": 187}
```

## 2. 导入

`POST /api/import` → `200`

请求体：

```json
{"kind": "orders", "filename": "orders.csv", "content": "订单号,商品名称,...\n..."}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `kind` | ✅ | `sessions` / `orders` / `products` / `campaigns` / `scripts` |
| `filename` | | 仅用于回显与审计 |
| `content` | ✅ | CSV 原文（**不接受服务器文件路径**，防任意文件读取） |

响应：

```json
{"kind": "orders", "rows": 64, "inserted": 60, "updated": 4,
 "duplicates": 4, "skipped": 0, "sha256": "ab12..."}
```

错误：缺列 → `400 {"error":{"code":"schema","message":"缺少必需的列：支付金额…实际读到的列：…"}}`；坏行 → `400` 且 `message` 带行号。

## 3. 场次列表

`GET /api/sessions` → `200`

```json
{"sessions": [{"session_id": "20261120-晚场", "started_at": "2026-11-20 19:00",
  "minutes": 240, "gmv": 6806.0, "net_gmv": 4240.0, "refund_rate": 0.377,
  "uv_value": 1.32, "orders": 55}]}
```

## 4. 场次复盘

`GET /api/review/<session_id>[?base=<另一个场次>]` → `200`

```json
{"session": {"session_id": "...", "gmv": 6806.0, "...": "..."},
 "metrics": {"gmv": 6806.0, "net_gmv": 4240.0, "refund_rate": 0.377,
             "avg_order_value": 123.7, "uv_value": 1.32, "conversion_rate": 0.0172,
             "gmv_per_hour": 1701.5, "top_product_share": 0.36,
             "sku_80": 3, "peak_hour": "20:00"},
 "attribution": {"method": "log", "base": "20261121-晚场",
                 "delta_pct": -0.361,
                 "factors": [{"name": "UV", "contrib_pt": -0.28},
                             {"name": "CVR", "contrib_pt": -0.05},
                             {"name": "AOV", "contrib_pt": -0.03}]},
 "products": [{"product": "防晒衣", "orders": 16, "gmv": 2451.0, "refund_rate": 0.31,
               "share": 0.36}],
 "hourly": {"19:00": 0.0, "20:00": 2100.0},
 "findings": [{"level": "risk", "code": "refund_high", "title": "退款率 37.7% 偏高",
               "detail": "...", "action": "..."}],
 "assortment": {"feasible": true, "picks": [{"product": "...", "reason": "..."}],
                "price_bands": {"low": 2, "mid": 2, "high": 1}},
 "script_audit": {"score": 62, "items": [{"name": "钩子", "hit": true, "detail": "..."}]}}
```

未找到场次 → `404 {"error":{"code":"not_found","message":"场次不存在：xxx"}}`

## 5. 场次对比

`GET /api/compare?a=<id>&b=<id>` → `200`

```json
{"a": {"session_id": "...", "gmv": 6806.0}, "b": {"session_id": "...", "gmv": 10663.0},
 "attribution": {"method": "log", "delta_pct": 0.567,
                 "factors": [{"name": "UV", "contrib_pt": -0.21},
                             {"name": "CVR", "contrib_pt": 0.62},
                             {"name": "AOV", "contrib_pt": 0.16}]}}
```

## 6. 话术审计

`POST /api/audit/script` → `200`

```json
{"text": "姐妹们看这个防晒衣，UPF50+，实测 3 小时不闷汗，今天限时 129 只要 99，扣 1 上车"}
```

响应：

```json
{"score": 78,
 "items": [{"name": "钩子", "hit": false, "detail": "前 30 字没有提问/痛点/数字"},
           {"name": "卖点", "hit": true, "detail": "命中：UPF50+、实测、3 小时"},
           {"name": "信任", "hit": true, "detail": "命中：实测"},
           {"name": "促单", "hit": true, "detail": "命中：限时、只要 99、扣 1"}],
 "banned": [],
 "suggestions": ["开场加一句提问，例如「有没有人跟我一样夏天一出门就闷汗？」"]}
```

`text` 为空 → `400 {"error":{"code":"bad_request","message":"text 不能为空"}}`

## 7. 报告与导出

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/report/<session_id>.html` | 自包含 HTML（可直接另存转发） |
| GET | `/api/export/<session_id>.csv` | 场次订单明细 CSV（`text/csv; charset=utf-8`，带 BOM） |

## 8. 静态资源

| 路径 | 说明 |
|---|---|
| `GET /` | 单页应用 |
| `GET /static/app.js` `/static/style.css` | 前端资源 |

## 9. 错误码约定

| HTTP | code | 场景 |
|---|---|---|
| 400 | `bad_request` | JSON 解析失败、必填字段缺失 |
| 400 | `schema` | CSV 缺列/格式错（message 含实际列名或行号）|
| 401 | `unauthorized` | 未带 token 或 token 不匹配 |
| 404 | `not_found` | 场次/文件不存在 |
| 413 | `payload_too_large` | 请求体超 8 MB |
| 500 | `internal` | 未预期异常（message 通用，堆栈只进日志）|
