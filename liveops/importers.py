"""CSV 导入：列名兼容、格式校验、幂等落库。

对外只有两个入口：
    parse_csv(kind, text)            → 记录列表（纯函数，好测）
    import_text(conn, kind, text)    → 解析 + 写库 + 记审计，返回统计
"""
from __future__ import annotations

import csv
import hashlib
import io
from datetime import datetime

from . import db

TIME_FORMATS = [
    "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M",
    "%Y-%m-%dT%H:%M:%S", "%Y年%m月%d日 %H:%M", "%Y-%m-%d", "%Y/%m/%d",
]

# 每类数据：字段 → 可接受的列名（按顺序取第一个命中）
ALIASES: dict[str, dict[str, list[str]]] = {
    "sessions": {
        "session_id": ["场次", "场次号", "session_id", "直播场次"],
        "started_at": ["开播时间", "开始时间", "started_at", "start_time"],
        "ended_at": ["下播时间", "结束时间", "ended_at", "end_time"],
        "peak_online": ["在线峰值", "峰值在线", "peak_online"],
        "total_viewers": ["累计观看", "累计观看人数", "观看人数", "total_viewers", "uv"],
        "new_followers": ["新增粉丝", "涨粉", "new_followers"],
    },
    "orders": {
        "order_id": ["订单号", "订单编号", "order_id", "sub_order_no"],
        "session_id": ["场次", "场次号", "session_id"],
        "product": ["商品名称", "商品", "product_name", "sku_name"],
        "category": ["类目", "商品类目", "category", "品类"],
        "paid": ["支付金额", "实付金额", "成交金额", "paid_amount", "pay_amount", "paid"],
        "refund": ["退款金额", "售后金额", "refund_amount", "refund"],
        "ordered_at": ["下单时间", "支付时间", "创建时间", "ordered_at", "created_at"],
    },
    "products": {
        "name": ["商品名称", "商品", "name", "sku_name"],
        "category": ["类目", "商品类目", "category", "品类"],
        "cost": ["成本", "成本价", "cost"],
        "stock": ["库存", "可售库存", "stock"],
        "price_band": ["价格带", "价格区间", "price_band"],
    },
    "campaigns": {
        "date": ["日期", "统计日期", "date"],
        "plan": ["计划名称", "计划名", "计划", "plan_name", "plan"],
        "spend": ["消耗", "总消耗", "花费", "spend", "cost"],
        "revenue": ["成交金额", "直接成交金额", "整体成交金额", "revenue", "gmv"],
        "orders": ["成交订单数", "订单数", "成交单量", "orders"],
        "impressions": ["展示数", "曝光数", "展示次数", "impressions"],
        "clicks": ["点击数", "点击次数", "clicks"],
    },
    "scripts": {
        "session_id": ["场次", "场次号", "session_id"],
        "segment": ["段落", "环节", "segment"],
        "text": ["话术", "内容", "text", "script"],
    },
}

# 每类数据的必需列（其余可选，缺失给默认值）
REQUIRED: dict[str, list[str]] = {
    # session_id 不给也行（用开播日期兜底）；scripts 的 segment 同理
    "sessions": ["started_at", "ended_at"],
    "orders": ["order_id", "product", "paid", "ordered_at"],
    "products": ["name"],
    "campaigns": ["date", "plan", "spend", "revenue"],
    "scripts": ["session_id", "text"],
}


class CsvSchemaError(ValueError):
    """CSV 结构性问题。message 要能直接给客户看（带行号/实际列名）。"""


