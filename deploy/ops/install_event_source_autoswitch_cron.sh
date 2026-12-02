#!/usr/bin/env bash
# 安装/移除事件源自动切换 cron（幂等，按标记行替换）。
# 用法：
#   ./install_event_source_autoswitch_cron.sh            # 安装（默认用户 luke）
#   ./install_event_source_autoswitch_cron.sh --remove   # 移除
# 策略：每 15 分钟一轮，错开整点 5 分钟，避免与 42 run_bus（0/15/30/45）同刻。
set -euo pipefail

REPO="${DREAMBUDDY_REPO:-/home/luke/dreambuddy}"
CRON_USER="${DREAMBUDDY_CRON_USER:-luke}"
MARK="# dreambuddy-event-source-autoswitch"
SCHEDULE="${DREAMBUDDY_AUTOSWITCH_SCHEDULE:-5,20,35,50 * * * *}"
WRAPPER="$REPO/deploy/ops/run_event_source_autoswitch.sh"
LINE="$SCHEDULE $WRAPPER $MARK"

cron_cmd=(crontab)
if [ "$(id -u)" = "0" ]; then
  cron_cmd=(crontab -u "$CRON_USER")
fi

current="$("${cron_cmd[@]}" -l 2>/dev/null || true)"
filtered="$(printf '%s\n' "$current" | grep -vF "$MARK" || true)"

if [ "${1:-}" = "--remove" ]; then
  printf '%s\n' "$filtered" | sed '/^$/d' | "${cron_cmd[@]}" -
  echo "removed: $MARK"
  exit 0
fi

chmod +x "$WRAPPER"
{
  printf '%s\n' "$filtered" | sed '/^$/d'
  printf '%s\n' "$LINE"
} | "${cron_cmd[@]}" -

echo "installed ($CRON_USER): $LINE"
