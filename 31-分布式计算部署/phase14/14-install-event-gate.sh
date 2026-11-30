#!/usr/bin/env bash
# 14-install-event-gate.sh — 云端安装 29 事件二层门禁（影子模式）
#
# 作用：
#   1) 安装 dreambuddy-event-gate.service/.timer（每 60s 评估新闻冲击 → 写 VetoState）
#   2) 默认 mode=shadow：只算、只写状态、只审计，不拦不平（SPEC §7.2 S0）
#   3) 首跑一次并打印 event_veto_state.json 状态
#
# 切实盘（须 P1 的 22 拦截/平仓接线完成后才允许）：
#   systemctl edit dreambuddy-event-gate.service
#   [Service]
#   Environment=EVENT_GATE_MODE=live
# 然后 systemctl daemon-reload，timer 下次触发即生效。
# 紧急关停：touch /home/luke/dreambuddy/29-事件驱动策略系统/runtime/EVENT_GATE_KILL
#
# 必须 root 执行（systemctl）；写文件一律 sudo -u luke -H，避免 root 属主。
set -euo pipefail

REPO=/home/luke/dreambuddy
UNIT_SRC="$REPO/29-事件驱动策略系统/deploy/systemd"
STATE="$REPO/29-事件驱动策略系统/runtime/event_veto_state.json"

if [[ ! -f "$UNIT_SRC/dreambuddy-event-gate.service" ]]; then
  echo "missing unit files in $UNIT_SRC — 先 git pull / bash update.sh 同步代码" >&2
  exit 1
fi

# 1) runtime 目录（luke 属主，runner 落盘状态用）
sudo -u luke -H mkdir -p "$REPO/29-事件驱动策略系统/runtime"

# 2) systemd 单元
install -m 644 "$UNIT_SRC/dreambuddy-event-gate.service" /etc/systemd/system/
install -m 644 "$UNIT_SRC/dreambuddy-event-gate.timer" /etc/systemd/system/
systemctl daemon-reload

# 3) 首跑（FAIL-OPEN：失败不阻断 timer 安装）
systemctl start dreambuddy-event-gate.service || true
systemctl enable --now dreambuddy-event-gate.timer

echo "timer: $(systemctl is-active dreambuddy-event-gate.timer)"
echo "--- last VetoState ---"
sudo -u luke -H cat "$STATE" 2>/dev/null | head -c 500 || echo "(state not written yet)"
echo ""
