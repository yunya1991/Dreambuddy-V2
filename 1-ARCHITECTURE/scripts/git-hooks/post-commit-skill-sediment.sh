#!/bin/bash
# SKILL 自动登记 + 增量沉淀（机器层）
#
# 由 .git/hooks/post-commit 以 `... &` 后台调用，FAIL-OPEN：
#   1) auto_register_skill：本次提交若新增 SKILL.md → validate + 重建 registry
#      （内部已补跑 schema 1.1 迁移 + SKILL_INDEX 重生成）
#   2) skill_autosediment：从认知记忆挖候选 → 落 proposed 草稿（双位置）→ 重建索引
#
# 设计口径见 CLAUDE.md「4. 任务收尾 — SKILL 自动沉淀」。
set -u

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || exit 0
cd "$ROOT" || exit 0
GOV="1-ARCHITECTURE/skills/dream-skill-index-governance"
PY="${SKILL_SEDIMENT_PY:-/opt/anaconda3/bin/python3}"
mkdir -p 4-MEMORY/logs 2>/dev/null

if [ -f "$GOV/auto_register_skill.py" ]; then
  "$PY" "$GOV/auto_register_skill.py" --diff-base HEAD^ \
    --log-file 4-MEMORY/logs/skill_autoregister.log >/dev/null 2>&1 || true
fi

if [ -f "1-ARCHITECTURE/scripts/dream_wrapup.py" ]; then
  # dream-wrapup = 经验层统计 + SKILL 沉淀(内部调 skill_autosediment) + 文档未登记检测/增量 lint
  "$PY" 1-ARCHITECTURE/scripts/dream_wrapup.py --write-index >/dev/null 2>&1 || true
elif [ -f "$GOV/skill_autosediment.py" ]; then
  "$PY" "$GOV/skill_autosediment.py" >/dev/null 2>&1 || true
fi
