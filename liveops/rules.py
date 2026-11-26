"""规则引擎：JSON 规则 + 指标评估 + 占位符渲染。

为什么不是硬编码 if：客户现场要能自己调阈值（退款率 20% 还是 30% 算高，因类目而异），
所以规则进 JSON 文件，改配置不改代码。

关键约束（FR-4.3）：规则里写错指标名必须报错。静默忽略规则 = 客户以为在监控，其实没生效。
"""
from __future__ import annotations

import json
from pathlib import Path

OPERATORS = {
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    "<": lambda a, b: a < b,
    "==": lambda a, b: a == b,
}

# 可以放进规则的指标（白名单，拼错会立刻报错）
KNOWN_METRICS = {
    "gmv", "net_gmv", "refund", "refund_rate", "orders", "avg_order_value",
    "uv", "uv_value", "conversion_rate", "minutes", "gmv_per_hour",
    "top_product_share", "sku_80", "peak_online", "new_followers",
}

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[1] / "examples" / "rules.json"

# 输出格式：金额、百分比、整数
PERCENT_KEYS = {"refund_rate", "conversion_rate", "top_product_share"}
MONEY_KEYS = {"gmv", "net_gmv", "refund"}
REAL_KEYS = {"avg_order_value", "uv_value", "gmv_per_hour"}


class RulesError(ValueError):
    """规则文件不合法。"""


def format_metric(key: str, value) -> str:
    """把指标格式化成报告里可读的形式。"""
    if isinstance(value, str):
        return value
    if key in PERCENT_KEYS:
        return f"{float(value) * 100:.1f}%"
    if key in MONEY_KEYS:
        return f"{float(value):,.0f} 元"
    if key in REAL_KEYS:
        return f"{float(value):,.2f}"
    if isinstance(value, float) and value.is_integer():
        return f"{int(value)}"
    return f"{value}"


def load_rules(path: str | Path | None = None) -> list[dict]:
    path = Path(path) if path else DEFAULT_RULES_PATH
    if not path.exists():
        raise RulesError(f"规则文件不存在：{path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RulesError(f"规则文件不是合法 JSON：{exc}") from exc

    rules = raw.get("rules") if isinstance(raw, dict) else raw
    if not isinstance(rules, list) or not rules:
        raise RulesError("规则文件里没有 rules 列表")

    for index, rule in enumerate(rules, 1):
        _validate_rule(rule, index)
    return rules


def _validate_rule(rule: dict, index: int) -> None:
    if not isinstance(rule, dict):
        raise RulesError(f"第 {index} 条规则不是对象")
    for field in ("code", "level", "when"):
        if field not in rule:
            raise RulesError(f"第 {index} 条规则缺少 {field}")
    if rule["level"] not in {"risk", "warn", "good"}:
        raise RulesError(f"规则 {rule['code']} 的 level 必须是 risk/warn/good")
    when = rule["when"]
    conditions = when.get("all") if isinstance(when, dict) and "all" in when else [when]
    if not isinstance(conditions, list) or not conditions:
        raise RulesError(f"规则 {rule['code']} 的 when.all 必须是非空数组")
    for condition in conditions:
        if not isinstance(condition, dict) or not {"metric", "op", "value"} <= set(condition):
            raise RulesError(f"规则 {rule['code']} 的条件需要 metric/op/value")
        if condition["metric"] not in KNOWN_METRICS:
            raise RulesError(
                f"规则 {rule['code']} 用了未知指标 {condition['metric']!r}；"
                f"可用指标：{'、'.join(sorted(KNOWN_METRICS))}"
            )
        if condition["op"] not in OPERATORS:
            raise RulesError(f"规则 {rule['code']} 的 op 不支持：{condition['op']!r}"
                             f"（可选：{'、'.join(OPERATORS)}）")


def _match(metrics: dict, code: str, when: dict) -> bool:
    conditions = when.get("all") if isinstance(when, dict) and "all" in when else [when]
    for condition in conditions:
        actual = metrics.get(condition["metric"])
        if actual is None:
            raise RulesError(f"规则 {code} 引用的指标在本次数据里没有：{condition['metric']}")
        if not OPERATORS[condition["op"]](float(actual), float(condition["value"])):
            return False
    return True


def evaluate(metrics: dict, rules: list[dict]) -> list[dict]:
    """跑规则，返回命中的结论（按 risk → warn → good 排序）。

    同族规则（同 family）只保留最严重的一条：退款率 47% 时不该同时报「偏高」和「略高」。
    """
    severity = {"risk": 0, "warn": 1, "good": 2}
    by_family: dict[str, dict] = {}
    plain_hits: list[dict] = []

    for rule in rules:
        if not _match(metrics, rule["code"], rule["when"]):
            continue
        hit = {
            "code": rule["code"],
            "level": rule["level"],
            "title": _render(rule.get("title", rule["code"]), metrics),
            "detail": _render(rule.get("detail", ""), metrics),
            "action": _render(rule.get("action", ""), metrics),
        }
        family = rule.get("family")
        if not family:
            plain_hits.append(hit)
            continue
        current = by_family.get(family)
        if current is None or severity[hit["level"]] < severity[current["level"]]:
            by_family[family] = hit

    hits = plain_hits + list(by_family.values())
    hits.sort(key=lambda item: severity.get(item["level"], 3))
    return hits


def _render(template: str, metrics: dict) -> str:
    """把 {metric} 占位符换成实际值（带格式化）。"""
    if not template:
        return ""
    out = template
    for key in KNOWN_METRICS:
        token = "{" + key + "}"
        if token in out and key in metrics:
            out = out.replace(token, format_metric(key, metrics[key]))
    return out
