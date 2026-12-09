"""test_history_regulator_integration — §5.8 集成层（DirectionStrength / runner / provider / health）。

TDD: RED → GREEN
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from event_driven.direction_strength import DirectionStrength
from event_driven.history_regulator_source import build_history_index, make_history_provider
from event_driven.news_event_source import NewsTarget, NewsTrack

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _analog(hit_rate=0.9, n_eff=12.0, distance=0.05, baseline="analog", degraded=None):
    return {
        "availability": "ok",
        "baseline": baseline,
        "hit_rate": hit_rate,
        "n_eff": n_eff,
        "degraded": degraded or [],
        "neighbors": [{"distance": distance, "time_weight": 1.0}],
    }


def _track(strength=0.6, event_type="fomc") -> NewsTrack:
    target = NewsTarget(
        asset_class="crypto_l1l2",
        direction="long",
        strength=strength,
        score=1.0,
        heat=1.0,
        event_ids=("e1",),
    )
    return NewsTrack(
        targets={"crypto_l1l2": target},
        event_meta={"e1": {"event_type": event_type}},
    )


# ──────────────────────────────────────────── DirectionStrength


def test_strength_unchanged_without_provider():
    ds = DirectionStrength()
    track = _track()
    ev = ds.evaluate(track.targets, now=NOW)
    base = ev.all_classes[0].strength
    assert base == 0.6
    assert ev.all_classes[0].history_multiplier == 1.0


def test_strength_boosted_by_strong_history():
    ds = DirectionStrength(history_provider=lambda bucket, etype: _analog(hit_rate=0.95))
    ev = ds.evaluate(_track().targets, now=NOW, history_event_types={"crypto_l1l2": "fomc"})
    cls = ev.all_classes[0]
    assert cls.strength > 0.6
    assert cls.history_multiplier > 1.0
    assert cls.history_regulator is not None


def test_strength_reduced_by_weak_history():
    ds = DirectionStrength(history_provider=lambda bucket, etype: _analog(hit_rate=0.05))
    ev = ds.evaluate(_track().targets, now=NOW, history_event_types={"crypto_l1l2": "fomc"})
    cls = ev.all_classes[0]
    assert cls.strength < 0.6
    assert cls.history_multiplier < 1.0


def test_strength_fail_open_when_provider_raises():
    def boom(bucket, etype):
        raise RuntimeError("provider down")

    ds = DirectionStrength(history_provider=boom)
    ev = ds.evaluate(_track().targets, now=NOW, history_event_types={"crypto_l1l2": "fomc"})
    assert ev.all_classes[0].strength == 0.6
    assert ev.all_classes[0].history_multiplier == 1.0


def test_all_classes_exposed_for_audit():
    ds = DirectionStrength(history_provider=lambda b, e: _analog())
    ev = ds.evaluate(_track().targets, now=NOW, history_event_types={"crypto_l1l2": "fomc"})
    assert len(ev.all_classes) == 1
    assert ev.all_classes[0].asset_class == "crypto_l1l2"


# ──────────────────────────────────────────── history_regulator_source


def test_index_and_provider_exact_match():
    payload = {
        "forecasts": [
            {"target": {"event_type": "fomc", "bucket": "crypto_l1l2"}, "analog": _analog()},
            {
                "target": {"event_type": "cpi", "bucket": "us_index"},
                "analog": _analog(hit_rate=0.2),
            },
        ]
    }
    index = build_history_index(payload)
    provider = make_history_provider(index)
    assert provider("crypto_l1l2", "fomc") is not None
    assert provider("crypto_l1l2", "cpi") is None  # 未命中 → FAIL-OPEN


def test_provider_alias_maps_event_type():
    payload = {
        "forecasts": [
            {"target": {"event_type": "fomc", "bucket": "crypto_l1l2"}, "analog": _analog()},
        ]
    }
    provider = make_history_provider(
        build_history_index(payload), alias={"monetary_policy": "fomc"}
    )
    assert provider("crypto_l1l2", "monetary_policy") is not None


# ──────────────────────────────────────────── EventGateRunner wiring


def _runner(tmp_path: Path, provider):
    from event_driven.event_gate_runner import EventGateRunner

    return EventGateRunner(
        state_path=tmp_path / "event_veto_state.json",
        audit_path=tmp_path / "event_gate_audit.jsonl",
        history_provider=provider,
        history_log_path=tmp_path / "history_regulator_log.jsonl",
    )


def test_runner_writes_component_and_case_log(tmp_path: Path):
    runner = _runner(tmp_path, lambda b, e: _analog(hit_rate=0.95))
    state = runner.update(_track(), now=NOW)
    assert "history_regulator" in state["components"]
    comp = state["components"]["history_regulator"]
    assert comp["enabled"] is True
    assert comp["by_bucket"]["crypto_l1l2"]["multiplier"] > 1.0
    log = (tmp_path / "history_regulator_log.jsonl").read_text().strip().splitlines()
    assert len(log) == 1
    row = json.loads(log[0])
    assert row["bucket"] == "crypto_l1l2"
    assert row["audit_id"] == state["audit_id"]


def test_runner_no_component_without_provider(tmp_path: Path):
    runner = _runner(tmp_path, None)
    state = runner.update(_track(), now=NOW)
    assert "history_regulator" not in state["components"]
    assert not (tmp_path / "history_regulator_log.jsonl").exists()


# ──────────────────────────────────────────── health monitoring


def test_health_flags_all_degraded_regulator(tmp_path: Path):
    import importlib.util

    base = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "build_event_cycle_health", base / "scripts" / "build_event_cycle_health.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(mod)

    runtime = tmp_path
    (runtime / "history").mkdir()
    (runtime / "history" / "2026-12-09").mkdir()
    (runtime / "event_cases.jsonl").write_text("")
    log_rows = [
        {
            "ts": NOW.isoformat(),
            "audit_id": f"A{i}",
            "bucket": "crypto_l1l2",
            "degraded": True,
            "multiplier": 1.0,
        }
        for i in range(25)
    ]
    (runtime / "history_regulator_log.jsonl").write_text(
        "\n".join(json.dumps(r) for r in log_rows) + "\n"
    )
    health = mod.build(runtime_dir=runtime, as_of=NOW, out_path=runtime / "health.json")
    codes = {row["code"] for row in health["anomalies"]}
    assert "history_regulator_all_degraded" in codes
    assert "history_regulator_multiplier_stuck" in codes


def test_report_summarizes_ledger(tmp_path: Path):
    import importlib.util

    base = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "build_history_regulator_report", base / "scripts" / "build_history_regulator_report.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(mod)

    rows = [
        {
            "ts": NOW.isoformat(),
            "event_type": "fomc",
            "bucket": "crypto_l1l2",
            "direction": "long",
            "base_strength": 0.6,
            "multiplier": 1.3,
            "adjusted_strength": 0.78,
            "degraded": False,
            "reason": "ok",
        },
        {
            "ts": NOW.isoformat(),
            "event_type": "cpi",
            "bucket": "us_index",
            "direction": "short",
            "base_strength": 0.4,
            "multiplier": 1.0,
            "adjusted_strength": 0.4,
            "degraded": True,
            "reason": "analog_none",
        },
    ]
    (tmp_path / "history_regulator_log.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n"
    )
    (tmp_path / "event_cases.jsonl").write_text("")
    report = mod.build(runtime_dir=tmp_path, as_of=NOW)
    assert report["counts"]["applications"] == 2
    assert report["counts"]["pairs"] == 2
    assert report["bucket_summary"]["crypto_l1l2"]["boosted"] == 1
    assert Path(report["md_path"]).is_file()
    assert "crypto_l1l2" in Path(report["md_path"]).read_text()
