#!/usr/bin/env bash
# 安装 V15 周度 release-mode allocation 生成任务（云端 systemd timer）。
# 幂等：可在代码 git pull 后重复执行。需要 root/可写 /etc/systemd/system 的 sudo。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
V15_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DEPLOY_USER="${V15_DEPLOY_USER:-luke}"
DEPLOY_HOME="${V15_DEPLOY_HOME:-/home/${DEPLOY_USER}}"
PYTHON_BIN="${V15_PYTHON_BIN:-python3}"
TIMER_CALENDAR="${V15_RELEASE_ALLOCATION_CALENDAR:-Mon *-*-* 00:30:00 UTC}"
LOG_DIR="${V15_DIR}/logs"
OUTPUT_DIR="${V15_DIR}/data/risk_replay"

LOG_FILE="${LOG_DIR}/release_allocation.log"
mkdir -p "${LOG_DIR}" "${OUTPUT_DIR}"
# installer 以 root 运行；产物/日志必须交还给服务用户 luke，否则 oneshot 无法写缓存和 JSON。
chown -R "${DEPLOY_USER}:${DEPLOY_USER}" "${OUTPUT_DIR}"
touch "${LOG_FILE}"
chown "${DEPLOY_USER}:${DEPLOY_USER}" "${LOG_FILE}"

SERVICE_PATH="/etc/systemd/system/v15-release-allocation.service"
TIMER_PATH="/etc/systemd/system/v15-release-allocation.timer"

cat > "${SERVICE_PATH}" <<EOF
[Unit]
Description=V15 weekly release-mode allocation generator
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=${DEPLOY_USER}
WorkingDirectory=${V15_DIR}
Environment="HOME=${DEPLOY_HOME}"
Environment="PYTHONPATH=${V15_DIR}/lib:${V15_DIR}/core:${V15_DIR}/scripts"
ExecStart=${PYTHON_BIN} ${V15_DIR}/scripts/research_walk_forward_release_modes.py --skip-adaptive --replay-output ${V15_DIR}/data/risk_replay/walk_forward_release_latest.json
StandardOutput=append:${LOG_DIR}/release_allocation.log
StandardError=append:${LOG_DIR}/release_allocation.log
TimeoutStartSec=2h
EOF

cat > "${TIMER_PATH}" <<EOF
[Unit]
Description=V15 weekly release-mode allocation timer (Monday 00:30 UTC)

[Timer]
OnCalendar=${TIMER_CALENDAR}
Persistent=true
AccuracySec=5min
RandomizedDelaySec=10min
Unit=v15-release-allocation.service

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable v15-release-allocation.timer
systemctl restart v15-release-allocation.timer

echo "installed: ${SERVICE_PATH}"
echo "installed: ${TIMER_PATH}"
systemctl list-timers v15-release-allocation.timer --all --no-pager
echo "手动生成首份 allocation：sudo systemctl start v15-release-allocation.service"
echo "日志：${LOG_DIR}/release_allocation.log"
