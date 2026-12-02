"""监控配置：29 事件源相关产物、job 与告警规则已接线。"""

from __future__ import annotations

from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent.parent


def test_artifacts_and_job_registered():
    cfg = yaml.safe_load((BASE / "config/monitoring.yaml").read_text(encoding="utf-8"))
    names = {item["name"] for item in cfg.get("artifacts", [])}
    assert {"event_signal_state", "event_source_switch", "event_source_compare"} <= names
    assert "event_source_switch_status" in names
    jobs = {item["name"] for item in cfg.get("jobs", [])}
    assert "event_source_autoswitch" in jobs


def test_alert_rules_use_new_metrics():
    path = BASE / "deploy/prometheus/rules/dreambuddy-monitoring.yml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    alerts: dict[str, str] = {}
    for group in doc.get("groups", []):
        for rule in group.get("rules", []):
            if "alert" in rule:
                alerts[rule["alert"]] = str(rule.get("expr") or "")

    assert "bus_min_sources" in alerts["BusSourceMissing"]
    assert "bus_critical_source_missing" in alerts["BusCriticalSourceMissing"]
    assert "event_source_status_age_seconds" in alerts["EventSignalStateStale"]
    assert "event_source_would_rollback" in alerts["EventSourceWouldRollback"]
