"""报告渲染：自包含 HTML（可直接转发）+ Markdown + CSV 导出。

HTML 不引用任何外部资源（客户内网断网也要能看）。
所有用户输入必须转义——商品名里出现 `<script>` 时不能变成真脚本。
"""
from __future__ import annotations

from datetime import datetime
from html import escape

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--line:#e5e7eb;--text:#111827;--muted:#6b7280;
      --risk:#dc2626;--warn:#d97706;--good:#059669;--accent:#2563eb}
*{box-sizing:border-box}
body{margin:0;padding:32px 20px 64px;background:var(--bg);color:var(--text);
     font:14px/1.65 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1080px;margin:0 auto}
h1{font-size:23px;margin:0 0 6px}
h2{font-size:16px;margin:30px 0 12px;padding-left:10px;border-left:3px solid var(--accent)}
.sub{color:var(--muted);font-size:13px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:18px 0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:13px 15px}
.kpi .label{color:var(--muted);font-size:12px}
.kpi .value{font-size:20px;font-weight:600;margin-top:3px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);
      border-radius:10px;overflow:hidden;font-size:13px}
th,td{padding:8px 12px;text-align:right;border-bottom:1px solid var(--line)}
th{background:#f9fafb;color:var(--muted);font-weight:500;font-size:12px}
th:first-child,td:first-child{text-align:left}
tr:last-child td{border-bottom:none}
.diag{border:1px solid var(--line);border-left-width:4px;border-radius:8px;background:var(--card);
      padding:12px 16px;margin-bottom:10px}
.diag.risk{border-left-color:var(--risk)}.diag.warn{border-left-color:var(--warn)}
.diag.good{border-left-color:var(--good)}
.diag .title{font-weight:600}.diag .detail{color:var(--muted);font-size:13px;margin-top:3px}
.diag .action{font-size:13px;margin-top:6px}.diag .action::before{content:"→ ";color:var(--accent)}
.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:999px;margin-right:6px;
     border:1px solid currentColor}