def parse_time(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        raise CsvSchemaError("时间列为空")
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    raise CsvSchemaError(f"时间格式不支持：{text!r}")


def parse_number(raw: str, default: float = 0.0) -> float:
    text = (raw or "").strip().replace("¥", "").replace("￥", "").replace(",", "").replace("元", "")
    if not text or text in {"-", "--"}:
        return default
    try:
        return float(text)
    except ValueError as exc:
        raise CsvSchemaError(f"数值格式不对：{raw!r}") from exc


def parse_int(raw: str, default: int = 0) -> int:
    return int(parse_number(raw, float(default)))


def _pick(header: list[str], aliases: list[str], required: bool) -> str | None:
    for alias in aliases:
        if alias in header:
            return alias
    if required:
        raise CsvSchemaError(
            f"缺少必需的列：{aliases[0]}（也接受：{'、'.join(aliases[1:])}）\n"
            f"实际读到的列：{'、'.join(header)}"
        )
    return None


def _rows(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    header = list(reader.fieldnames or [])
    if not header:
        raise CsvSchemaError("CSV 里没有表头行")
    return header, list(reader)


def parse_csv(kind: str, text: str) -> list[dict]:
    """把 CSV 文本解析成可直接入库的记录。"""
    if kind not in ALIASES:
        raise CsvSchemaError(f"不支持的数据类型：{kind}（可选：{'、'.join(ALIASES)}）")

    header, raw_rows = _rows(text)
    mapping = {field: _pick(header, aliases, required=(field in REQUIRED[kind]))
               for field, aliases in ALIASES[kind].items()}

    def cell(row: dict[str, str], field: str) -> str:
        column = mapping.get(field)
        return (row.get(column) or "").strip() if column else ""

    records: list[dict] = []
    for line_no, row in enumerate(raw_rows, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue   # 跳过空行
        try:
            records.append(_build_record(kind, row, cell))
        except CsvSchemaError as exc:
            raise CsvSchemaError(f"第 {line_no} 行：{exc}") from exc
    return records


def _build_record(kind: str, row: dict, cell) -> dict:
    if kind == "sessions":
        started = parse_time(cell(row, "started_at"))
        ended = parse_time(cell(row, "ended_at"))
        if ended < started:
            raise CsvSchemaError("下播时间早于开播时间，检查这两列是否写反")
        return {
            "session_id": cell(row, "session_id") or started[:10],
            "started_at": started,
            "ended_at": ended,
            "peak_online": parse_int(cell(row, "peak_online")),
            "total_viewers": parse_int(cell(row, "total_viewers")),
            "new_followers": parse_int(cell(row, "new_followers")),
        }

    if kind == "orders":
        return {
            "order_id": cell(row, "order_id"),
            "session_id": cell(row, "session_id") or None,
            "product": cell(row, "product") or "未命名商品",
            "category": cell(row, "category") or "未分类",
            "paid": round(parse_number(cell(row, "paid")), 2),
            "refund": round(parse_number(cell(row, "refund")), 2),
            "ordered_at": parse_time(cell(row, "ordered_at")),
        }

    if kind == "products":
        return {
            "name": cell(row, "name") or "未命名商品",
            "category": cell(row, "category") or "未分类",
            "cost": round(parse_number(cell(row, "cost")), 2),
            "stock": parse_int(cell(row, "stock")),
            "price_band": cell(row, "price_band"),
        }

    if kind == "campaigns":
        return {
            "date": parse_time(cell(row, "date"))[:10],
            "plan": cell(row, "plan") or "未命名计划",
            "spend": round(parse_number(cell(row, "spend")), 2),
            "revenue": round(parse_number(cell(row, "revenue")), 2),
            "orders": parse_int(cell(row, "orders")),
            "impressions": parse_int(cell(row, "impressions")),
            "clicks": parse_int(cell(row, "clicks")),
        }

    # scripts
    return {
        "session_id": cell(row, "session_id"),
        "segment": cell(row, "segment") or "未标注",
        "text": cell(row, "text"),
    }


def assign_sessions(conn, records: list[dict]) -> int:
    """订单没写场次时，按「下单时间落在开播~下播区间」自动归场。返回补上的条数。"""
    sessions = db.list_sessions(conn)
    if not sessions:
        return 0
    filled = 0
    for record in records:
        if record.get("session_id"):
            continue
        for session in sessions:
            if session["started_at"] <= record["ordered_at"] <= session["ended_at"]:
                record["session_id"] = session["session_id"]
                filled += 1
                break
    return filled


def import_text(conn, kind: str, text: str, filename: str = "") -> dict:
    """解析 + 写库 + 记审计。解析异常时抛出，库里不会留下半份数据。"""
    records = parse_csv(kind, text)
    if kind == "orders":
        assign_sessions(conn, records)
    stats = db.bulk_upsert(conn, kind, records)
    sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    db.record_import(conn, kind=kind, filename=filename, stats=stats, sha256=sha256)
    return {**stats, "kind": kind, "duplicates": stats["updated"], "sha256": sha256}
