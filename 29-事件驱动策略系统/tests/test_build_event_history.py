"""事件历史台账：append-only 月度文件、幂等、成熟迁移与门禁上下文。"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / "scripts" / "build_event_history.py"


def _load():
    spec = importlib.util.spec_from_file_location("build_event_history", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _case(
    case_id: str,
    *,
    event_type: str = "fomc",
    release_at: str = "2026-11-20T19:00:00+00:00",
    bucket: str = "crypto_l1l2",
    car_20d: float | None = None,
    label: str | None = None,
    pm_implied_bps: float | None = 12.5,
) -> dict:
    return {
        "case_id": case_id,
        "event_type": event_type,
        "event_subtype": None,
        "release_at": release_at,
        "available_at": release_at,
        "phase": "post",
        "bucket": bucket,
        "consensus": 0.2,
        "actual": 0.3,
        "surprise": 0.1,
        "pm_implied_bps": pm_implied_bps,
        "prediction": None,
        "outcome": (
            None
            if car_20d is None and label is None
            else {
                "car_1d": 0.01,
                "car_5d": 0.02,
                "car_20d": car_20d,
                "car_60d": None,
                "label": label,
            }
        ),
        "meta": {"source": "29.event_case"},
    }


def _write_cases(runtime: Path, cases: list[dict]) -> None:
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "event_cases.jsonl").write_text(
        "\n".join(json.dumps(case) for case in cases) + "\n", encoding="utf-8"
    )


def _rows(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def test_backfill_writes_monthly_ledger_with_matured_status(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write_cases(
        runtime,
        [
            _case("c1", car_20d=0.04, label="up"),
            _case("c2", release_at="2026-11-21T19:00:00+00:00", car_20d=None, label=None),
        ],
    )

    stats = mod.build(runtime_dir=runtime, source="backfill")

    assert stats["events"] == 2
    path = runtime / "event_history" / "2026-11.jsonl"
    rows = {row["event_id"]: row for row in _rows(path)}
    assert rows["c1"]["status"] == "matured"
    assert rows["c1"]["outcome"]["car_20d"] == 0.04
    assert rows["c1"]["as_of_date"] == "2026-11-20"
    assert rows["c1"]["source"] == "backfill"
    assert rows["c2"]["status"] == "pending"
    assert rows["c1"]["pm"]["implied_bps"] == 12.5
    assert rows["c1"]["pm"]["quality"] == "ok"


def test_backfill_is_idempotent_and_never_downgrades_matured(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write_cases(runtime, [_case("c1", car_20d=0.04, label="up")])

    mod.build(runtime_dir=runtime, source="backfill")
    mod.build(runtime_dir=runtime, source="backfill")

    rows = _rows(runtime / "event_history" / "2026-11.jsonl")
    assert len(rows) == 1

    # 同 key 再次写入 pending（案例结果被清空）不得把 matured 降级
    _write_cases(runtime, [_case("c1", car_20d=None, label=None)])
    mod.build(runtime_dir=runtime, source="backfill")
    rows = _rows(runtime / "event_history" / "2026-11.jsonl")
    assert len(rows) == 1
    assert rows[0]["status"] == "matured"
    assert rows[0]["outcome"]["label"] == "up"


def test_nightly_appends_new_observation_rows(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write_cases(runtime, [_case("c1", car_20d=0.04, label="up")])

    mod.build(runtime_dir=runtime, source="backfill")
    mod.build(
        runtime_dir=runtime,
        source="nightly",
        as_of=datetime(2026, 11, 25, 5, 40, tzinfo=timezone.utc),
    )

    rows = _rows(runtime / "event_history" / "2026-11.jsonl")
    assert len(rows) == 2
    assert {row["as_of_date"] for row in rows} == {"2026-11-20", "2026-11-25"}
    assert all(row["event_id"] == "c1" for row in rows)


def test_rows_attach_fusion_and_gate_context(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write_cases(runtime, [_case("c1", car_20d=0.04, label="up")])
    (runtime / "event_fusion_state.json").write_text(
        json.dumps(
            {
                "signals": [
                    {
                        "signal_id": "ef_1",
                        "direction": "long",
                        "confidence": 0.81,
                        "payload": {
                            "forecast_id": "ef_1",
                            "event_ids": ["c1"],
                            "bucket": "crypto_l1l2",
                            "phase": "pre",
                            "direction_prob": {"up": 0.81, "down": 0.19, "neutral": 0.0},
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (runtime / "event_veto_state.json").write_text(
        json.dumps({"targets": [{"event_ids": ["c1"], "direction": "long", "strength": 0.7}]}),
        encoding="utf-8",
    )

    mod.build(runtime_dir=runtime, source="backfill")

    row = _rows(runtime / "event_history" / "2026-11.jsonl")[0]
    assert row["phase"] == "pre"
    assert row["fusion"]["direction"] == "long"
    assert row["fusion"]["confidence"] == 0.81
    assert row["gate"]["legacy_targets"] == [{"direction": "long", "strength": 0.7}]
    assert row["gate"]["reason"] == "legacy_target"


def test_nightly_skips_events_outside_lookback_window(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write_cases(
        runtime,
        [
            _case("old", release_at="2026-01-05T19:00:00+00:00", car_20d=0.04, label="up"),
            _case("fresh", release_at="2026-11-20T19:00:00+00:00", car_20d=None, label=None),
        ],
    )

    stats = mod.build(
        runtime_dir=runtime,
        source="nightly",
        as_of=datetime(2026, 12, 9, 5, 40, tzinfo=timezone.utc),
    )

    assert stats["added"] == 1
    rows = _rows(runtime / "event_history" / "2026-12.jsonl")
    assert [row["event_id"] for row in rows] == ["fresh"]


def test_main_prints_summary_and_writes_ledger(tmp_path):
    mod = _load()
    runtime = tmp_path / "runtime"
    _write_cases(runtime, [_case("c1", car_20d=0.04, label="up")])

    code = mod.main(["--runtime", str(runtime), "--source", "backfill"])

    assert code == 0
    assert (runtime / "event_history" / "2026-11.jsonl").is_file()
