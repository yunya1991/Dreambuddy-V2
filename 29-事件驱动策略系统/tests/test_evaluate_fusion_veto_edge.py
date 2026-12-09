"""否决边际离线评估：walk-forward 切分与通过条件。"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / "scripts" / "evaluate_fusion_veto_edge.py"
START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def _load():
    spec = importlib.util.spec_from_file_location("evaluate_fusion_veto_edge", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _case(index: int, *, hit: bool, event_type: str = "fomc", bucket: str = "crypto_l1l2") -> dict:
    prediction = {"direction_prob": {"up": 0.8, "down": 0.2, "neutral": 0.0}}
    outcome = {"car_20d": 0.05 if hit else -0.05, "label": "up" if hit else "down"}
    return {
        "case_id": f"c{index}",
        "event_type": event_type,
        "bucket": bucket,
        "phase": "pre",
        "release_at": (START + timedelta(days=index)).isoformat(),
        "prediction": prediction,
        "outcome": outcome,
    }


def _write(path: Path, cases: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in cases) + "\n", encoding="utf-8")


def test_passes_when_blocked_side_loses_consistently(tmp_path):
    mod = _load()
    cases = [_case(i, hit=(i % 10 < 3)) for i in range(100)]
    cases += [_case(100 + i, hit=False) for i in range(40)]
    path = tmp_path / "cases.jsonl"
    _write(path, cases)

    report = mod.build(cases_path=path)

    assert report["groups_scored"] == 1
    assert report["veto"]["n"] == 42
    assert report["veto"]["precision"] == 1.0
    assert report["veto"]["mean_blocked_pnl"] > 0
    assert report["passed"] is True


def test_fails_when_veto_samples_insufficient(tmp_path):
    mod = _load()
    cases = [_case(i, hit=(i % 10 < 3)) for i in range(60)]
    cases += [_case(60 + i, hit=False) for i in range(20)]
    path = tmp_path / "cases.jsonl"
    _write(path, cases)

    report = mod.build(cases_path=path)

    assert report["veto"]["n"] == 24
    assert report["passed"] is False


def test_no_veto_when_hit_rate_above_half(tmp_path):
    mod = _load()
    cases = [_case(i, hit=(i % 10 < 7)) for i in range(100)]
    cases += [_case(100 + i, hit=False) for i in range(40)]
    path = tmp_path / "cases.jsonl"
    _write(path, cases)

    report = mod.build(cases_path=path)

    assert report["veto"]["n"] == 0
    assert report["passed"] is False
