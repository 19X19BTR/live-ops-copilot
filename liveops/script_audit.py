"""话术审计：结构评分 + 绝对化用语检测。

为什么把「绝对化用语」单列成合规项：直播话术里「全网最低」「第一」这类词是广告法明确
禁止的，被举报就是罚款，不是"建议改进"级别的问题。
"""
from __future__ import annotations

import re

# 四类结构，各 25 分
STRUCTURES = {
    "钩子": {
        "weight": 25,
        "desc": "开场前 30 字要有提问/痛点/数字，把人留住",
        "patterns": [r"有没有", r"是不是", r"吗[？?]", r"姐妹", r"兄弟", r"问题", r"难受",
                     r"尴尬", r"烦", r"愁", r"痛点", r"\d"],
        "window": 30,
        "suggestion": "开场加一句提问，例如「有没有人跟我一样夏天一出门就闷汗？」",
    },
    "卖点": {
        "weight": 25,
        "desc": "要有参数/数字/对比，不要只说「很好用」",
        "patterns": [r"\d+\s*(?:%|倍|小时|分钟|天|克|ml|件|层|度)", r"UPF\d*", r"SPF\d*",
                     r"对比", r"相比", r"比.{0,6}(?:薄|厚|快|省|轻)", r"成分", r"含量"],
        "suggestion": "补一个可验证的数字：克重、时长、阻隔率、对比数据",
    },
    "信任": {
        "weight": 25,
        "desc": "检测报告/实测/复购/售后，解决「凭什么信你」",
        "patterns": [r"检测", r"报告", r"实测", r"复购", r"回购", r"售后", r"质保",
                     r"退换", r"七天", r"资质", r"认证", r"专利"],
        "suggestion": "补一条信任证据：检测报告编号、实测数据、售后承诺",
    },
    "促单": {
        "weight": 25,
        "desc": "限时/限量/赠品/价格锚点，给一个立刻下单的理由",
        "patterns": [r"限时", r"限量", r"仅限", r"前\d+", r"送", r"赠", r"只要", r"到手",
                     r"原价", r"\d+\s*元", r"扣\s*1", r"小黄车", r"下单", r"库存"],
        "suggestion": "加一个明确的行动指令：限时几分钟、前多少单、扣 1 上车",
    },
}

# 绝对化用语（广告法高风险）
BANNED_WORDS = [
    "全网最低", "最低价", "最便宜", "最好", "最强", "第一名", "销量第一", "顶级", "国家级",
    "世界级", "100%", "百分百", "绝对", "唯一", "永久", "根治", "无副作用", "零风险",
    "史上最", "史上最低",
]


class AuditError(ValueError):
    """话术内容不合法（比如空文本）。"""


def _hits(patterns: list[str], text: str) -> list[str]:
    found = []
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            snippet = match.group(0)
            if snippet and snippet not in found:
                found.append(snippet)
    return found


def audit(text: str) -> dict:
    """返回 {score, items, banned, suggestions}。"""
    if not (text or "").strip():
        raise AuditError("话术内容不能为空")

    text = text.strip()
    items: list[dict] = []
    suggestions: list[str] = []

    for name, config in STRUCTURES.items():
        window = text[:config["window"]] if config.get("window") else text
        hits = _hits(config["patterns"], window)
        hit = bool(hits)
        items.append({
            "name": name,
            "hit": hit,
            "weight": config["weight"],
            "detail": (f"命中：{'、'.join(hits[:5])}" if hit
                       else f"未命中（{config['desc']}）"),
        })
        if not hit:
            suggestions.append(config["suggestion"])

    banned = [word for word in BANNED_WORDS if word in text]

    score = sum(item["weight"] for item in items if item["hit"])
    score -= min(score, 20 * len(banned))     # 每个违规词扣 20，最低扣到 0
    score = max(0, min(100, score))

    if banned:
        suggestions.insert(0, f"⚠ 合规风险：出现绝对化用语「{'、'.join(banned)}」，"
                              f"直播里说这类词属于广告法违规，会被举报罚款，建议改成可验证的表述")
    elif score >= 75:
        suggestions.append("结构完整，可以把这段固化成话术模板，下次直接复用")

    return {
        "score": score,
        "items": items,
        "banned": banned,
        "suggestions": suggestions,
        "length": len(text),
    }


def audit_scripts(rows: list[dict]) -> dict:
    """对一场直播的多段话术做汇总（取加权平均分 + 合并建议）。"""
    if not rows:
        return {"score": None, "items": [], "banned": [], "suggestions": ["本场没有录入话术"]}
    results = []
    for row in rows:
        try:
            result = audit(row.get("text", ""))
        except AuditError:
            continue
        result["segment"] = row.get("segment", "")
        results.append(result)

    if not results:
        return {"score": None, "items": [], "banned": [], "suggestions": ["本场话术都是空的"]}

    total_chars = sum(r["length"] for r in results) or 1
    weighted = sum(r["score"] * r["length"] for r in results) / total_chars
    banned: list[str] = []
    for result in results:
        for word in result["banned"]:
            if word not in banned:
                banned.append(word)
    suggestions: list[str] = []
    for result in results:
        for tip in result["suggestions"]:
            if tip not in suggestions:
                suggestions.append(tip)

    return {
        "score": round(weighted, 1),
        "segments": [{"segment": r["segment"], "score": r["score"],
                      "banned": r["banned"]} for r in results],
        "items": results[0]["items"] if len(results) == 1 else [],
        "banned": banned,
        "suggestions": suggestions[:5],
    }
