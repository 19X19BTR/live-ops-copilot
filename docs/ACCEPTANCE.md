# 验收清单（ACCEPTANCE）

> 客户签收前逐条跑一遍。每条都是可复制的命令 + 期望结果，**不需要懂代码**。

前置：

```bash
cd /opt/liveops
DB=/var/lib/liveops/data.db
BASE=http://127.0.0.1:8000
```

## 1. 环境自检通过

```bash
python3 -m liveops doctor
```

期望：5 项全部 `✓`，最后一行 `结论：可以启动`

## 2. 服务能起来并响应

```bash
curl -s $BASE/api/health
```

期望：返回 JSON，含 `"status": "ok"`、正确的 `sessions` 与 `orders` 数量

## 3. 数据能导入（幂等）

```bash
# 导入示例数据
python3 -m liveops import --db $DB --samples

# 再导一次，检查不翻倍
python3 -m liveops import --db $DB --samples
curl -s $BASE/api/sessions | head -c 120
```

期望：第二次导入显示「新增 0，更新 N」，`sessions` 数量不变

## 4. 场次列表能显示

```bash
curl -s $BASE/api/sessions | python3 -m json.tool | head -20
```

期望：每场都有 `session_id`、`gmv`、`refund_rate`、`uv_value`

## 5. 复盘接口给全量结论

```bash
curl -s "$BASE/api/review/20261120-晚场" | python3 -m json.tool | head -40
```

期望返回五块内容：`metrics`（指标）、`attribution`（归因）、`findings`（诊断）、
`assortment`（排品）、`script_audit`（话术）

## 6. 归因可核对

```bash
curl -s "$BASE/api/compare?a=20261120-晚场&b=20261121-晚场" | python3 -m json.tool
```

期望：`attribution.method` 为 `log`，三个因子 `contrib_pt` 之和与 `delta_pct` 同量级（误差 < 0.5pt）

## 7. 报告能打开、能转发

```bash
curl -s -o /tmp/report.html "$BASE/api/report/20261120-晚场.html"
wc -c /tmp/report.html
```

期望：文件 5–50 KB；浏览器打开能看到 KPI、归因条、诊断卡片、排品表、话术分
（报告是自包含的，可以直接邮件转发）

## 8. 安全默认生效

```bash
# 8.1 默认只监听本机
ss -lntp | grep 8000        # 期望 127.0.0.1:8000，不是 0.0.0.0

# 8.2 对外监听不给 token 必须拒绝启动
python3 -m liveops serve --db $DB --host 0.0.0.0 --port 8001
# 期望：报错「监听非本机地址时必须提供 --token」，退出码 2

# 8.3 带 token 时未授权请求被拒
python3 -m liveops serve --db $DB --port 8002 --token demo &
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8002/api/health   # 期望 401
curl -s -o /dev/null -w "%{http_code}\n" -H "X-Auth-Token: demo" \
     http://127.0.0.1:8002/api/health                                       # 期望 200
kill %1
```

## 9. 备份可恢复（交付方现场演示）

```bash
sqlite3 $DB ".backup '/tmp/acceptance-backup.db'"
ls -lh /tmp/acceptance-backup.db
```

期望：备份文件存在且大小接近原库。**恢复演练**按 `docs/RUNBOOK.md` 第 4 节做。

## 签字

| # | 验收项 | 结果 | 备注 |
|---|---|---|---|
| 1 | 环境自检通过 | ☐ | |
| 2 | 服务响应正常 | ☐ | |
| 3 | 导入幂等 | ☐ | |
| 4 | 场次列表 | ☐ | |
| 5 | 复盘接口完整 | ☐ | |
| 6 | 归因可核对 | ☐ | |
| 7 | 报告可转发 | ☐ | |
| 8 | 安全默认生效 | ☐ | |
| 9 | 备份可恢复 | ☐ | |

| 角色 | 姓名 | 签字 | 日期 |
|---|---|---|---|
| 交付方 | 唐瑞 | | |
| 客户方 | | | |

遗留问题：

1.
