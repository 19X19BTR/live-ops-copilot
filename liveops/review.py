"""复盘编排：把数据层与分析层拼成一份完整结论。

CLI 与 HTTP API 都调它，保证「命令行跑得通 = 接口跑得通」。
"""
from __future__ import annotations

import sqlite3

from . import attribution, assortment, db, metrics, rules, script_audit


def _previous_session(conn: sqlite3.Connection, session_id: str) -> str | None:
    """取上一场（按开播时间）作为默认对比基准。"""
    rows = db.list_sessions(conn)
    previous = None
    for row in rows:
        if row["session_id"] == session_id:
            return previous
        previous = row["session_id"]
    return None


def metrics_for(conn: sqlite3.Connection, session_id: str) -> dict:
    session = db.get_session(conn, session_id)
    if session is None:
        raise LookupError(f"场次不存在：{session_id}")
    orders = [dict(row) for row in db.session_orders(conn, session_id)]
    return metrics.compute(dict(session), orders)


def build_review(conn: sqlite3.Connection, session_id: str, *,
                 base_session_id: str | None = None,
                 rules_path: str | None = None,
                 pick: int = 5,
                 save_findings: bool = True) -> dict:
    """完整复盘：指标 + 归因 + 规则诊断 + 排品建议 + 话术审计 + 投流。"""
    session = db.get_session(conn, session_id)
    if session is None:
        raise LookupError(f"场次不存在：{session_id}")

    current = metrics_for(conn, session_id)

    base_id = base_session_id or _previous_session(conn, session_id)
    base_metrics = metrics_for(conn, base_id) if base_id else None
    attribution_result = (
        attribution.decompose(current, base_metrics)
        if base_metrics else
        {"method": "none", "base": "", "delta_pct": 0.0, "factors": [],
         "note": "没有可对比的历史场次，只输出本场指标"}
    )

    rule_list = rules.load_rules(rules_path)
    findings = rules.evaluate(current, rule_list)
    if save_findings:
        db.save_findings(conn, session_id, findings)

    history = db.product_history(conn)
    products = [dict(row) for row in db.all_products(conn)]
    plan = assortment.build_plan(products, history, pick=pick)

    scripts = [dict(row) for row in db.scripts_for(conn, session_id)]
    audit = script_audit.audit_scripts(scripts) if scripts else {
        "score": None, "items": [], "banned": [], "suggestions": ["本场没有录入话术"]
    }

    day = str(session["started_at"])[:10]
    campaigns = [dict(row) for row in db.campaigns_on(conn, day)]
    campaign_summary = {
        "date": day,
        "plans": len(campaigns),
        "spend": round(sum(float(c["spend"] or 0) for c in campaigns), 2),
        "revenue": round(sum(float(c["revenue"] or 0) for c in campaigns), 2),
        "items": [
            {"plan": c["plan"], "spend": float(c["spend"] or 0),
             "revenue": float(c["revenue"] or 0),
             "roi": round(float(c["revenue"] or 0) / float(c["spend"]), 2) if c["spend"] else 0.0}
            for c in campaigns
        ],
    }

    return {
        "session": {
            "session_id": session["session_id"],
            "started_at": session["started_at"],
            "ended_at": session["ended_at"],
            "peak_online": session["peak_online"],
            "total_viewers": session["total_viewers"],
            "new_followers": session["new_followers"],
        },
        "metrics": current,
        "base": ({"session_id": base_id, "gmv": base_metrics["gmv"],
                  "uv_value": base_metrics["uv_value"]} if base_metrics else None),
        "attribution": attribution_result,
        "attribution_summary": attribution.summarize(attribution_result),
        "findings": findings,
        "assortment": plan,
        "script_audit": audit,
        "campaigns": campaign_summary,
    }


def compare(conn: sqlite3.Connection, a: str, b: str) -> dict:
    """两场对比：b 相对 a 的归因。"""
    metrics_a = metrics_for(conn, a)
    metrics_b = metrics_for(conn, b)
    result = attribution.decompose(metrics_b, metrics_a)
    return {
        "a": {"session_id": a, "gmv": metrics_a["gmv"], "uv_value": metrics_a["uv_value"],
              "conversion_rate": metrics_a["conversion_rate"],
              "avg_order_value": metrics_a["avg_order_value"]},
        "b": {"session_id": b, "gmv": metrics_b["gmv"], "uv_value": metrics_b["uv_value"],
              "conversion_rate": metrics_b["conversion_rate"],
              "avg_order_value": metrics_b["avg_order_value"]},
        "attribution": result,
        "summary": attribution.summarize(result),
    }


def session_list(conn: sqlite3.Connection) -> list[dict]:
    """场次列表（带精简指标，用于首页表格）。"""
    result = []
    for row in db.list_sessions(conn):
        metrics_row = metrics_for(conn, row["session_id"])
        result.append({
            "session_id": row["session_id"],
            "started_at": row["started_at"],
            "minutes": metrics_row["minutes"],
            "gmv": metrics_row["gmv"],
            "net_gmv": metrics_row["net_gmv"],
            "refund_rate": round(metrics_row["refund_rate"], 4),
            "uv_value": round(metrics_row["uv_value"], 2),
            "orders": metrics_row["orders"],
        })
    return result


def health(conn: sqlite3.Connection, version: str, db_path: str) -> dict:
    counts = db.counts(conn)
    return {"status": "ok", "version": version, "db": db_path,
            "sessions": counts["sessions"], "orders": counts["orders"]}
