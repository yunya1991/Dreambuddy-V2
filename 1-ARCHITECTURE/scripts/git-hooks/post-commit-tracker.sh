#!/usr/bin/env bash
# post-commit-tracker — 当本次 commit 触及架构看板的数据源时，重跑生成器刷新 data.js。
#
# 设计：
#   - 非阻塞：生成器失败不影响已完成的 commit，也不自动 commit 产物。
#   - 产物（data.js / validation_report.md / index.html 版本号）留在工作区，
#     由用户在下一次 commit 时纳入版本（遵循「不自动 commit」约束）。
#   - 用 ASCII 路径子串匹配，规避非 UTF-8 locale 下中文目录名匹配失败。
#
# 安装（一次性，本地）：在 .git/hooks/post-commit 末尾追加调用本脚本；
# 或把本脚本复制/软链到 .git/hooks/post-commit（注意不要覆盖现有 REA 审计 hook）。
set -uo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || exit 0
cd "$REPO_ROOT" || exit 0

# 影响看板可量化指标的源路径子串（命中其一即重生成）
PATTERN='build_arch_tracker\.py|templates/modules\.json|capability_manifest\.yaml|contracts/|1-ARCHITECTURE/DECISIONS\.md|registry\.yaml|bus_state\.json|ml_trade_service\.py|2-KNOWLEDGE/wiki/|emergence_metrics\.jsonl|cognitive_memory\.db'

CHANGED="$(git show --name-only --pretty=format: HEAD 2>/dev/null | LC_ALL=C grep -E "$PATTERN" || true)"
if [ -z "$CHANGED" ]; then
  exit 0
fi

echo "[post-commit-tracker] 检测到看板源变更，重跑生成器..."
/opt/anaconda3/bin/python3 "$REPO_ROOT/1-ARCHITECTURE/scripts/build_arch_tracker.py" \
  || echo "[post-commit-tracker] 生成器运行失败（非阻塞，已忽略）" >&2
