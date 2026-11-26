#!/usr/bin/env bash
# live-ops-copilot 安装脚本（目标：客户服务器上一条命令跑起来）
#
#   ./install.sh                     # 装到当前目录，数据在 ./data
#   ./install.sh --prefix /opt/liveops --samples
#   ./install.sh --systemd           # 额外安装 systemd 服务（需要 root）
#
# 只做四件事：检查环境 → 建目录 → 初始化数据库 → 告诉客户下一步。不改系统配置。
set -euo pipefail

PREFIX="$(pwd)"
SERVICE_PORT=8000
WITH_SAMPLES=0
WITH_SYSTEMD=0
PYTHON_BIN="${PYTHON_BIN:-python3}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2 ;;
    --port) SERVICE_PORT="$2"; shift 2 ;;
    --samples) WITH_SAMPLES=1; shift ;;
    --systemd) WITH_SYSTEMD=1; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "未知参数：$1"; exit 2 ;;
  esac
done

log()  { printf '\033[32m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*"; }
die()  { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

# ---------- 1. 环境检查 ----------
log "[1/4] 检查环境"
command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "没找到 $PYTHON_BIN，请先安装 Python 3.9+"

"$PYTHON_BIN" - <<'PY' || die "Python 版本不够，需要 3.9+"
import sys
if sys.version_info < (3, 9):
    print(f"  当前 {sys.version.split()[0]}，需要 >= 3.9")
    raise SystemExit(1)
print(f"  Python {sys.version.split()[0]} ✓")
PY

"$PYTHON_BIN" -c "import sqlite3; print('  SQLite', sqlite3.sqlite_version, '✓')"

DATA_DIR="$PREFIX/data"
mkdir -p "$DATA_DIR" || die "无法创建数据目录：$DATA_DIR"
[[ -w "$DATA_DIR" ]] || die "数据目录不可写：$DATA_DIR"
log "  数据目录：$DATA_DIR ✓"

# ---------- 2. 初始化数据库 ----------
log "[2/4] 初始化数据库"
DB_PATH="$DATA_DIR/liveops.db"
cd "$(dirname "$0")/.."
"$PYTHON_BIN" -m liveops init --db "$DB_PATH"

# ---------- 3. 示例数据（可选）----------
if [[ "$WITH_SAMPLES" -eq 1 ]]; then
  log "[3/4] 导入示例数据（合成数据，可随时删库重来）"
  "$PYTHON_BIN" -m liveops import --db "$DB_PATH" --samples
else
  log "[3/4] 跳过示例数据（需要时：python -m liveops import --db $DB_PATH --samples）"
fi

# ---------- 4. systemd（可选）----------
if [[ "$WITH_SYSTEMD" -eq 1 ]]; then
  log "[4/4] 安装 systemd 服务"
  [[ "$(id -u)" -eq 0 ]] || die "--systemd 需要 root 权限（用 sudo 运行）"
  UNIT=/etc/systemd/system/liveops.service
  cat > "$UNIT" <<EOF
[Unit]
Description=live-ops-copilot（直播运营智能分析）
After=network.target

[Service]
Type=simple
WorkingDirectory=$PREFIX
ExecStart=$PYTHON_BIN -m liveops serve --db $DB_PATH --host 127.0.0.1 --port $SERVICE_PORT
Restart=on-failure
RestartSec=3
StandardOutput=append:$DATA_DIR/liveops.log
StandardError=append:$DATA_DIR/liveops.error.log

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now liveops
  log "  已启动：systemctl status liveops"
else
  log "[4/4] 跳过 systemd（需要时加 --systemd 用 sudo 重跑，或手动 nohup）"
fi

echo
log "安装完成"
echo "  数据库：$DB_PATH"
echo "  启动：  cd $PREFIX && $PYTHON_BIN -m liveops serve --db $DB_PATH --port $SERVICE_PORT"
echo "  自检：  $PYTHON_BIN -m liveops doctor"
echo "  访问：  http://127.0.0.1:$SERVICE_PORT"
echo
warn "对外提供服务时务必加 --token（否则脚本会拒绝启动），并参考 deploy/nginx.conf.example 走反代"
warn "运维手册见 docs/RUNBOOK.md，验收清单见 docs/ACCEPTANCE.md"
