#!/usr/bin/env bash
# Yahoo 长窗口日频价格 → 19 DAL mm_metrics（M2 回测数据补齐）
# 幂等（INSERT OR REPLACE）；写前自动 .backup；供云端 cron 日更。
# 手动：sudo -n -u luke -H bash 18-数据获取中心/scripts/yahoo_dal_refresh.sh
# cron：25 23 * * * /home/luke/dreambuddy/18-数据获取中心/scripts/yahoo_dal_refresh.sh
set -uo pipefail

REPO="${REPO_ROOT:-/home/luke/dreambuddy}"
PY="${PYTHON_BIN:-/home/luke/venv-trading/bin/python}"
LOG="${YAHOO_DAL_LOG:-/tmp/yahoo_dal_refresh.log}"
SYMBOLS="${YAHOO_SYMBOLS:-SPY QQQ GLD CPER FXI MCHI IEF TLT}"
LOCK="/tmp/yahoo_dal_refresh.lock"

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "=== $(date -u +%FT%TZ) skip: another run holds $LOCK ===" >>"$LOG"
  exit 0
fi

cd "$REPO/18-数据获取中心"
echo "=== $(date -u +%FT%TZ) start symbols=[$SYMBOLS] ===" >>"$LOG"
PYTHONPATH="$REPO/18-数据获取中心" "$PY" -m data_center.cli.backfill_yahoo_series_to_dal \
  --symbols $SYMBOLS --apply >>"$LOG" 2>&1
rc=$?
echo "=== $(date -u +%FT%TZ) done rc=$rc ===" >>"$LOG"
exit "$rc"
