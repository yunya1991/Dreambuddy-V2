"""artifact_metrics：severity 标签透传 + chain_events 决策流新鲜度（替代 submit 审计判沉默）。"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from exporter.business_metrics_exporter import Collector  # noqa: E402


def _cfg(tmp_path: Path, *items: dict) -> Path:
    path = tmp_path / "monitoring.yaml"
    # JSON 是 YAML 子集，避免测试里拼 YAML 缩进
    path.write_text(json.dumps({"artifacts": list(items)}), encoding="utf-8")
    return path


def test_artifact_metric_carries_severity(tmp_path: Path) -> None:
    art = tmp_path / "x/state.json"
    art.parent.mkdir(parents=True)
    art.write_text("{}", encoding="utf-8")
    cfg = _cfg(
        tmp_path,
        {"name": "demo", "path": "x/state.json", "ttl_seconds": 60, "severity": "P2"},
    )

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").artifact_metrics())

    assert 'dreambuddy_artifact_present{artifact="demo",severity="P2"} 1' in text
    assert 'dreambuddy_artifact_ttl_seconds{artifact="demo",severity="P2"} 60.0' in text


def test_decision_flow_age_follows_latest_chain_event(tmp_path: Path) -> None:
    runtime = tmp_path / "23-四层闭环自进化交易架构/runtime"
    runtime.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    fresh = (now - timedelta(seconds=120)).isoformat()
    stale = (now - timedelta(hours=20)).isoformat()
    rows = [
        {"node": "pipeline.decision", "ts": stale, "status": "skip", "data": {"action": "WAIT"}},
        {"node": "pipeline.path_discovery", "ts": stale, "status": "pass"},
        {"node": "pipeline.decision", "ts": fresh, "status": "pass", "data": {"action": "WAIT"}},
    ]
    (runtime / "chain_events-20261125.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    cfg = _cfg(
        tmp_path,
        {
            "name": "decision_flow_23",
            "path": "23-四层闭环自进化交易架构/runtime/chain_events-*.jsonl",
            "chain_event_node": "pipeline.decision",
            "ttl_seconds": 1800,
            "severity": "P1",
        },
    )

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").artifact_metrics())

    assert 'dreambuddy_artifact_present{artifact="decision_flow_23",severity="P1"} 1' in text
    age = float(
        next(
            line.split()[1]
            for line in text.splitlines()
            if line.startswith("dreambuddy_artifact_age_seconds")
        )
    )
    assert 60 < age < 300, f"应取最新决策 ts（≈120s），实际 {age}"


def test_decision_flow_missing_when_no_event(tmp_path: Path) -> None:
    cfg = _cfg(
        tmp_path,
        {
            "name": "decision_flow_23",
            "path": "23-四层闭环自进化交易架构/runtime/chain_events-*.jsonl",
            "chain_event_node": "pipeline.decision",
            "ttl_seconds": 1800,
            "severity": "P1",
        },
    )

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").artifact_metrics())

    assert 'dreambuddy_artifact_present{artifact="decision_flow_23",severity="P1"} 0' in text


def test_jsonl_artifact_age_uses_last_line_ts_not_mtime(tmp_path: Path) -> None:
    """JSONL 多行文件应取最后一行的 timestamp_field，而非 mtime。

    回归 2026-12-05 误报：旧实现 json.loads(整个文件) 对 JSONL 多行抛 ValueError，
    被 except 吞掉后 age 恒回退 mtime。这里把 mtime 篡改为当前时刻，若 bug 未修 age≈0；
    修复后应取最后一行 ts（≈60s）。
    """
    runtime = tmp_path / "29-事件驱动策略系统/runtime"
    runtime.mkdir(parents=True)
    closes = runtime / "event_gate_closes.jsonl"
    now = datetime.now(timezone.utc)
    rows = [
        {"ts": (now - timedelta(hours=10)).isoformat(), "symbol": "ETH-USDT-SWAP"},
        {"ts": (now - timedelta(seconds=60)).isoformat(), "symbol": "BTC-USDT-SWAP"},
    ]
    closes.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    os.utime(closes, None)  # 篡改 mtime 为当前：未修复则 age≈0
    cfg = _cfg(
        tmp_path,
        {
            "name": "event_gate_closes",
            "path": "29-事件驱动策略系统/runtime/event_gate_closes.jsonl",
            "timestamp_field": "ts",
            "ttl_seconds": 604800,
            "severity": "P2",
        },
    )

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").artifact_metrics())
    age = float(
        next(
            line.split()[1]
            for line in text.splitlines()
            if line.startswith("dreambuddy_artifact_age_seconds")
        )
    )
    assert 30 < age < 120, f"应取 JSONL 最后一行 ts（≈60s），实际 {age}"


def test_single_json_artifact_age_uses_timestamp_field(tmp_path: Path) -> None:
    """单 JSON 对象文件仍按整体解析取 timestamp_field（无回归）。"""
    art = tmp_path / "cycle_state.json"
    now = datetime.now(timezone.utc)
    art.write_text(
        json.dumps({"generated_at": (now - timedelta(seconds=90)).isoformat()}),
        encoding="utf-8",
    )
    cfg = _cfg(
        tmp_path,
        {
            "name": "cycle",
            "path": "cycle_state.json",
            "timestamp_field": "generated_at",
            "ttl_seconds": 60,
        },
    )

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").artifact_metrics())
    age = float(
        next(
            line.split()[1]
            for line in text.splitlines()
            if line.startswith("dreambuddy_artifact_age_seconds")
        )
    )
    assert 60 < age < 150, f"单 JSON 应取 generated_at（≈90s），实际 {age}"
