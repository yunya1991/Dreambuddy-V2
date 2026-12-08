#!/usr/bin/env bash
# H7 数据回填 · 云端执行入口（两阶段：dry-run / apply）
# 用法（在云端以 luke 身份运行）：
#   sudo -n -u luke -H bash /home/luke/dreambuddy/23-四层闭环自进化交易架构/scripts/h7_cloud_backfill.sh dry-run
#   sudo -n -u luke -H bash /home/luke/dreambuddy/23-四层闭环自进化交易架构/scripts/h7_cloud_backfill.sh apply
# 安全：先 .backup 生产库；dry-run 不落库；apply 幂等（INSERT OR REPLACE）。
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DOMAIN_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"           # 23-四层闭环自进化交易架构
REPO_ROOT="$(cd "$DOMAIN_DIR/.." && pwd)"            # 仓库根
DB="$REPO_ROOT/19-数据访问层/data/dreambuddy_core.db"
BACKUP_DIR="$REPO_ROOT/19-数据访问层/data/backups"
PY="python3"
TS="$(date +%Y%m%d_%H%M%S)"

mode="${1:-dry-run}"
if [[ "$mode" != "dry-run" && "$mode" != "apply" ]]; then
  echo "用法: $0 {dry-run|apply}"; exit 2
fi
APPLY=0; [[ "$mode" == "apply" ]] && APPLY=1
DRYFLAG=""; [[ $APPLY -eq 0 ]] && DRYFLAG="--dry-run"

section() { echo; echo "========== $1 =========="; }

section "环境核对"
echo "user=$(whoami)  repo=$REPO_ROOT"
cd "$REPO_ROOT" || { echo "ERR: 无法进入仓库"; exit 1; }
echo "HEAD=$(git log --oneline -1)"
echo "DB=$DB"; test -f "$DB" || { echo "ERR: 核心库不存在"; exit 1; }
echo "COINGECKO_KEY_SET=${COINGECKO_API_KEY:+yes}"

section "备份生产库（硬约束）"
mkdir -p "$BACKUP_DIR"
BACKUP="$BACKUP_DIR/dreambuddy_core_h7_$TS.db"
sqlite3 "$DB" ".backup '$BACKUP'" && echo "备份完成: $BACKUP ($(du -h "$BACKUP" | cut -f1))" || { echo "ERR: 备份失败，中止"; exit 1; }

count_rows() {
  "$PY" - "$DB" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1]); con.row_factory = sqlite3.Row
keys = [
    ("cycle_signals","bottom_mvrv_value"),
    ("cycle_signals","bottom_nupl_value"),
    ("cycle_signals","bottom_puell-multiple_value"),
    ("cycle_signals","bottom_reserve-risk_value"),
    ("okx_derivatives","funding_rate_pct"),
    ("overview_market","btc_dominance_pct"),
    ("overview_market","global_change24_pct"),
    ("stablecoin_supply","total_circulating_usd_bln"),
]
for sc, m in keys:
    r = con.execute(
        "SELECT COUNT(*) c, MIN(timestamp) mn, MAX(timestamp) mx FROM mm_metrics "
        "WHERE sub_category=? AND metric_name=?", (sc, m)).fetchone()
    import datetime as dt
    mn = dt.datetime.utcfromtimestamp(r["mn"]).date() if r["mn"] else None
    mx = dt.datetime.utcfromtimestamp(r["mx"]).date() if r["mx"] else None
    print(f"  {sc:18s} {m:32s} n={r['c']:>6d}  {mn} ~ {mx}")
PY
}

section "回填前行数（target keys）"
count_rows

run() { echo "+ $*"; "$@"; echo "  [exit=$?]"; }

section "回填脚本（mode=$mode）"
cd "$DOMAIN_DIR"
run "$PY" scripts/backfill_funding_history.py --dst "$DB" --days 2500 $DRYFLAG
run "$PY" scripts/backfill_cycle_signals.py   --dst "$DB" --days 5000 $DRYFLAG
if [[ -n "${COINGECKO_API_KEY:-}" ]]; then
  run "$PY" scripts/backfill_overview_market.py --dst "$DB" --days max $DRYFLAG
else
  echo "[overview] 跳过：未设置 COINGECKO_API_KEY（C7 靠 C4 兜底，不阻塞 5 维达标）"
fi
cd "$REPO_ROOT"
run "$PY" 54-L1架构能力聚合层/scripts/backfill_stablecoin_supply.py --db "$DB" --days 1095 $DRYFLAG

if [[ $APPLY -eq 1 ]]; then
  section "回填后行数（target keys）"
  count_rows

  section "重导出面板 factor_panel_v1.db"
  cd "$DOMAIN_DIR"
  run "$PY" -m dreambuddy_evolution.scripts.export_factor_panel --db "$DB" --out data/factor_panel_v1.db
fi

section "完成（mode=$mode）"
echo "备份: $BACKUP"
echo "后续：触发快照同步 com.dreambuddy.dbsync 拉只读面板回本地，然后本地跑 A1 验收："
echo "  cd $DOMAIN_DIR && python3 scripts/wp_f1_a1_audit_readonly.py"
