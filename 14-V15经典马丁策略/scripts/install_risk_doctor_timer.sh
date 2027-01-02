#!/usr/bin/env bash
# 安装 V15 只读 risk-doctor 全币风险快照任务（云端 systemd timer）。
# 幂等：可在代码 git pull 后重复执行。需要 sudo 写 /etc/systemd/system。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
V15_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DEPLOY_USER="${V15_DEPLOY_USER:-luke}"
DEPLOY_HOME="${V15_DEPLOY_HOME:-/home/${DEPLOY_USER}}"
DEFAULT_PY="${DEPLOY_HOME}/venv-trading/bin/python"
if [[ -x "${DEFAULT_PY}" ]]; then
  PYTHON_BIN="${V15_PYTHON_BIN:-${DEFAULT_PY}}"
else
  PYTHON_BIN="${V15_PYTHON_BIN:-python3}"
fi
TIMER_CALENDAR="${V15_RISK_DOCTOR_CALENDAR:-*-*-* *:20:00 UTC}"
ENV_FILE="${V15_ENV_FILE:-${DEPLOY_HOME}/.v15-trader.env}"
LOG_DIR="${V15_DIR}/logs"
OUTPUT_DIR="${V15_DIR}/data/risk_doctor"
LOG_FILE="${LOG_DIR}/risk_doctor.log"

mkdir -p "${LOG_DIR}" "${OUTPUT_DIR}"
chown -R "${DEPLOY_USER}:${DEPLOY_USER}" "${OUTPUT_DIR}"
touch "${LOG_FILE}"
chown "${DEPLOY_USER}:${DEPLOY_USER}" "${LOG_FILE}"

SERVICE_PATH="/etc/systemd/system/v15-risk-doctor.service"
TIMER_PATH="/etc/systemd/system/v15-risk-doctor.timer"

cat > "${SERVICE_PATH}" <<EOF
[Unit]
Description=V15 read-only risk doctor snapshot
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=${DEPLOY_USER}
WorkingDirectory=${V15_DIR}
Environment="HOME=${DEPLOY_HOME}"
Environment="PYTHONPATH=${V15_DIR}/lib:${V15_DIR}/core"
EnvironmentFile=-${ENV_FILE}
ExecStart=${PYTHON_BIN} ${V15_DIR}/run.py risk-doctor
StandardOutput=append:${LOG_FILE}
StandardError=append:${LOG_FILE}
TimeoutStartSec=1800
EOF

cat > "${TIMER_PATH}" <<EOF
[Unit]
Description=V15 risk-doctor hourly snapshot timer (:20 UTC)

[Timer]
OnCalendar=${TIMER_CALENDAR}
Persistent=true
AccuracySec=2min
RandomizedDelaySec=2min
Unit=v15-risk-doctor.service

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable v15-risk-doctor.timer
systemctl restart v15-risk-doctor.timer

echo "installed: ${SERVICE_PATH}"
echo "installed: ${TIMER_PATH}"
systemctl list-timers v15-risk-doctor.timer --all --no-pager
echo "手动执行：sudo systemctl start v15-risk-doctor.service"
echo "日志：${LOG_FILE}"
