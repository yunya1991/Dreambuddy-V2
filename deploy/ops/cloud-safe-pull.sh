#!/usr/bin/env bash
# ============================================================
# cloud-safe-pull.sh — 云端安全拉取（三段式：本地→GitHub→云端）
#
# 背景：直接 `git stash push -u → pull --ff-only → stash pop` 时，若服务在窗口内
#       重建了同名未跟踪运行期文件，`stash pop` 会因冲突失败并保留 stash，
#       未跟踪产物滞留在 stash，工作区丢失（曾导致 29 cycle_forecasts.json 缺失）。
#
# 本脚本策略：
#   1) 脏则 stash（含 untracked），pull --ff-only；
#   2) 先尝试 stash pop；
#   3) pop 失败时，仅从 stash 的 untracked 树恢复“工作区不存在”的文件，
#      已存在（可能更新）的运行期文件绝不覆盖；
#   4) stash 默认保留以便审计（--drop-stash 可丢弃）。
#
# 用法：
#   bash deploy/ops/cloud-safe-pull.sh [--repo PATH] [--branch main] [--dry-run] [--drop-stash]
#   非仓库属主执行时会自动 `sudo -n -u <owner>` 重入。
# ============================================================
set -uo pipefail

REPO="${DREAMBUDDY_REPO:-/home/luke/dreambuddy}"
BRANCH="${DREAMBUDDY_BRANCH:-main}"
OWNER=""
DRY_RUN=0
KEEP_STASH=1
POP_LOG="/tmp/cloud-safe-pull-pop.log"

usage() {
  sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) REPO="$2"; shift 2 ;;
    --branch) BRANCH="$2"; shift 2 ;;
    --owner) OWNER="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --drop-stash) KEEP_STASH=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done

if [ ! -d "$REPO/.git" ]; then
  echo "[safe-pull] not a git repo: $REPO" >&2
  exit 2
fi

if [ -z "$OWNER" ]; then
  OWNER="$(stat -c %U "$REPO" 2>/dev/null || stat -f %Su "$REPO" 2>/dev/null || true)"
fi

CUR_USER="$(id -un)"
if [ -n "$OWNER" ] && [ "$CUR_USER" != "$OWNER" ]; then
  if ! sudo -n true 2>/dev/null; then
    echo "[safe-pull] need passwordless sudo to switch to $OWNER" >&2
    exit 3
  fi
  args=(--repo "$REPO" --branch "$BRANCH" --owner "$OWNER")
  [ "$DRY_RUN" = 1 ] && args+=(--dry-run)
  [ "$KEEP_STASH" = 0 ] && args+=(--drop-stash)
  exec sudo -n -u "$OWNER" -H bash "$0" "${args[@]}"
fi

G() { git -C "$REPO" -c core.quotePath=false "$@"; }

if ! G rev-parse --git-dir >/dev/null 2>&1; then
  echo "[safe-pull] invalid git worktree: $REPO" >&2
  exit 2
fi

BEFORE="$(G rev-parse --short HEAD)"
DIRTY="$(G status --porcelain | wc -l | tr -d ' ')"
echo "[safe-pull] repo=$REPO branch=$BRANCH head=$BEFORE dirty=$DIRTY"

STASHED=0
if [ "$DIRTY" != "0" ]; then
  if [ "$DRY_RUN" = 1 ]; then
    echo "[dry-run] would stash $DIRTY entries (including untracked)"
  else
    if G stash push -u -m "safe-pull $(date -u +%Y%m%dT%H%M%SZ) from $BEFORE" >/dev/null; then
      STASHED=1
      echo "[safe-pull] stashed $DIRTY entries"
    else
      echo "[safe-pull] stash failed; abort before pull" >&2
      exit 4
    fi
  fi
fi

if [ "$DRY_RUN" = 1 ]; then
  echo "[dry-run] would: git pull --ff-only origin $BRANCH"
  [ "$STASHED" = 1 ] && echo "[dry-run] would restore stash (pop, fallback=missing-only)"
  exit 0
fi

if ! G pull --ff-only origin "$BRANCH"; then
  echo "[safe-pull] pull --ff-only failed; restoring stash and abort" >&2
  if [ "$STASHED" = 1 ]; then
    G stash pop >/dev/null 2>&1 || echo "[safe-pull] WARN stash kept at stash@{0}" >&2
  fi
  exit 5
fi

if [ "$STASHED" = 1 ]; then
  if G stash pop >"$POP_LOG" 2>&1; then
    echo "[safe-pull] stash pop ok"
  else
    echo "[safe-pull] stash pop partial; restoring only MISSING untracked files"
    MISSING=()
    while IFS= read -r -d '' path; do
      if [ ! -e "$REPO/$path" ]; then
        MISSING+=("$path")
      fi
    done < <(G ls-tree -r -z --name-only "stash@{0}^3" 2>/dev/null || true)

    if [ "${#MISSING[@]}" -gt 0 ]; then
      restored=0
      for path in "${MISSING[@]}"; do
        if G checkout "stash@{0}^3" -- "$path" 2>/dev/null; then
          restored=$((restored + 1))
        fi
      done
      G reset -q -- "${MISSING[@]}" >/dev/null 2>&1 || true
      echo "[safe-pull] restored $restored/${#MISSING[@]} missing untracked files"
    else
      echo "[safe-pull] no missing untracked files"
    fi

    if [ "$KEEP_STASH" = 1 ]; then
      echo "[safe-pull] stash kept at stash@{0} (audit; use --drop-stash to remove)"
    else
      G stash drop "stash@{0}" >/dev/null 2>&1 || true
      echo "[safe-pull] stash dropped"
    fi
  fi
fi

AFTER="$(G rev-parse HEAD)"
echo "[safe-pull] done head=$AFTER"
