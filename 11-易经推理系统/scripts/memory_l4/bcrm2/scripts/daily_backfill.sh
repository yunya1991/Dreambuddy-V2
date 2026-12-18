#!/bin/bash
# 11 域每日轨迹回填：OKX 日线 → regime_state_daily（幂等 upsert）
# 由 ~/Library/LaunchAgents/com.dreambuddy.evolution_daily.plist 每日 03:30 调用
# 手动执行：bash 11-易经推理系统/scripts/memory_l4/bcrm2/scripts/daily_backfill.sh
set -euo pipefail

ROOT="/Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/11-易经推理系统"
PY="/opt/anaconda3/bin/python3"
BCRM2="$ROOT/scripts/memory_l4/bcrm2"
DB="$ROOT/scripts/artifacts/evolution_btc/evolution.db"
CSV_DIR="$ROOT/scripts/memory_l4/data/klines"
BK_DIR="$ROOT/scripts/artifacts/evolution_btc/backups"
OUT="/tmp/evolution_btc_daily.json"
LOG_DIR="$ROOT/logs"
LOG="$LOG_DIR/evolution_daily.log"
LOCK="/tmp/evolution_daily.lock"

mkdir -p "$LOG_DIR" "$CSV_DIR" "$BK_DIR"
exec >>"$LOG" 2>&1

# 防重入：上一轮未结束则直接退出
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "[$(date '+%F %T')] skip: previous run still active"
  exit 0
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

echo "=== $(date '+%F %T') start ==="
cd "$BCRM2"

# 写前滚动备份（单文件覆盖，保留上一日状态）
"$PY" - "$DB" "$BK_DIR/evolution-prev.db" <<'PY'
import sqlite3, sys
src, dst = sys.argv[1], sys.argv[2]
s = sqlite3.connect('file:' + src + '?mode=ro', uri=True)
d = sqlite3.connect(dst)
s.backup(d)
d.close(); s.close()
print('[backup] ok ->', dst)
PY

"$PY" scripts/fetch_okx_klines_csv.py --symbols BTCUSDT --limit 300 --out-dir "$CSV_DIR"
"$PY" run_evolution_pipeline.py --csv "$CSV_DIR/BTCUSDT_1D.csv" --out "$OUT" \
  --window 90 --symbol BTCUSDT --sqlite-db "$DB"

echo "=== $(date '+%F %T') done ==="
