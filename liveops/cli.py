"""命令行入口：

    python -m liveops init --db data.db
    python -m liveops import --db data.db --samples
    python -m liveops review --db data.db --session 20261120-晚场 --html out/report.html
    python -m liveops serve --db data.db --port 8000
    python -m liveops audit --text "话术内容"
    python -m liveops doctor
"""
from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

from . import __version__, api, db, importers, report, review, rules, script_audit

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SAMPLE_FILES = {"sessions": "sessions.csv", "products": "products.csv", "orders": "orders.csv",
                "campaigns": "campaigns.csv", "scripts": "scripts.csv"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="liveops",
        description="直播运营智能分析：导入 CSV → 归因诊断 → 排品建议 → 话术审计 → 出报告",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例：
  python -m liveops import --db data.db --samples
  python -m liveops review --db data.db --session 20261120-晚场 --html out/report.html
  python -m liveops serve --db data.db --port 8000
""",
    )
    parser.add_argument("--version", action="version", version=f"live-ops-copilot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="初始化数据库")
    p_init.add_argument("--db", default="data.db")

    p_import = sub.add_parser("import", help="导入 CSV")
    p_import.add_argument("--db", default="data.db")
    p_import.add_argument("--samples", action="store_true", help="导入 examples/ 下的示例数据")
    for kind in ("sessions", "products", "orders", "campaigns", "scripts"):
        p_import.add_argument(f"--{kind}", help=f"{kind} CSV 路径")

    p_review = sub.add_parser("review", help="输出某场复盘")
    p_review.add_argument("--db", default="data.db")
    p_review.add_argument("--session", required=True)
    p_review.add_argument("--base", help="对比基准场次（默认上一场）")
    p_review.add_argument("--rules", help="规则文件路径，默认 examples/rules.json")
    p_review.add_argument("--html", help="HTML 报告输出路径")
    p_review.add_argument("--md", help="Markdown 报告输出路径")
    p_review.add_argument("--pick", type=int, default=5, help="排品建议选几个，默认 5")

    p_serve = sub.add_parser("serve", help="启动 Web 服务")
    p_serve.add_argument("--db", default="data.db")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--token", default="", help="对外监听时必须提供")
    p_serve.add_argument("--verbose", action="store_true", help="打印每条访问日志")

    p_export = sub.add_parser("export", help="导出场次明细 CSV")
    p_export.add_argument("--db", default="data.db")
    p_export.add_argument("--session", required=True)
    p_export.add_argument("--csv", help="输出路径，默认 <session>.csv")

    p_audit = sub.add_parser("audit", help="话术体检")
    p_audit.add_argument("--text", help="直接给一段话术")
    p_audit.add_argument("--file", help="从文本文件读取话术")

    sub.add_parser("doctor", help="环境自检（部署前先跑这个）")
    return parser


def cmd_init(args) -> int:
    conn = db.connect(args.db)
    counts = db.counts(conn)
    print(f"✓ 数据库已初始化：{args.db}")
    print(f"  当前数据：{counts}")
    return 0


def cmd_import(args) -> int:
    conn = db.connect(args.db)
    total = 0
    pairs: list[tuple[str, Path]] = []

    if args.samples:
        for kind, filename in SAMPLE_FILES.items():
            path = EXAMPLES / filename
            if path.exists():
                pairs.append((kind, path))
    for kind in SAMPLE_FILES:
        explicit = getattr(args, kind, None)
        if explicit:
            pairs.append((kind, Path(explicit)))

    if not pairs:
        print("✗ 没有指定要导入的文件（用 --samples 或 --orders 等）", file=sys.stderr)
        return 1

    for kind, path in pairs:
        if not path.exists():
            print(f"✗ 文件不存在：{path}", file=sys.stderr)
            return 1
        try:
            stats = importers.import_text(conn, kind, path.read_text(encoding="utf-8-sig"),
                                          filename=path.name)
        except importers.CsvSchemaError as exc:
            print(f"✗ {path.name}：{exc}", file=sys.stderr)
            return 1
        total += stats["rows"]
        print(f"✓ {kind:<10} {path.name:<16} 行 {stats['rows']:>4} 新增 {stats['inserted']:>4} "
              f"更新 {stats['updated']:>3}")

    print(f"\n✓ 共处理 {total} 行；当前库内：{db.counts(conn)}")
    return 0


def cmd_review(args) -> int:
    conn = db.connect(args.db)
    try:
        data = review.build_review(conn, args.session, base_session_id=args.base,
                                   rules_path=args.rules, pick=args.pick)
    except LookupError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    except rules.RulesError as exc:
        print(f"✗ 规则文件有问题：{exc}", file=sys.stderr)
        return 2

    m = data["metrics"]
    print(f"=== {data['session']['session_id']}　{m['minutes']} 分钟")
    print(f"GMV {m['gmv']:,.0f}｜净 {m['net_gmv']:,.0f}｜退款率 {m['refund_rate']:.1%}｜"
          f"客单价 {m['avg_order_value']:,.0f}｜UV 价值 {m['uv_value']:.2f}｜"
          f"转化 {m['conversion_rate']:.2%}")
    print(f"归因：{data['attribution_summary']}")
    print("\n诊断：")
    for item in data["findings"]:
        mark = {"risk": "✗", "warn": "!", "good": "✓"}.get(item["level"], "·")
        print(f"  {mark} {item['title']}")
        if item["action"]:
            print(f"    → {item['action']}")

    plan = data["assortment"]
    print(f"\n排品建议（feasible={plan['feasible']}）：")
    for pick in plan["picks"]:
        print(f"  {pick['order']}. {pick['name']}（{pick['band']}｜占比 {pick['share']:.0%}）")
    for violation in plan.get("violations", []):
        print(f"  ! {violation}")

    audit = data["script_audit"]
    if audit.get("score") is not None:
        print(f"\n话术评分：{audit['score']} / 100"
              + (f"（违规词：{'、'.join(audit['banned'])}）" if audit.get("banned") else ""))

    if args.html:
        Path(args.html).parent.mkdir(parents=True, exist_ok=True)
        Path(args.html).write_text(report.render_html(data), encoding="utf-8")
        print(f"\n✓ HTML 报告：{args.html}")
    if args.md:
        Path(args.md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.md).write_text(report.render_markdown(data), encoding="utf-8")
        print(f"✓ Markdown 报告：{args.md}")
    return 0


def cmd_serve(args) -> int:
    try:
        api.serve(args.db, host=args.host, port=args.port, token=args.token,
                  quiet=not args.verbose)
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"✗ 端口被占用或无法绑定：{exc}", file=sys.stderr)
        return 1
    return 0


def cmd_export(args) -> int:
    conn = db.connect(args.db)
    orders = [dict(row) for row in db.session_orders(conn, args.session)]
    if not orders:
        print(f"✗ 场次不存在或没有订单：{args.session}", file=sys.stderr)
        return 1
    out = Path(args.csv or f"{args.session}.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report.render_csv(orders), encoding="utf-8")
    print(f"✓ 已导出 {len(orders)} 条订单 → {out}")
    return 0


def cmd_audit(args) -> int:
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    elif args.text:
        text = args.text
    else:
        print("✗ 需要 --text 或 --file", file=sys.stderr)
        return 1
    try:
        result = script_audit.audit(text)
    except script_audit.AuditError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    print(f"评分：{result['score']} / 100（{result['length']} 字）")
    for item in result["items"]:
        mark = "✓" if item["hit"] else "✗"
        print(f"  {mark} {item['name']}：{item['detail']}")
    if result["banned"]:
        print(f"  ⚠ 绝对化用语：{'、'.join(result['banned'])}")
    for tip in result["suggestions"]:
        print(f"  → {tip}")
    return 0


def cmd_doctor(_args) -> int:
    """部署前环境自检：把「能不能跑」变成一张表。"""
    checks: list[tuple[str, bool, str, str]] = []

    version = sys.version_info
    ok = version >= (3, 9)
    checks.append(("Python 版本", ok, f"{version.major}.{version.minor}.{version.micro}",
                   "需要 3.9+" if not ok else ""))

    try:
        import sqlite3
        checks.append(("SQLite", True, sqlite3.sqlite_version, ""))
    except ImportError:
        checks.append(("SQLite", False, "缺失", "标准库异常，重装 Python"))

    data_dir = Path("data")
    try:
        data_dir.mkdir(exist_ok=True)
        probe = data_dir / ".write_probe"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        checks.append(("数据目录可写", True, str(data_dir.resolve()), ""))
    except OSError as exc:
        checks.append(("数据目录可写", False, str(exc), "换一个有写权限的目录"))

    checks.append(("Web 资源", (Path(__file__).parent / "web" / "index.html").exists(),
                   "web/index.html", "安装包不完整，重新解压/克隆"))

    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 8000))
        checks.append(("端口 8000", True, "可用", ""))
    except OSError:
        checks.append(("端口 8000", False, "已被占用", "换端口：--port 8001，或先停掉占用的进程"))

    print("环境自检")
    print("=" * 46)
    failures = 0
    for name, ok, detail, fix in checks:
        print(f"  {'✓' if ok else '✗'} {name:<12} {detail}")
        if not ok:
            failures += 1
            if fix:
                print(f"      → {fix}")
    print("=" * 46)
    print("结论：" + ("可以启动" if failures == 0 else f"有 {failures} 项需要处理"))
    return 0 if failures == 0 else 1


COMMANDS = {
    "init": cmd_init,
    "import": cmd_import,
    "review": cmd_review,
    "serve": cmd_serve,
    "export": cmd_export,
    "audit": cmd_audit,
    "doctor": cmd_doctor,
}


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return COMMANDS[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
