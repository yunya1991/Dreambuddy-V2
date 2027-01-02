#!/usr/bin/env bash
# 安装 dreambuddy-cycle-assessment-provider systemd timer（云端，幂等）。
#
# 用法（在仓库根或组件目录均可）：
#   sudo bash "59-通用组件管理/components/cycle-assessment-provider/deploy/install_cycle_provider_timer.sh"
#
# 可用环境变量覆盖默认值：
#   CYCLE_PROVIDER_HOME=/home/luke
#   CYCLE_PROVIDER_PYTHON=/home/luke/venv-trading/bin/python
#   CYCLE_PROVIDER_ENV_FILE=/home/luke/.v15-trader.env
#   CYCLE_SOURCE_FILE=/home/luke/.dreambuddy/cycle-assessment/source/crypto_cycle_source.json
#   CYCLE_OUTPUT_FILE=/home/luke/dreambuddy/14-V15经典马丁策略/data/cycle_assessment.json
#   CYCLE_ASSET_CLASSES=crypto
#
# systemd 单元按 SPEC §7.3 固定 User=luke。
#
# 说明：
# - 只负责定时校验/发布“已评审周期结论源”；无源时发布 unavailable envelope，
#   不代表 6T 已给出牛熊判断（SPEC §7.4）。
# - 重复执行会覆盖 unit 文件并重新 daemon-reload / enable --now。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPONENT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PUBLISHER_PATH="${COMPONENT_DIR}/skill/scripts/cycle_assessment_publisher.py"

DEPLOY_USER="luke"
DEPLOY_HOME="${CYCLE_PROVIDER_HOME:-/home/luke}"
PYTHON_BIN="${CYCLE_PROVIDER_PYTHON:-${DEPLOY_HOME}/venv-trading/bin/python}"
ENV_FILE="${CYCLE_PROVIDER_ENV_FILE:-${DEPLOY_HOME}/.v15-trader.env}"
ASSET_CLASSES="${CYCLE_ASSET_CLASSES:-crypto}"

DEFAULT_SOURCE_FILE="${DEPLOY_HOME}/.dreambuddy/cycle-assessment/source/crypto_cycle_source.json"
DEFAULT_OUTPUT_FILE="${DEPLOY_HOME}/dreambuddy/14-V15经典马丁策略/data/cycle_assessment.json"
SOURCE_FILE="${CYCLE_SOURCE_FILE:-${DEFAULT_SOURCE_FILE}}"
OUTPUT_FILE="${CYCLE_OUTPUT_FILE:-${DEFAULT_OUTPUT_FILE}}"

SERVICE_NAME="dreambuddy-cycle-assessment-provider"
SERVICE_PATH="/etc/systemd/system/dreambuddy-cycle-assessment-provider.service"
TIMER_PATH="/etc/systemd/system/dreambuddy-cycle-assessment-provider.timer"
TIMER_CALENDAR="${CYCLE_PROVIDER_CALENDAR:-*-*-* 00:40:00 UTC}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "需要 root 权限写入 /etc/systemd/system；请使用 sudo 运行本脚本。" >&2
  exit 1
fi

if [[ ! -f "${PUBLISHER_PATH}" ]]; then
  echo "发布器脚本不存在：${PUBLISHER_PATH}" >&2
  exit 1
fi
if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "警告：Python 解释器不存在或不可执行：${PYTHON_BIN}" >&2
  echo "可用 CYCLE_PROVIDER_PYTHON=/path/to/python 覆盖。" >&2
fi

SOURCE_DIR="$(dirname "${SOURCE_FILE}")"
OUTPUT_DIR="$(dirname "${OUTPUT_FILE}")"
mkdir -p "${SOURCE_DIR}" "${OUTPUT_DIR}"
chown "${DEPLOY_USER}:${DEPLOY_USER}" "${SOURCE_DIR}" "${OUTPUT_DIR}"

# 静态 Environment 给出安装默认值；可选 EnvironmentFile 中的同名变量
# 会覆盖这些默认值（systemd 语义），因此云端可用 .v15-trader.env 调整路径。
cat > "${SERVICE_PATH}" <<EOF
[Unit]
Description=DreamBuddy cycle assessment provider (6T reviewed source publisher)
After=local-fs.target

[Service]
Type=oneshot
User=luke
Group=luke
WorkingDirectory=${COMPONENT_DIR}
Environment="HOME=${DEPLOY_HOME}"
Environment="CYCLE_SOURCE_FILE=${SOURCE_FILE}"
Environment="CYCLE_OUTPUT_FILE=${OUTPUT_FILE}"
EnvironmentFile=-${ENV_FILE}
ExecStart=${PYTHON_BIN} ${PUBLISHER_PATH} --asset-classes ${ASSET_CLASSES}
TimeoutStartSec=120
EOF

cat > "${TIMER_PATH}" <<EOF
[Unit]
Description=Run DreamBuddy cycle assessment provider daily at 00:40 UTC

[Timer]
OnCalendar=${TIMER_CALENDAR}
Persistent=true
RandomizedDelaySec=3min
Unit=${SERVICE_NAME}.service

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now "${SERVICE_NAME}.timer"

# 安装后立即发布一次：无源/过期/非法时会写出 unavailable envelope，
# 让消费端首次读取即可获得显式状态，而不是因文件缺失走旧兜底。
systemctl start "${SERVICE_NAME}.service" || {
  echo "首次发布失败，请检查：journalctl -u ${SERVICE_NAME}.service -n 100 --no-pager" >&2
  exit 1
}

echo "installed: ${SERVICE_PATH}"
echo "installed: ${TIMER_PATH}"
echo "source:    ${SOURCE_FILE}"
echo "output:    ${OUTPUT_FILE}"
systemctl list-timers "${SERVICE_NAME}.timer" --all --no-pager || true
echo "手动执行：sudo systemctl start ${SERVICE_NAME}.service"
echo "查看日志：journalctl -u ${SERVICE_NAME}.service -n 100 --no-pager"
