#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成示例数据（全部合成，数字虚构，不含任何真实业务数据）。

    python examples/generate_samples.py

三场直播：
  20261120-晚场  ← 退款率偏高（触发风险规则）
  20261121-晚场  ← 依赖单品（触发集中度规则）
  20261122-晚场  ← 整体偏弱（触发流量归因）
"""
from __future__ import annotations

import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
random.seed(20261127)

PRODUCTS = [
    # 名称, 类目, 售价, 成本, 库存
    ("冰丝防晒衣 男女同款", "服装", 129, 58, 400),
    ("积雪草修护面膜 5 片装", "护肤", 89, 32, 800),
    ("烟酰胺精华液 30ml", "护肤", 199, 70, 260),
    ("氨基酸洗发水 500ml", "个护", 69, 24, 600),
    ("纯棉一次性洗脸巾 3 卷", "个护", 39, 13, 900),
    ("润唇膏 保湿防干裂", "个护", 29, 9, 500),
    ("儿童物理防晒喷雾", "母婴", 159, 62, 300),
    ("轻量防晒帽 可折叠", "服饰配件", 259, 96, 120),
    ("家用美容仪 射频款", "美容仪器", 399, 170, 60),
    ("射频美容仪 Pro 升级款", "美容仪器", 699, 300, 40),
    ("微电流提拉按摩仪", "美容仪器", 499, 210, 55),
    ("导入导出美容仪 入门款", "美容仪器", 359, 150, 90),
]

SESSIONS = [
    # session_id, 开播, 时长(分), 峰值, uv, 涨粉, 订单数, 退款概率, 商品权重
    ("20261120-晚场", datetime(2026, 11, 20, 19, 0), 240, 850, 3200, 210, 58, 0.34,
     [28, 20, 16, 12, 10, 6, 4, 3, 1, 1, 1, 1]),
    ("20261121-晚场", datetime(2026, 11, 21, 19, 30), 240, 920, 2800, 260, 72, 0.08,
     [72, 8, 6, 5, 4, 2, 1, 1, 1, 1, 1, 1]),
    ("20261122-晚场", datetime(2026, 11, 22, 20, 0), 180, 780, 2100, 120, 41, 0.16,
     [24, 18, 14, 14, 12, 8, 5, 3, 2, 1, 1, 1]),
]

SCRIPTS = [
    ("20261120-晚场", "开场",
     "欢迎进来，今天这场我们只讲一个东西，就是夏天最难受的那个问题——出门五分钟就一身汗。"
     "先问一句，有没有姐妹跟我一样，防晒涂了还是晒黑？"),
    ("20261120-晚场", "讲品",
     "这件冰丝防晒衣 UPF50+，实测 35 度下穿 3 小时不闷汗，面料克重 120 克，比普通防晒衣薄 30%。"
     "我们做过检测报告，紫外线阻隔率 98%。"),
    ("20261120-晚场", "促单",
     "这个价格是全网最低，绝对没有更便宜的了，今天限时 129 只要 99，前 50 单再送冰袖，扣 1 上车。"),
]


def price_band(price: float) -> str:
    if price < 100:
        return "低"
    if price < 300:
        return "中"
    return "高"


def main() -> None:
    # ---------- 货盘 ----------
    with (HERE / "products.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["商品名称", "类目", "成本", "库存", "价格带"])
        for name, category, price, cost, stock in PRODUCTS:
            writer.writerow([name, category, cost, stock, price_band(price)])

    # ---------- 场次 ----------
    with (HERE / "sessions.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["场次", "开播时间", "下播时间", "在线峰值", "累计观看人数", "新增粉丝"])
        for sid, start, minutes, peak, uv, fans, _n, _r, _w in SESSIONS:
            end = start + timedelta(minutes=minutes)
            writer.writerow([sid, start.strftime("%Y-%m-%d %H:%M"),
                             end.strftime("%Y-%m-%d %H:%M"), peak, uv, fans])

    # ---------- 订单 ----------
    rows, order_no = [], 880001
    for sid, start, minutes, _peak, _uv, _fans, count, refund_prob, weights in SESSIONS:
        for _ in range(count):
            name, category, price, _cost, _stock = random.choices(PRODUCTS, weights=weights)[0]
            offset = max(2, min(minutes - 2, random.gauss(minutes * 0.55, minutes * 0.26)))
            when = start + timedelta(minutes=offset)
            qty = random.choices([1, 2], weights=[86, 14])[0]
            paid = round(price * qty, 2)
            refund = paid if random.random() < refund_prob else 0
            # 商品名保持干净（不拼数量），数量体现在金额上——否则同一 SKU 会被拆成多个
            rows.append([f"SO{order_no}", sid, name, category, paid, refund,
                         when.strftime("%Y-%m-%d %H:%M:%S")])
            order_no += 1
    rows.sort(key=lambda r: r[6])
    with (HERE / "orders.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["订单号", "场次", "商品名称", "类目", "支付金额", "退款金额", "下单时间"])
        writer.writerows(rows)

    # ---------- 投流 ----------
    campaigns = [
        ["2026-11-20", "防晒衣-爆款素材A", 1200, 3600, 30, 120000, 1800],
        ["2026-11-20", "防晒衣-素材B", 700, 1750, 14, 80000, 900],
        ["2026-11-20", "面膜-福利款", 600, 2400, 40, 70000, 1600],
        ["2026-11-21", "防晒衣-爆款素材A", 1800, 3600, 28, 150000, 2100],
        ["2026-11-21", "面膜-新素材", 260, 1040, 14, 30000, 420],
        ["2026-11-21", "精华-新定向", 350, 0, 0, 22000, 260],
    ]
    with (HERE / "campaigns.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["日期", "计划名称", "消耗", "成交金额", "成交订单数", "展示数", "点击数"])
        writer.writerows(campaigns)

    # ---------- 话术 ----------
    with (HERE / "scripts.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["场次", "段落", "话术"])
        writer.writerows(SCRIPTS)

    print("已生成示例数据：")
    for name in ("products.csv", "sessions.csv", "orders.csv", "campaigns.csv", "scripts.csv"):
        path = HERE / name
        print(f"  {name:<16} {path.stat().st_size:>7} 字节")


if __name__ == "__main__":
    main()
