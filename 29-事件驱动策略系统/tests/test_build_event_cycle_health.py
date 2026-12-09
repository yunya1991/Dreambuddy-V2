"""事件周期健康：节点级状态、异常规则与不阻断 nightly 的退出码。"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / "scripts" / "build_event_cycle_health.py"


def _load():
    spec = importlib.util.spec_from_file_location("build_event_cycle_health", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _nightly(runtime: Path, *, failed: str | None = None) -> None:
    steps = [
        {"name": name, "exit_code": 1 if name == failed else 0, "stdout": "", "stderr": ""}
        for name in ("event_results", "cases", "outcomes", "history", "cycle_health")
    ]
    payload = {"ok": failed is None, "as_of": "2026-12-09T05:40:00+00:00", "steps": steps}
    if failed:
        payload["failed_step"] = failed
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "event_cycle_nightly_last_run.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )


def _audits(runtime: Path, rows: list[dict]) -> None:
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "event_fusion_gate_audit.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
    )


def _history(runtime: Path, day: str, rows: list[dict]) -> None:
    target = runtime / "event_history"
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{day[:7]}.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
    )


def _case(case_id: str, label: str | None = "up") -> dict:
    return {
        "case_id": case_id,
        "event_type": "fomc",
        "release_at": "2026-11-20T19:00:00+00:00",
        "bucket": "crypto_l1l2",
        "outcome": {"car_20d": 0.04 if label else None, "label": label},
    }


def _write_cases(runtime: Path, cases: list[dict]) -> None:
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "event_cases.jsonl").write_text(
        "\n".join(json.dumps(case) for case in cases) + "\n", encoding="utf-8"
    )


def test_health_ok_when_nightly_succeeded_and_artifacts_complete(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _nightly(runtime)
    (runtime / "history" / "2026-12-09").mkdir(parents=True)
    _audits(
        runtime,
        [
            {
                "as_of": "2026-12-09T05:40:00+00:00",
                "counts": {"signals": 1, "projected": 1},
                "rejections": [],
                "targets": [{"forecast_id": "c1", "direction": "long"}],
            }
        ],
    )
    (runtime / "event_scenario_evidence.json").write_text(
        json.dumps({"evidence": [{"event_id": "c1"}]}), encoding="utf-8"
    )
    _write_cases(runtime, [_case("c1")])
    _history(runtime, "2026-12-09", [{"event_id": "c1", "as_of_date": "2026-12-09"}])

    health = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    assert health["ok"] is True
    assert health["anomalies"] == []
    assert health["counts"]["archived_days"] == 1
    assert health["counts"]["matured_cases"] == 1
    assert all(node["status"] == "ok" for node in health["nodes"])


def test_health_flags_failed_step_and_missing_archive(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _nightly(runtime, failed="outcomes")

    health = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    assert health["ok"] is False
    codes = {row["code"] for row in health["anomalies"]}
    assert "failed_step" in codes
    assert "archive_missing_today" in codes
    failed = [node for node in health["nodes"] if node["name"] == "outcomes"][0]
    assert failed["status"] == "failed"


def test_health_flags_stuck_projection_and_targets_without_evidence(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _nightly(runtime, failed=None)
    (runtime / "history" / "2026-12-09").mkdir(parents=True)
    rows = []
    for day in ("2026-12-07", "2026-12-08", "2026-12-09"):
        rows.append(
            {
                "as_of": f"{day}T05:40:00+00:00",
                "counts": {"signals": 6, "projected": 0},
                "rejections": [{"forecast_id": f"f-{day}", "reason": "gate_score_missing"}],
                "targets": [],
            }
        )
    _audits(runtime, rows)
    (runtime / "event_scenario_evidence.json").write_text(
        json.dumps({"evidence": []}), encoding="utf-8"
    )
    _write_cases(runtime, [_case("c1")])
    _history(runtime, "2026-12-09", [{"event_id": "c1", "as_of_date": "2026-12-09"}])

    health = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    codes = {row["code"] for row in health["anomalies"]}
    assert "projection_stuck_zero" in codes
    assert "targets_without_evidence" in codes


def test_health_flags_stale_nightly_report(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "event_cycle_nightly_last_run.json").write_text(
        json.dumps(
            {
                "ok": True,
                "as_of": "2026-12-06T05:40:00+00:00",
                "steps": [{"name": "cases", "exit_code": 0}],
            }
        ),
        encoding="utf-8",
    )
    (runtime / "history" / "2026-12-09").mkdir(parents=True)

    health = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    assert [row["code"] for row in health["anomalies"]] == ["nightly_stale"]


def test_health_flags_history_gap_for_matured_cases(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _nightly(runtime)
    (runtime / "history" / "2026-12-09").mkdir(parents=True)
    _audits(
        runtime,
        [
            {
                "as_of": "2026-12-09T05:40:00+00:00",
                "counts": {"signals": 0, "projected": 0},
                "rejections": [],
                "targets": [],
            }
        ],
    )
    (runtime / "event_scenario_evidence.json").write_text(
        json.dumps({"evidence": []}), encoding="utf-8"
    )
    _write_cases(runtime, [_case("c1"), _case("c2")])
    _history(runtime, "2026-12-09", [{"event_id": "c1", "as_of_date": "2026-12-09"}])

    health = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    gap = [row for row in health["anomalies"] if row["code"] == "history_gap"]
    assert gap and gap[0]["count"] == 1


def test_main_returns_zero_even_with_anomalies(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _nightly(runtime, failed="cases")

    code = mod.main(["--runtime", str(runtime), "--as-of", "2026-12-09T06:00:00+00:00"])

    assert code == 0
    payload = json.loads((runtime / "event_cycle_health.json").read_text(encoding="utf-8"))
    assert payload["ok"] is False


def _quiet_runtime(runtime: Path) -> None:
    """构造除目标异常外无其它告警的基线。"""
    _nightly(runtime)
    (runtime / "history" / "2026-12-09").mkdir(parents=True)
    _audits(
        runtime,
        [
            {
                "as_of": "2026-12-09T05:40:00+00:00",
                "counts": {"signals": 0, "projected": 0},
                "rejections": [],
                "targets": [],
            }
        ],
    )
    (runtime / "event_scenario_evidence.json").write_text(
        json.dumps({"evidence": []}), encoding="utf-8"
    )


def test_health_flags_regulator_failopen_ratio_high(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _quiet_runtime(runtime)
    rows = [
        {
            "ts": f"2026-12-09T0{i}:00:00+00:00",
            "bucket": "fx",
            "degraded": True,
            "reason": "analog_none",
            "multiplier": 1.0,
        }
        for i in range(9)
    ]
    rows.append(
        {
            "ts": "2026-12-09T10:00:00+00:00",
            "bucket": "fx",
            "degraded": False,
            "reason": "ok",
            "multiplier": 0.8,
        }
    )
    (runtime / "history_regulator_log.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )

    health = mod.build(
        runtime_dir=runtime, as_of=datetime(2026, 12, 9, 10, 30, tzinfo=timezone.utc)
    )

    codes = {row["code"] for row in health["anomalies"]}
    assert "history_regulator_failopen_ratio_high" in codes
    assert health["counts"]["history_regulator_failopen"] == 9


def test_health_flags_regulator_no_data_when_enabled(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _quiet_runtime(runtime)
    (runtime / "event_veto_state.json").write_text(
        json.dumps({"components": {"history_regulator": {"enabled": True}}}),
        encoding="utf-8",
    )

    health = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    assert "history_regulator_no_data" in {row["code"] for row in health["anomalies"]}


def test_health_no_regulator_no_data_when_disabled(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _quiet_runtime(runtime)
    (runtime / "event_veto_state.json").write_text(json.dumps({"components": {}}), encoding="utf-8")

    health = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    assert "history_regulator_no_data" not in {row["code"] for row in health["anomalies"]}
