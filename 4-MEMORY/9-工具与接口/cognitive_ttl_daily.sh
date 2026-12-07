#!/bin/bash
# 记忆库双重维护 wrapper —— 先 JSON 层 --cycle，再 DB 级 --db-cycle --apply。
#
# 背景：每日定时任务此前只跑 --cycle（仅维护 bayesian_memories.json，
#       SQLite 库里 31 万条 rag-bridge 轨迹无人清理）。--db-cycle 默认
#       dry-run，须显式 --apply 才真删。两者不能同时传（main 函数里
#       db_cycle 分支会提前 return），故用 wrapper 串行执行。
#
# 使用：
#   bash cognitive_ttl_daily.sh            # 正式执行
#   bash cognitive_ttl_daily.sh --dry-run  # 全程干跑（两层都不改）
set -euo pipefail

ROOT="/Users/zhangjiangtao/WorkBuddy/dreambuddy-v2"
TTL="${ROOT}/4-MEMORY/9-工具与接口/memory_ttl_manager.py"
cd "$(dirname "$TTL")"

DRY_FLAG=""
[ "${1:-}" = "--dry-run" ] && DRY_FLAG="--dry-run"

echo "=== $(date '+%Y-%m-%d %H:%M:%S') cognitive-ttl daily ==="

# Stage 1: JSON 层维护（bayesian_memories.json 归并/审计）
echo "[Stage 1] JSON layer --cycle ${DRY_FLAG}"
/usr/bin/python3 "$TTL" --cycle ${DRY_FLAG:+--dry-run}

# Stage 2: DB 级分级 TTL（默认 scope=rag-bridge,l0.scheduler,l1_router）
echo "[Stage 2] DB layer --db-cycle --apply ${DRY_FLAG}"
if [ -n "$DRY_FLAG" ]; then
    /usr/bin/python3 "$TTL" --db-cycle        # --db-cycle 默认 dry-run
else
    /usr/bin/python3 "$TTL" --db-cycle --apply
fi

echo "=== $(date '+%Y-%m-%d %H:%M:%S') done ==="
