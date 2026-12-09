#!/bin/bash
# ============================================================
# Dreambuddy 安全清理脚本（仓库版，替代云端漂移的 /home/luke/bin/safe-clean.sh）
#
# 背景：原脚本用 `git clean -fdx`，`-x` 会删除所有 .gitignore 忽略的运行时
# 产物；但其 CRITICAL_PATHS 白名单只覆盖 6 项（易经/39 案例/19 DB/4-MEMORY DB），
# 遗漏 29 预测市场索引(ml_data)、29 runtime 快照(cycle_snapshot 等)、18 runtime
# (prediction_watchlist) → 每次清理后经济日历 PM/历史周期推演/基线信号全部降级。
#
# 本版修正：
#   1) `git clean -fd`（去掉 -x）：只清 untracked 非 ignored 文件，
#      所有 .gitignore 忽略的运行期产物（29 runtime/ml_data、18 runtime 等）不再被删；
#   2) 白名单补齐 29/18/23 运行期目录，双保险；
#   3) 清理前后备份/恢复并校验，失败保留备份。
#
# 用法：sudo -u luke bash deploy/ops/safe-clean.sh
# ============================================================
set -uo pipefail
REPO_DIR="${DREAMBUDDY_REPO:-/home/luke/dreambuddy}"
BACKUP_ROOT="${DREAMBUDDY_BACKUP_ROOT:-/home/luke/runtime-data-backup}"
TS="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="${BACKUP_ROOT}/${TS}"

# 即便用了 `-fd`（ignored 免删），仍显式备份这些关键运行期产物，双保险。
CRITICAL_PATHS=(
    "11-易经推理系统/.workbuddy/memory_l4/stats"
    "39-金融语义蒸馏系统/trade_cases.jsonl"
    "39-金融语义蒸馏系统/case_statistics.json"
    "39-金融语义蒸馏系统/causal_candidates.json"
    "19-数据访问层/data/dreambuddy_core.db"
    "4-MEMORY/data/cognitive_memory.db"
    "29-事件驱动策略系统/runtime"
    "29-事件驱动策略系统/ml_data"
    "18-数据获取中心/runtime"
    "23-四层闭环自进化交易架构/runtime/entry23_heartbeat.json"
)

cd "${REPO_DIR}" || exit 1
mkdir -p "${BACKUP_DIR}"

backup_count=0
for p in "${CRITICAL_PATHS[@]}"; do
    if [ -e "${REPO_DIR}/${p}" ]; then
        mkdir -p "${BACKUP_DIR}/$(dirname "${p}")"
        cp -a "${REPO_DIR}/${p}" "${BACKUP_DIR}/${p}"
        backup_count=$((backup_count + 1))
    fi
done
echo "[OK] 已备份 ${backup_count} 项关键数据 -> ${BACKUP_DIR}"

# `-fd` 而非 `-fdx`：不删 .gitignore 忽略的运行期产物
git reset --hard HEAD 2>&1 | tail -1
git clean -fd 2>&1 | tail -3
echo "[OK] git 清理完成（-fd，ignored 运行期产物保留）"

restore_count=0
for p in "${CRITICAL_PATHS[@]}"; do
    if [ -e "${BACKUP_DIR}/${p}" ]; then
        mkdir -p "${REPO_DIR}/$(dirname "${p}")"
        cp -a "${BACKUP_DIR}/${p}" "${REPO_DIR}/${p}"
        restore_count=$((restore_count + 1))
    fi
done
echo "[OK] 已恢复 ${restore_count} 项关键数据"

fail=0
for p in "${CRITICAL_PATHS[@]}"; do
    if [ -e "${BACKUP_DIR}/${p}" ] && [ ! -e "${REPO_DIR}/${p}" ]; then
        echo "[ERROR] 恢复校验失败: ${p}"
        fail=1
    fi
done
if [ "${fail}" = "1" ]; then
    echo "[ERROR] 校验失败，备份数据保留于 ${BACKUP_DIR}"
    exit 1
fi
echo "[OK] 校验通过，工作区状态: $(git status --short | wc -l) 项变更"
echo "[OK] 安全清理完成（备份保留于 ${BACKUP_DIR}）"

find "${BACKUP_ROOT}" -maxdepth 1 -type d -mtime +7 -exec rm -rf {} + 2>/dev/null || true
exit 0
