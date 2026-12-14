#!/bin/bash
# ============================================================
# Dreambuddy V2 — 每日日线增量回填 + 因子面板导出（云端）
# 由 dreambuddy-daily-ohlc-backfill.timer 在 dal-backup 之后（04:40）调用。
#
# 背景：2026-11-15 的日线回填是一次性的，之后没有增量任务，导致
# `BTC/USDT close_1d` 停在 2026-11-14、八维 C3 价格图滞后 25 天。
#
# 回滚口径：复用当天 dal-backup 的 VACUUM 副本作为写前备份，避免每日
# 再产生 19G 重复备份；若找不到 30 小时内的 dal-backup，直接拒绝写入。
# ============================================================
set -uo pipefail

REPO_DIR="${REPO_DIR:-/home/luke/dreambuddy}"
BACKUP_DIR="${REPO_DIR}/19-数据访问层/data/backups"
PANEL_DIR="${REPO_DIR}/23-四层闭环自进化交易架构"
SYMBOLS="ADA/USDT,APT/USDT,ATOM/USDT,AVAX/USDT,BCH/USDT,BNB/USDT,BTC/USDT,DOGE/USDT,DOT/USDT,ETC/USDT,ETH/USDT,FIL/USDT,LINK/USDT,LTC/USDT,NEAR/USDT,SOL/USDT,TRX/USDT,UNI/USDT,XLM/USDT,XRP/USDT"

log() { echo "[$(date '+%F %T')] $*"; }

cd "${REPO_DIR}" || exit 1

latest_backup="$(ls -1t "${BACKUP_DIR}"/dreambuddy_core_*.db 2>/dev/null | head -1)"
if [ -z "${latest_backup}" ]; then
    log "[SKIP] 无 dal-backup 副本，拒绝写入"
    exit 1
fi
age_h=$(( ($(date +%s) - $(stat -c %Y "${latest_backup}")) / 3600 ))
if [ "${age_h}" -gt 30 ]; then
    log "[SKIP] 最新备份已 ${age_h}h（${latest_backup}），拒绝写入"
    exit 1
fi

log "[START] symbols=${SYMBOLS} backup=${latest_backup}"
/home/luke/venv-trading/bin/python \
    "19-数据访问层/scripts/backfill_daily_ohlc_incremental.py" \
    --symbols "${SYMBOLS}" --days 30 --apply --backup-file "${latest_backup}"
rc=$?
if [ "${rc}" -ne 0 ]; then
    log "[FAIL] 日线回填 rc=${rc}"
    exit "${rc}"
fi

cd "${PANEL_DIR}" || exit 1

# 发布日历必须先于面板导出刷新：否则新增月度观测会因缺少 release 证据
# 被标记为 pit_unsafe，甚至让整个因子不可用。ALFRED 增量接口幂等。
/home/luke/venv-trading/bin/python -m dreambuddy_evolution.scripts.backfill_macro_release_calendar \
    --dal-db "${REPO_DIR}/19-数据访问层/data/dreambuddy_core.db"
rc=$?
if [ "${rc}" -ne 0 ]; then
    log "[FAIL] macro release calendar rc=${rc}；停止面板导出，避免继续物化缺失证据的窗口"
    exit "${rc}"
fi

/home/luke/venv-trading/bin/python -m dreambuddy_evolution.scripts.export_factor_panel \
    --db "${REPO_DIR}/19-数据访问层/data/dreambuddy_core.db" \
    --out "data/factor_panel_v1.db"
rc=$?
log "[DONE] panel export rc=${rc}"
exit "${rc}"
