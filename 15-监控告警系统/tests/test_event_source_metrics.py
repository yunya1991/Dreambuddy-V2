"""event_source_metrics / bus link metrics：事件源切换与总线告警真名指标。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from exporter.business_metrics_exporter import Collector  # noqa: E402


def _collector(tmp_path: Path, *, mode: str = "event29") -> Collector:
    switch_dir = tmp_path / "29-事件驱动策略系统/runtime"
    switch_dir.mkdir(parents=True)
    (switch_dir / "event_source_switch.json").write_text(
        json.dumps({"mode": mode}), encoding="utf-8"
    )

    status_dir = tmp_path / "50-NN主矛盾评估器/runtime"
    status_dir.mkdir(parents=True)
    now = datetime.now(timezone.utc).isoformat()
    (status_dir / "event_source_switch_status.json").write_text(
        json.dumps(
            {
                "ts": now,
                "eligible": True,
                "would_rollback": False,
                "current_mode": mode,
                "coverage": 0.95,
                "presence": 0.85,
                "direction": 0.9,
                "p1": {
                    "samples": 60,
                    "admitted": 60,
                    "admission_rate": 1.0,
                    "would_reverse": 0,
                    "direction_mismatch": 0,
                },
            }
        ),
        encoding="utf-8",
    )
    (status_dir / "event_source_compare.jsonl").write_text(json.dumps({"ts": now}) + "\n")

    bus_dir = tmp_path / "42-神经网络交易协调层/runtime"
    bus_dir.mkdir(parents=True)
    bus = {
        "signal_count": 2,
        "rejected_count": 0,
        "sources": [
            {"name": "40-cycle"},
            {"name": "11-bcrm-tactical"},
            {"name": "strategic_extension"},
        ],
        "signals": [{"source": "29-event"}, {"source": "11-bcrm-tactical"}],
    }
    (bus_dir / "bus_state.json").write_text(json.dumps(bus), encoding="utf-8")
    (bus_dir / "metrics.json").write_text(json.dumps({"signal_count": 2}), encoding="utf-8")

    cfg = tmp_path / "monitoring.yaml"
    cfg.write_text(
        yaml.safe_dump(
            {
                "artifacts": [],
                "link": {
                    "bus_min_active_sources": 6,
                    "bus_critical_sources": [
                        "40-cycle",
                        "43-strategic",
                        "11-bcrm-tactical",
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    return Collector(tmp_path, cfg, BASE / "config/domains.yaml")


def test_event_source_metrics(tmp_path: Path) -> None:
    text = "\n".join(_collector(tmp_path).event_source_metrics())
    assert 'dreambuddy_event_source_switch_mode{mode="event29"} 1.0' in text
    assert 'dreambuddy_event_source_switch_mode{mode="legacy"} 0.0' in text
    assert "dreambuddy_event_source_switch_present 1.0" in text
    assert "dreambuddy_event_source_eligible 1.0" in text
    assert "dreambuddy_event_source_would_rollback 0.0" in text
    assert "dreambuddy_event_source_coverage 0.95" in text
    assert "dreambuddy_event_source_admission_rate 1.0" in text
    assert "dreambuddy_event_source_compare_age_seconds" in text


def test_bus_link_metrics_event29_mode_aware(tmp_path: Path) -> None:
    collector = _collector(tmp_path, mode="event29")
    bus = json.loads((tmp_path / "42-神经网络交易协调层/runtime/bus_state.json").read_text())
    text = "\n".join(collector._bus_link_metrics(bus, bus["sources"], int(bus["signal_count"])))
    # event29：最少源 6-1=5；29-event 纳入关键源并可观测
    assert "dreambuddy_bus_min_sources 5.0" in text
    assert "dreambuddy_bus_active_sources 4.0" in text
    assert 'dreambuddy_bus_source_present{source="29-event"} 1.0' in text
    assert 'dreambuddy_bus_critical_source_missing{source="40-cycle"} 0.0' in text
    # 旧别名 strategic_extension 归一为 43-strategic → 不误报关键源缺失
    assert 'dreambuddy_bus_source_present{source="43-strategic"} 1.0' in text
    assert 'dreambuddy_bus_critical_source_missing{source="43-strategic"} 0.0' in text
    assert "dreambuddy_bus_metrics_mismatch 0.0" in text


def test_bus_link_metrics_legacy_does_not_require_29(tmp_path: Path) -> None:
    collector = _collector(tmp_path, mode="legacy")
    bus = json.loads((tmp_path / "42-神经网络交易协调层/runtime/bus_state.json").read_text())
    text = "\n".join(collector._bus_link_metrics(bus, bus["sources"], int(bus["signal_count"])))
    assert "dreambuddy_bus_min_sources 6.0" in text
    assert 'dreambuddy_bus_critical_source_missing{source="29-event"}' not in text
