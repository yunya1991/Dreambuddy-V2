#!/bin/bash
# Prediction market 14-day hourly candle backfill
# Run as: sudo -n -u luke -H bash -c 'sudo -n nohup /home/luke/dreambuddy/deploy/ops/run_pm_backfill.sh &'
set -e

cd /home/luke/dreambuddy
export DAL_DB_PATH=/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db

LOG=/home/luke/logs/datacenter/pm-backfill.log
echo "=== START $(date -u +%Y-%m-%dT%H:%M:%SZ) ===" >> "$LOG"

/home/luke/venv-trading/bin/python /home/luke/dreambuddy/18-数据获取中心/scripts/backfill_prediction_market_history.py \
  --venue all \
  --days 14 \
  --request-budget 2000 \
  --db /home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db \
  >> "$LOG" 2>&1

echo "=== DONE $(date -u +%Y-%m-%dT%H:%M:%SZ) ===" >> "$LOG"