.tag.risk{color:var(--risk)}.tag.warn{color:var(--warn)}.tag.good{color:var(--good)}
.bars{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px}
.bar-row{display:flex;align-items:center;gap:10px;margin-bottom:8px}
.bar-row:last-child{margin-bottom:0}
.bar-label{width:64px;color:var(--muted);font-size:12px;flex:0 0 auto}
.bar-track{flex:1;background:#f3f4f6;border-radius:4px;height:16px;overflow:hidden}
.bar-fill{height:100%;border-radius:4px;background:var(--accent)}
.bar-fill.neg{background:var(--risk)}
.bar-value{width:80px;text-align:right;font-size:12px;color:var(--muted);flex:0 0 auto}
.note{background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:10px 14px;font-size:13px}
footer{margin-top:36px;color:var(--muted);font-size:12px;text-align:center}
"""

LEVEL_CN = {"risk": "风险", "warn": "注意", "good": "健康"}


def _money(value: float) -> str:
    amount = float(value or 0)
    if abs(amount) >= 10000:
        return f"{amount / 10000:,.2f} 万"
    return f"{amount:,.0f} 元"


def _kpis(metrics: dict) -> str:
    items = [
        ("GMV", _money(metrics["gmv"]), ""),
        ("净成交", _money(metrics["net_gmv"]), f"退款 {_money(metrics['refund'])}"),
        ("订单数", f"{metrics['orders']}", ""),
        ("客单价", f"{metrics['avg_order_value']:,.0f} 元", ""),
        ("UV 价值", f"{metrics['uv_value']:.2f} 元", f"UV {metrics['uv']:,}"),
        ("转化率", f"{metrics['conversion_rate']:.2%}", ""),
        ("退款率", f"{metrics['refund_rate']:.1%}", ""),
        ("时均 GMV", f"{metrics['gmv_per_hour']:,.0f} 元/时", f"{metrics['minutes']} 分钟"),
    ]
    out = []
    for label, value, note in items:
        note_html = f'<div class="sub">{escape(note)}</div>' if note else ""
        out.append(f'<div class="kpi"><div class="label">{escape(label)}</div>'
                   f'<div class="value">{value}</div>{note_html}</div>')
    return "".join(out)


def _attribution_bars(attribution: dict, summary: str) -> str:
    factors = attribution.get("factors") or []
    if not factors:
        return f'<div class="note">{escape(attribution.get("note") or summary)}</div>'
    peak = max(abs(f["contrib_pt"]) for f in factors) or 1
    rows = []
    for factor in factors:
        width = abs(factor["contrib_pt"]) / peak * 100
        cls = "bar-fill neg" if factor["contrib_pt"] < 0 else "bar-fill"
        rows.append(
            f'<div class="bar-row"><div class="bar-label">{escape(factor["label"])}</div>'
            f'<div class="bar-track"><div class="{cls}" style="width:{width:.1f}%"></div></div>'
            f'<div class="bar-value">{factor["contrib_pt"]:+.1f}pt</div></div>'
        )
    return ('<div class="bars">' + "".join(rows) + "</div>"
            + f'<p class="sub">{escape(summary)}（算法：{escape(attribution.get("method", ""))}'
              + (f'，基准：{escape(attribution.get("base", ""))}' if attribution.get("base") else "")
              + "）</p>")


def _findings(items: list[dict]) -> str:
    if not items:
        return '<p class="sub">没有触发任何规则。</p>'
    blocks = []
    for item in items:
        blocks.append(
            f'<div class="diag {escape(item.get("level", ""))}">'
            f'<span class="tag {escape(item.get("level", ""))}">'
            f'{escape(LEVEL_CN.get(item.get("level", ""), item.get("level", "")))}</span>'
            f'<span class="title">{escape(item.get("title", ""))}</span>'
            f'<div class="detail">{escape(item.get("detail", ""))}</div>'
            f'<div class="action">{escape(item.get("action", ""))}</div></div>'
        )
    return "".join(blocks)


def _products_table(products: list[dict], limit: int = 10) -> str:
    if not products:
        return '<p class="sub">本场没有归场订单。</p>'
    head = ("<tr><th>商品</th><th>类目</th><th>订单</th><th>GMV</th><th>退款</th>"
            "<th>净成交</th><th>退款率</th><th>GMV 占比</th></tr>")
    rows = []
    for product in products[:limit]:
        rows.append(
            f'<tr><td>{escape(product["product"])}</td><td>{escape(product["category"])}</td>'
            f'<td>{product["orders"]}</td><td>{_money(product["gmv"])}</td>'
            f'<td>{_money(product["refund"])}</td><td>{_money(product["net_gmv"])}</td>'
            f'<td>{product["refund_rate"]:.1%}</td><td>{product["share"]:.1%}</td></tr>'
        )
    return f"<table>{head}{''.join(rows)}</table>"


def _assortment_block(plan: dict) -> str:
    if not plan or not plan.get("picks"):
        violations = "；".join(plan.get("violations", [])) if plan else "无数据"
        return f'<div class="note">当前约束下排不出可行货盘：{escape(violations)}</div>'
    head = ("<tr><th>顺序</th><th>商品</th><th>价格带</th><th>类目</th>"
            "<th>退款率</th><th>占比</th><th>理由</th></tr>")
    rows = []
    for pick in plan["picks"]:
        rows.append(
            f'<tr><td>{pick["order"]}</td><td>{escape(pick["name"])}</td>'
            f'<td>{escape(pick["band"])}</td><td>{escape(pick["category"])}</td>'
            f'<td>{pick["refund_rate"]:.1%}</td><td>{pick["share"]:.0%}</td>'
            f'<td>{escape(pick["reason"])}</td></tr>'
        )
    note = ""
    if plan.get("violations"):
        note = f'<div class="note">约束提示：{escape("；".join(plan["violations"]))}</div>'
    return f"<table>{head}{''.join(rows)}</table>{note}"


def _script_block(audit: dict) -> str:
    if not audit:
        return '<p class="sub">本场没有话术记录。</p>'
    score = audit.get("score")
    if score is None:
        return f'<p class="sub">{escape("；".join(audit.get("suggestions", [])))}</p>'
    items = "".join(
        f'<tr><td>{escape(item["name"])}</td><td>{"命中" if item["hit"] else "未命中"}</td>'
        f'<td>{escape(item.get("detail", ""))}</td></tr>'
        for item in audit.get("items", [])
    )
    table = f"<table><tr><th>结构</th><th>结果</th><th>说明</th></tr>{items}</table>" if items else ""
    banned = audit.get("banned") or []
    banned_html = (f'<div class="diag risk"><span class="tag risk">合规</span>'
                   f'<span class="title">出现绝对化用语：{escape("、".join(banned))}</span>'
                   f'<div class="detail">直播中说这类词属于广告法违规，可能被举报罚款</div></div>'
                   if banned else "")
    tips = "".join(f"<li>{escape(tip)}</li>" for tip in audit.get("suggestions", []))
    return (f'<p><b>话术评分：{score} / 100</b></p>{banned_html}{table}'
            + (f"<ul>{tips}</ul>" if tips else ""))


def _campaigns_block(campaigns: dict) -> str:
    items = campaigns.get("items") or []
    if not items:
        return '<p class="sub">这一天没有投流数据。</p>'
    rows = "".join(
        f'<tr><td>{escape(item["plan"])}</td><td>{_money(item["spend"])}</td>'
        f'<td>{_money(item["revenue"])}</td><td>{item["roi"]:.2f}</td></tr>'
        for item in items
    )
    return ("<table><tr><th>计划</th><th>消耗</th><th>成交</th><th>ROI</th></tr>"
            f"{rows}</table>")


def render_html(review: dict) -> str:
    session = review["session"]
    metrics = review["metrics"]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>直播复盘 · {escape(session['session_id'])}</title><style>{CSS}</style></head>
<body><div class="wrap">
<h1>直播场次复盘 · {escape(session['session_id'])}</h1>
<p class="sub">{escape(str(session['started_at']))} – {escape(str(session['ended_at']))}
（{metrics['minutes']} 分钟，峰值在线 {session['peak_online']:,}）｜生成于 {now}</p>

<h2>核心指标</h2>
<div class="kpis">{_kpis(metrics)}</div>

<h2>归因：钱为什么多/少了</h2>
{_attribution_bars(review['attribution'], review['attribution_summary'])}

<h2>诊断结论</h2>
{_findings(review['findings'])}

<h2>下一场排品建议</h2>
{_assortment_block(review['assortment'])}

<h2>话术审计</h2>
{_script_block(review['script_audit'])}

<h2>投流计划（{escape(str(review['campaigns']['date']))}）</h2>
{_campaigns_block(review['campaigns'])}

<h2>货盘明细（Top 10）</h2>
{_products_table(metrics['products'])}

<footer>live-ops-copilot · 指标口径见 README｜本报告为自动生成，数据来源于客户本地导入</footer>
</div></body></html>
"""


def render_markdown(review: dict) -> str:
    session = review["session"]
    metrics = review["metrics"]
    lines = [
        f"# 直播复盘 · {session['session_id']}",
        "",
        f"- 时间：{session['started_at']} – {session['ended_at']}（{metrics['minutes']} 分钟）",
        f"- 峰值在线：{session['peak_online']:,}　累计观看：{metrics['uv']:,}",
        f"- GMV：{_money(metrics['gmv'])}　净成交：{_money(metrics['net_gmv'])}"
        f"　退款率：{metrics['refund_rate']:.1%}",
        f"- 客单价：{metrics['avg_order_value']:,.0f} 元　UV 价值：{metrics['uv_value']:.2f} 元"
        f"　转化率：{metrics['conversion_rate']:.2%}",
        "",
        "## 归因",
        "",
        f"{review['attribution_summary']}（算法：{review['attribution'].get('method')}）",
        "",
    ]
    for factor in review["attribution"].get("factors", []):
        lines.append(f"- {factor['label']}：{factor['contrib_pt']:+.1f}pt")

    lines += ["", "## 诊断结论", ""]
    for item in review["findings"]:
        lines.append(f"- **[{LEVEL_CN.get(item['level'], item['level'])}] {item['title']}**")
        if item.get("detail"):
            lines.append(f"  - {item['detail']}")
        if item.get("action"):
            lines.append(f"  - 动作：{item['action']}")
    if not review["findings"]:
        lines.append("- 没有触发规则")

    lines += ["", "## 下一场排品建议", ""]
    plan = review["assortment"]
    if plan.get("picks"):
        for pick in plan["picks"]:
            lines.append(f"{pick['order']}. **{pick['name']}**（{pick['band']}价格带，"
                         f"占比 {pick['share']:.0%}）— {pick['reason']}")
    else:
        lines.append(f"- 当前约束下不可行：{'；'.join(plan.get('violations', []))}")

    lines += ["", "## 话术审计", ""]
    audit = review["script_audit"]
    if audit.get("score") is not None:
        lines.append(f"- 评分：{audit['score']} / 100")
        if audit.get("banned"):
            lines.append(f"- ⚠ 绝对化用语：{'、'.join(audit['banned'])}")
        for tip in audit.get("suggestions", []):
            lines.append(f"- {tip}")
    else:
        lines.append(f"- {'；'.join(audit.get('suggestions', []))}")

    lines += ["", "## 投流", ""]
    if review["campaigns"].get("items"):
        lines += ["| 计划 | 消耗 | 成交 | ROI |", "| --- | ---: | ---: | ---: |"]
        for item in review["campaigns"]["items"]:
            lines.append(f"| {item['plan']} | {_money(item['spend'])} | "
                         f"{_money(item['revenue'])} | {item['roi']:.2f} |")
    else:
        lines.append("_这一天没有投流数据_")

    lines += ["", "---", "", "_由 live-ops-copilot 生成_", ""]
    return "\n".join(lines)


CSV_HEADER = ["订单号", "场次", "商品名称", "类目", "支付金额", "退款金额", "下单时间"]


def render_csv(orders: list[dict]) -> str:
    """导出明细 CSV（带 BOM，Excel 直接打开不乱码）。"""
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADER)
    for order in orders:
        writer.writerow([order["order_id"], order.get("session_id", ""), order["product"],
                         order.get("category", ""), f"{float(order['paid']):.2f}",
                         f"{float(order['refund']):.2f}", order["ordered_at"]])
    return "\ufeff" + buffer.getvalue()
