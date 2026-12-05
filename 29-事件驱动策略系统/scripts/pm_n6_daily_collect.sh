#!/usr/bin/env bash
# 每日采集编排（29 域，只读/shadow）：刷新未到期市场 → 经济日历过滤 → PIT 规模快照。
# 市场与规模优先读 18 域已采集的 19 DAL（pm_*），DAL 不可用时回退 gamma。
#
# 用法:
#   scripts/pm_n6_daily_collect.sh [ahead_days] [max_markets]
#   PM_N6_OFFLINE=1 scripts/pm_n6_daily_collect.sh   # 复用 raw 缓存，不联网刷新市场
#
# 说明:
#   * 第一步拉 gamma closed=false（宏观标签）并用 19 DAL mm_events 过滤未来事件；
#   * 第二步对过滤后的 uid 采集 gamma 当前累计规模，按 as_of 落快照；
#   * 快照只能服务 as_of 之后的未来事件（PIT），禁止回填历史；
#   * 不接 run.py、不 live；p_mkt 仍 shadow。
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$BASE_DIR"

AHEAD_DAYS="${1:-90}"
MAX_MARKETS="${2:-200}"
PYTHON="${PYTHON:-python3}"
FILTERED="ml_data/experiments/pm_markets_active_filtered_local.json"

OFFLINE_FLAG=()
if [[ "${PM_N6_OFFLINE:-0}" == "1" ]]; then
  OFFLINE_FLAG=(--offline)
fi

"$PYTHON" scripts/pm_n6_market_refresh.py --ahead-days "$AHEAD_DAYS" "${OFFLINE_FLAG[@]}"
"$PYTHON" scripts/pm_n6_poly_size_snapshot.py \
  --markets "$FILTERED" --max-markets "$MAX_MARKETS"

echo "[daily] done."
echo "[daily] consensus 评测（可选，shadow/只读）:"
echo "  $PYTHON scripts/pm_n6_consensus_index.py --source dal --poly-cache $FILTERED \\"
echo "    --out ml_data/experiments/pm_n6_consensus_active_shadow_local.json"
