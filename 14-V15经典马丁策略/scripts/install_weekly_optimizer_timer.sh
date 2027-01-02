#!/usr/bin/env bash
# 安装 V15 周度策略参数寻优器（report-only）systemd timer。
# 幂等：代码 git pull 后可重复执行。需要 sudo 写 /etc/systemd/system。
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
TIMER_CALENDAR="${V15_WEEKLY_OPTIMIZER_CALENDAR:-Mon *-*-* 00:05:00 UTC}"
ENV_FILE="${V15_ENV_FILE:-${DEPLOY_HOME}/.v15-trader.env}"
LOG_DIR="${V15_DIR}/logs"
ARTIFACT_DIR="${V15_DIR}/data/capital_manager"
LOG_FILE="${LOG_DIR}/weekly_optimizer.log"

mkdir -p "${LOG_DIR}" "${ARTIFACT_DIR}"
chown -R "${DEPLOY_USER}:${DEPLOY_USER}" "${ARTIFACT_DIR}"
touch "${LOG_FILE}"
chown "${DEPLOY_USER}:${DEPLOY_USER}" "${LOG_FILE}"

SERVICE_PATH="/etc/systemd/system/v15-weekly-optimizer.service"
TIMER_PATH="/etc/systemd/system/v15-weekly-optimizer.timer"

cat > "${SERVICE_PATH}" <<EOF
[Unit]
Description=V15 weekly strategy optimizer (report-only unless explicitly authorized)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=${DEPLOY_USER}
WorkingDirectory=${V15_DIR}
Environment="HOME=${DEPLOY_HOME}"
Environment="PYTHONPATH=${V15_DIR}/lib:${V15_DIR}/core"
EnvironmentFile=-${ENV_FILE}
ExecStart=${PYTHON_BIN} ${V15_DIR}/run.py capital_engine weekly
StandardOutput=append:${LOG_FILE}
StandardError=append:${LOG_FILE}
# 2027-01-02 云端实测：21 币完整三轮 BO + 分格矩阵会超过 2h（旧值会在报告落盘前被杀）。
# 周度任务允许长耗时，外层兜底放到 8h；文件锁负责防止并发重入。
TimeoutStartSec=8h
EOF

cat > "${TIMER_PATH}" <<EOF
[Unit]
Description=V15 weekly strategy optimizer timer (Monday 00:05 UTC, report-only)

[Timer]
OnCalendar=${TIMER_CALENDAR}
Persistent=true
AccuracySec=5min
RandomizedDelaySec=5min
Unit=v15-weekly-optimizer.service

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable v15-weekly-optimizer.timer
systemctl restart v15-weekly-optimizer.timer

echo "installed: ${SERVICE_PATH}"
echo "installed: ${TIMER_PATH}"
systemctl list-timers v15-weekly-optimizer.timer --all --no-pager
echo "手动执行（report-only）：sudo systemctl start v15-weekly-optimizer.service"
echo "日志：${LOG_FILE}"
