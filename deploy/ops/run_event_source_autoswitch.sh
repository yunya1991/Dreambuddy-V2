#!/usr/bin/env bash
# 事件源自动切换：先采一轮 P0/P1 对照快照，再跑门禁判定（SPEC-20261202 §7.5）。
# 幂等、可重叠保护；仅当 P0/P1 全达标时才会原子写 event_source_switch.json。
set -uo pipefail

REPO="${DREAMBUDDY_REPO:-/home/luke/dreambuddy}"
PY="${DREAMBUDDY_PY:-/home/luke/venv-trading/bin/python}"
LOG_DIR="${DREAMBUDDY_LOG_DIR:-/home/luke/logs}"
LOG="$LOG_DIR/event-source-autoswitch.log"
WORKDIR="$REPO/50-NN主矛盾评估器"

mkdir -p "$LOG_DIR"

# 防止上一轮未结束就重入（flock 在 Linux 可用；获取失败直接跳过本轮）。
exec 9>"$LOG_DIR/event-source-autoswitch.lock"
if ! flock -n 9; then
  echo "[$(date -Iseconds)] skip: previous run still active" >>"$LOG"
  exit 0
fi

cd "$WORKDIR" || { echo "[$(date -Iseconds)] error: missing $WORKDIR" >>"$LOG"; exit 1; }

{
  echo "[$(date -Iseconds)] start"
  "$PY" tools/compare_event_sources.py
  compare_rc=$?
  "$PY" tools/event_source_auto_switch.py
  switch_rc=$?
  echo "[$(date -Iseconds)] done compare_rc=$compare_rc switch_rc=$switch_rc"
} >>"$LOG" 2>&1

# 推送任务新鲜度给 15 Pushgateway（监控 jobs.event_source_autoswitch）。
PUSH_JOB="$REPO/15-监控告警系统/scripts/push_job.sh"
if [ -x "$PUSH_JOB" ]; then
  if [ "${compare_rc:-1}" -eq 0 ] && [ "${switch_rc:-1}" -eq 0 ]; then
    job_status=success
  else
    job_status=failed
  fi
  "$PUSH_JOB" event_source_autoswitch "$job_status" >>"$LOG" 2>&1 || true
fi
