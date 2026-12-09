"""旧事件推演与融合推演的一致性校验（尤其议息窗口）。"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / "scripts" / "verify_fusion_consistency.py"


def _load():
    spec = importlib.util.spec_from_file_location("verify_fusion_consistency", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(runtime: Path, name: str, payload: dict) -> None:
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / name).write_text(json.dumps(payload), encoding="utf-8")


def _old(mode: str, buckets: list[str], *, targets: list[dict] | None = None) -> dict:
    return {
        "mode": "live",
        "state": "active",
        "open_block": {"mode": mode, "buckets": buckets, "reason": "pm_expected"},
        "targets": targets or [],
    }


def _fusion(*, direction: str, bucket: str, release_at: str = "2026-12-10T19:00:00+00:00") -> dict:
    return {
        "gate_mode": "live",
        "signals": [
            {
                "signal_id": "ef-1",
                "direction": direction,
                "payload": {
                    "forecast_id": "ef-1",
                    "event_type": "fomc",
                    "bucket": bucket,
                    "phase": "pre",
                    "release_at": release_at,
                },
            }
        ],
    }


def test_consistent_when_old_and_fusion_block_same_direction(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write(runtime, "event_veto_state.json", _old("long", ["crypto_l1l2"]))
    _write(runtime, "event_fusion_state.json", _fusion(direction="long", bucket="crypto_l1l2"))
    _write(runtime, "event_fusion_veto_state.json", {"targets": []})

    report = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    row = report["buckets"][0]
    assert row["bucket"] == "crypto_l1l2"
    assert row["old_blocked"] == ["long"]
    assert row["fusion_signal"] == "long"
    assert row["verdict"] == "consistent"
    assert report["conflict"] is False


def test_conflict_when_directions_oppose(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write(runtime, "event_veto_state.json", _old("short", ["fx"]))
    _write(runtime, "event_fusion_state.json", _fusion(direction="long", bucket="fx"))
    _write(runtime, "event_fusion_veto_state.json", {"targets": []})

    report = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    assert report["buckets"][0]["verdict"] == "conflict"
    assert report["conflict"] is True
    assert report["summary"]["conflict"] == 1


def test_legacy_targets_and_fusion_targets_are_reported(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write(
        runtime,
        "event_veto_state.json",
        _old(
            "none", [], targets=[{"asset_class": "us_index", "direction": "long", "strength": 0.6}]
        ),
    )
    _write(runtime, "event_fusion_state.json", _fusion(direction="long", bucket="us_index"))
    _write(
        runtime,
        "event_fusion_veto_state.json",
        {"targets": [{"asset_class": "us_index", "direction": "long", "strength": 0.52}]},
    )

    report = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    row = report["buckets"][0]
    assert row["old_blocked"] == ["long"]
    assert row["fusion_target"] == "long"
    assert row["verdict"] == "consistent"


def test_flags_fomc_window_within_7_days(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write(runtime, "event_veto_state.json", _old("none", []))
    _write(
        runtime,
        "event_fusion_state.json",
        _fusion(direction="long", bucket="crypto_l1l2", release_at="2026-12-11T19:00:00+00:00"),
    )
    _write(runtime, "event_fusion_veto_state.json", {"targets": []})

    report = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    assert report["fomc_window"]["active"] is True
    assert report["fomc_window"]["days"] == 2


def test_fomc_window_falls_back_to_evidence_release_at(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write(runtime, "event_veto_state.json", _old("none", []))
    signal = _fusion(direction="long", bucket="crypto_l1l2")
    signal["signals"][0]["payload"].pop("release_at")
    signal["signals"][0]["payload"]["event_ids"] = ["ev-fomc"]
    _write(runtime, "event_fusion_state.json", signal)
    _write(runtime, "event_fusion_veto_state.json", {"targets": []})
    _write(
        runtime,
        "event_scenario_evidence.json",
        {
            "evidence": [
                {
                    "event_id": "ev-fomc",
                    "event_type": "fomc",
                    "release_at": "2026-12-10T19:00:00+00:00",
                }
            ]
        },
    )

    report = mod.build(runtime_dir=runtime, as_of=datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc))

    assert report["fomc_window"]["active"] is True
    assert report["fomc_window"]["days"] == 1


def test_main_writes_report_and_returns_zero(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write(runtime, "event_veto_state.json", _old("none", []))
    _write(runtime, "event_fusion_state.json", _fusion(direction="long", bucket="fx"))
    _write(runtime, "event_fusion_veto_state.json", {"targets": []})

    code = mod.main(["--runtime", str(runtime), "--as-of", "2026-12-09T06:00:00+00:00"])

    assert code == 0
    payload = json.loads((runtime / "event_fusion_consistency.json").read_text(encoding="utf-8"))
    assert payload["schema_version"] == "event_fusion_consistency.v1"
    assert payload["buckets"][0]["verdict"] == "fusion_only"
