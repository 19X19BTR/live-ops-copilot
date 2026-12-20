# live-ops-copilot · 直播运营智能分析平台

[![CI](https://github.com/19X19BTR/live-ops-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/19X19BTR/live-ops-copilot/actions/workflows/ci.yml)

> 给中小电商团队的**私有化**直播运营分析系统：导入 CSV → 归因诊断 → 排品建议 → 话术审计 → 一键出报告。
> 零第三方依赖、单文件 SQLite、一条命令部署、客户自己就能维护。

这个项目不是"又一个脚本"，而是按 **FDE（Forward Deployed Engineer）的完整交付链路**做的：
**需求 → 设计 → 实现 → 部署 → 验收**。需求文档先于代码存在。

| 文档 | 内容 |
|---|---|
| [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) | 需求：用户故事、功能需求 FR-1~10、非功能需求、明确的范围外 |
| [docs/DESIGN.md](docs/DESIGN.md) | 设计：架构、数据模型、归因算法、规则引擎、安全设计、取舍 |
| [docs/API.md](docs/API.md) | 接口契约：9 个接口 + 错误码约定 |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | 运维手册：启停、备份恢复、常见故障、回滚 |
| [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) | 验收清单：9 条，每条带 curl 命令和期望结果 |

---

## 解决什么问题

中小直播团队的数据是散的：订单在抖店后台、场次在中控、投流在千川、话术在备忘录。每天复盘靠人导表做透视，一场 40 分钟，而且每场口径还不一样。

买 SaaS？客户不同意数据出内网。所以需要一个**装在自己服务器上、断网也能用**的系统。

## 30 秒跑起来

```bash
git clone https://github.com/19X19BTR/live-ops-copilot.git
cd live-ops-copilot

python3 -m liveops doctor                     # 部署前自检（5 项）
python3 -m liveops import --db data.db --samples   # 导入合成示例数据
python3 -m liveops review --db data.db --session 20261120-晚场 --html report.html
python3 -m liveops serve --db data.db         # 浏览器打开 http://127.0.0.1:8000
```

要求：Python 3.9+，**没有任何 pip 依赖**（不需要 pandas / Flask / numpy）。

---

## 五块核心能力

### 1. 导入：CSV 进，幂等落库

```csv
订单号,场次,商品名称,类目,支付金额,退款金额,下单时间
SO880001,20261120-晚场,冰丝防晒衣,服装,129,0,2026-11-20 19:12:00
```

- 列名兼容别名：「实付金额 / 支付金额 / paid_amount」都认
- **幂等**：同一批订单重复导入，GMV 不会翻倍（`order_id` 做主键，`ON CONFLICT` 更新）
- **整批事务**：任何一行有问题整批回滚，不会留下"导了一半"的脏数据
- 缺列时报错带**实际读到的列名**；坏行报**行号**
- 订单没写场次时，按「下单时间落在开播~下播区间」自动归场

### 2. 归因：钱为什么多/少了

`GMV = UV × 转化率 × 客单价`，取对数后可加，所以三个因子能直接拆贡献：

```
GMV 下降 37.3%，主要来自流量（-23.0pt）
  UV    ████████████████████  -23.0pt
  CVR   █████                 -8.4pt
  AOV   ███                   -5.9pt
```

- 对数分解三项之和 = 总变化（测试里校验误差 < 0.05pt）
- 任一因子为 0 时自动退化为**绝对差分法**，并标注 `method: "absolute"`（不假装能算）

### 3. 规则诊断：JSON 可配置，改阈值不改代码

```json
{"code": "refund_risk", "level": "risk", "family": "refund_rate",
 "when": {"metric": "refund_rate", "op": ">=", "value": 0.3},
 "title": "退款率 {refund_rate} 偏高",
 "detail": "本场 GMV {gmv}，其中退款 {refund}。",
 "action": "先看退款原因分布（品质/发货/描述不符），再判断是不是话术把货讲过头了。"}
```

- 支持 `>= <= > < ==`；支持 `when.all` 多条件
- **同族去重**：退款率 47% 时不该同时报「偏高 30%」和「略高 20%」，只留最严重的一条
- **写错指标名直接报错**——静默忽略规则等于客户以为在监控，其实没生效

### 4. 排品建议：约束 + 可解释

约束：低/中/高价格带各 ≥1、单品占比 ≤45%、退款率 ≤30%、选 N 个。

```
1. 射频美容仪 Pro   [高] 占比 30%  期望净贡献 2,700 元｜退款率 0.0%｜高价格带
2. 家用美容仪        [高] 占比 29%  期望净贡献 1,700 元｜退款率 14.7%｜高价格带
3. 轻量防晒帽        [中] 占比 17%  ...
```

- 打分：`均价 × 可售估计 × (1 − 退款率)`，库存封顶防推荐断货品
- 同品类第二个品降权 10%，避免整盘都是同一种货
- **算不出可行解时不硬凑**：返回 `feasible: false` + 未满足的约束 + **放宽建议**（"把上限放到 72% 或补 2 个同价格带候选"）

### 5. 话术审计：结构评分 + 广告法红线

```
评分：82 / 100（四类结构各 25 分）
  ✓ 钩子：命中「有没有」
  ✓ 卖点：命中「UPF50+」「3 小时」
  ✓ 信任：命中「检测报告」
  ✓ 促单：命中「限时」「前 50 单」「扣 1」
```

命中绝对化用语（全网最低/绝对/100%/第一/顶级…）**直接扣分并标红**——这是广告法违规项，不是"优化建议"。

---

## Web 界面（原生 JS，无构建、无 CDN）

- 场次列表 → 点开看指标、归因条、诊断卡片、排品表、话术分
- 导入 CSV：浏览器读文本后提交，文件不出本机
- 话术体检：粘贴一段立刻出分

前端只有一个 `index.html` + 一个 `app.js` + 一个 `style.css`，客户内网断网也能用。

## HTTP API

```bash
curl -s localhost:8000/api/health
curl -s localhost:8000/api/sessions
curl -s "localhost:8000/api/review/20261120-晚场"
curl -s "localhost:8000/api/compare?a=20261120-晚场&b=20261121-晚场"
curl -s -X POST localhost:8000/api/audit/script -d '{"text":"全网最低，扣1上车"}'
curl -s -o report.html "localhost:8000/api/report/20261120-晚场.html"
```

详见 [docs/API.md](docs/API.md)。

## 安全默认

| 风险 | 处理 |
|---|---|
| 运营数据裸奔到公网 | 默认只绑 `127.0.0.1`；`--host 0.0.0.0` 且没给 `--token` → **拒绝启动** |
| token 被 URL 记录 | 支持 `?token=` 但文档优先推 `X-Auth-Token` 头 |
| 任意文件读取 | HTTP 导入接口**只接受 CSV 文本**，不接受服务器路径 |
| XSS | 报告里所有用户输入走 `html.escape`（测试覆盖 `<script>` 注入） |
| 堆栈泄露目录结构 | 500 只返回 `{error:{code:"internal"}}`，堆栈只进日志 |
| 大请求打满内存 | 请求体上限 8 MB，超限 413 |

## 部署

```bash
./deploy/install.sh --prefix /opt/liveops --samples     # 检查环境 → 建目录 → 初始化 → 导入示例
sudo ./deploy/install.sh --prefix /opt/liveops --systemd  # 额外装 systemd 服务
```

- `deploy/liveops.service`：systemd unit（含 `ProtectSystem=strict`、非 root 运行）
- `deploy/nginx.conf.example`：反代 + HTTPS + `X-Robots-Tag: noindex`
- 运维手册 [docs/RUNBOOK.md](docs/RUNBOOK.md)：备份用 `sqlite3 .backup`（不是 `cp`），恢复、回滚、常见故障全有

## 测试

```bash
python -m unittest discover -s tests -t .
```

**145 个用例**，零依赖，跑完约 14 秒（含真实 HTTP 请求）：

| 文件 | 覆盖 |
|---|---|
| `test_db.py` | 建表、幂等、事务回滚、导入审计、查询 |
| `test_importers.py` | 别名、缺列报实际列名、坏行行号、时间格式、自动归场 |
| `test_metrics.py` | 8 个指标口径、除零、帕累托、归因对数可加性、退化路径 |
| `test_rules.py` | 校验报错、触发/不触发、同族去重、多条件、占位符渲染 |
| `test_assortment.py` | 价格带覆盖、库存、退款率剔除、不可行原因与放宽建议、同品类降权 |
| `test_script_audit.py` | 四类结构、绝对化用语、多段加权 |
| `test_report.py` | HTML 内容、自包含、XSS 转义、Markdown、CSV 带 BOM |
| `test_api.py` | **真实起服务**打全套接口、401/400/404/413、目录穿越、对外监听拦截 |
| `test_cli.py` | init/import/review/export/audit/doctor 行为与返回码 |

## 指标口径（固定，不允许两套）

| 指标 | 公式 | 说明 |
|---|---|---|
| GMV | Σ 支付金额 | 含退款 |
| 净成交 | Σ(支付 − 退款) | |
| 退款率 | 退款 / **GMV** | 用净成交做分母会低估退款 |
| 客单价 | GMV / 订单数 | |
| UV 价值 | **净成交** / 累计观看 | 用 GMV 会虚高高退款场次 |
| 转化率 | 订单数 / 累计观看 | |
| 时均 GMV | GMV / 时长 | 剔除"播得久卖得多"的错觉 |
| 单品集中度 | 最大单品 GMV / GMV | 结构风险 |
| 帕累托 SKU | 贡献 80% GMV 所需 SKU 数 | 货盘健康度 |

## 已知限制（写清楚，不藏着）

1. **单机单用户**：单线程 HTTP + SQLite，不做并发多写/多租户（README 与 DESIGN 都标注）
2. **只做 CSV 导入**：不接抖店/千川 API（需要企业资质）；也不做自动上下架/改价
3. **不依赖大模型**：LLM 只在 `llm.py` 留接口，默认纯规则（可解释、可离线、结果稳定）
4. **排品是贪心不是最优解**：可解释性优先；同品类集中问题需人工判断
5. **跨场订单**（23:50 下单、次日 00:10 支付）会归到下单那一场
6. **商品名要做归一**：同一 SKU 多个名字会被统计成多个品
7. **示例数据全合成**：`examples/generate_samples.py` 生成，数字虚构，不含任何真实业务数据

## 为什么这样做（FDE 视角的取舍）

- **零依赖**：客户内网 pip 装不了包，`http.server` + `sqlite3` 足够撑 1–5 人团队
- **需求先行**：`docs/REQUIREMENTS.md` 里明确写了"不做什么"，避免交付时被无限加需求
- **有验收单**：`docs/ACCEPTANCE.md` 让客户自己跑 9 条命令验收，交付有终点
- **有运维手册**：客户运维能独立启停/备份/回滚，交付方不必长期驻场
- **规则可配置**：类目不同阈值不同，客户自己改 JSON 就能调，不用等我发版

## License

MIT

## 数据从哪来：平台取数

不再只有「手工导 CSV」。`liveops/connectors.py` 直接对接两个平台：

| | 千川（投放报表） | 抖店（订单） |
|---|---|---|
| 成功码 | `0` | **`10000`** |
| 分页参数 | `page` / `page_size` | **`page` / `size`** |
| 认证 | `Access-Token` 请求头 | 参数 + 签名 |
| 金额 | **分 → 元**（/100） | 元 |

```bash
# 离线演练：走 fixtures/，不联网
python -m liveops.sync --db data.db --since 2026-12-01 --dry-run

# 真实拉数
export LIVEOPS_QC_ACCESS_TOKEN=... LIVEOPS_QC_ADVERTISER_ID=...
export LIVEOPS_DD_APP_KEY=... LIVEOPS_DD_APP_SECRET=... LIVEOPS_DD_ACCESS_TOKEN=...
python -m liveops.sync --db data.db --since 2026-12-01
```

拉完照样能跑原来的分析：`python -m liveops.cli review --db data.db`。

数据层同时支持 **SQLite 与 PostgreSQL**——把 `--db` 换成
`postgresql://user:pw@host:5432/liveops` 即可（需要 `pip install "psycopg[binary]"`）。

