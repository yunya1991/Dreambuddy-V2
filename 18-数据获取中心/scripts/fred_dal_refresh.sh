#!/usr/bin/env bash
# FRED → 19 DAL 日更（62 理论周期 P3 代理序列）
# 幂等：INSERT OR REPLACE；写前由 CLI 自动 .backup；仅刷新下列序列，不动其它表
# 归属：18-数据获取中心（数据源域），由云端 crontab 每日 23:20 触发（40 日更 00:02 之前）
set -euo pipefail

REPO="${REPO_ROOT:-/home/luke/dreambuddy}"
PY="${PYTHON_BIN:-/home/luke/venv-trading/bin/python}"
LOG="${FRED_DAL_LOG:-/tmp/fred_dal_refresh.log}"
LOCK="/tmp/fred_dal_refresh.lock"
SERIES="${FRED_DAL_SERIES:-HOUST BUSINV ISRATIO GPDI}"

mkdir -p "$(dirname "$LOG")"

# 防重入（mkdir 原子锁；异常残留超过 6 小时自动清理）
if ! mkdir "$LOCK" 2>/dev/null; then
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +360 2>/dev/null)" ]; then
    rmdir "$LOCK" 2>/dev/null || true
  else
    echo "[fred_dal] skip:另一实例运行中 ($(date -u +%FT%TZ))" >>"$LOG"
    exit 0
  fi
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

cd "$REPO/18-数据获取中心"
echo "=== $(date -u +%FT%TZ) start series=[$SERIES] ===" >>"$LOG"
PYTHONPATH="$REPO/18-数据获取中心" "$PY" data_center/cli/backfill_fred_series_to_dal.py \
  --series $SERIES --apply >>"$LOG" 2>&1
rc=$?
echo "=== $(date -u +%FT%TZ) done rc=$rc ===" >>"$LOG"
exit "$rc"
