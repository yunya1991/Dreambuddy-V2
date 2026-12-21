#!/usr/bin/env bash
# 云端日更导入（2026-12-21）：抓取在 GitHub Runner 上做（见 .github/workflows/price-artifact.yml），
# 本机只做「拉代码 → 取最新制品 → 幂等落库」。写库前由 CLI 自动 .backup。
#
# 用法： sudo -u luke /home/luke/dreambuddy/deploy/scripts/import_price_artifact.sh
set -euo pipefail

REPO="${REPO:-/home/luke/dreambuddy}"
PY="${PY:-/home/luke/venv-trading/bin/python}"
ART_DIR="$REPO/18-数据获取中心/backfill/price_artifacts"

cd "$REPO"

# 运行期产物（JSON 快照等）会与 pull 冲突，先 stash；失败不阻断。
if ! git diff --quiet || [ -n "$(git ls-files -o --exclude-standard | head -1)" ]; then
  git stash push -u -m "cloud-runtime-$(date +%s)" >/dev/null 2>&1 || true
fi

git pull --ff-only origin main

LATEST=$(ls -1t "$ART_DIR"/us_prices_adj_*.json.gz 2>/dev/null | head -1 || true)
if [ -z "${LATEST:-}" ]; then
  echo "[import_price_artifact] 没有找到制品，退出" >&2
  exit 1
fi

echo "[import_price_artifact] 使用制品 $(basename "$LATEST")"
cd "$REPO/18-数据获取中心"
"$PY" -m data_center.cli.backfill_yahoo_series_to_dal --import-json "$LATEST" --apply
