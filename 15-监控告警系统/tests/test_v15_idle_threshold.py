"""V15 监控空闲阈值（P2）：心跳容忍必须与 1h 轮询口径一致。

V15 每 3600s 一轮（state.last_poll 每轮刷新），2 轮 + 10 分钟余量 = 130 分钟。
旧的 240 分钟要等 4 个周期才告警，卡死的进程会静默 4 小时。
"""

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
# 理由：15 域测试约定按目录导入 adapters（与 tests/test_artifact_metrics.py 一致）
sys.path.insert(0, str(BASE))  # noqa: guard-sys-path

from adapters import V15Adapter  # noqa: E402


def test_v15_monitor_config_idle_threshold():
    cfg = json.loads((BASE / "config" / "monitor_config.json").read_text(encoding="utf-8"))
    assert cfg["systems"]["v15"]["max_idle_minutes"] <= 130


def test_v15_adapter_default_matches_poll_interval():
    adapter = V15Adapter("v15", {"base_dir": str(BASE.parent / "14-V15经典马丁策略")})
    assert adapter.max_idle_minutes <= 130
