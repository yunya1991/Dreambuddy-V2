#!/bin/bash
# 项目日志截断 — 防止无轮转日志无限增长
# 由 LaunchAgent com.dreambuddy.log-rotate 每日 03:10 触发；也可手动 bash 执行
# 策略：*.log 单文件超过 THRESHOLD_MB（默认 50MB）即原地截断为 0。
#       采用 `: > file` 截断而非删除，保留文件句柄，正在运行的服务不会中断/丢 fd。
set -uo pipefail

ROOT="/Users/zhangjiangtao/WorkBuddy/dreambuddy-v2"
SELF_LOG="${ROOT}/31-分布式计算部署/phase7/log-rotate.log"
THRESHOLD_MB="${THRESHOLD_MB:-50}"
LIMIT=$(( THRESHOLD_MB * 1024 * 1024 ))

ts() { date '+%F %T'; }
mkdir -p "$(dirname "${SELF_LOG}")"

while IFS= read -r -d '' f; do
    size=$(stat -f%z "$f" 2>/dev/null || echo 0)
    if [ "${size}" -gt "${LIMIT}" ]; then
        : > "$f"
        echo "[$(ts)] truncated $(( size / 1048576 ))MB -> 0  $f" >> "${SELF_LOG}"
    fi
done < <(find "${ROOT}" -type f -name "*.log" \
    -not -path "*/.git/*" \
    -not -path "*/node_modules/*" \
    -not -path "*/.next/*" \
    -not -path "*/__pycache__/*" \
    -not -path "*/.cache/*" \
    -not -path "${SELF_LOG}" \
    -print0 2>/dev/null)

# 自身日志上限保护
size=$(stat -f%z "${SELF_LOG}" 2>/dev/null || echo 0)
[ "${size}" -gt "${LIMIT}" ] && : > "${SELF_LOG}"

exit 0
