"""多特征分数模型：时间外回测与通过条件。"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / "scripts" / "train_fusion_gate_score.py"
START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def _load():
    spec = importlib.util.spec_from_file_location("train_fusion_gate_score", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _case(index: int, *, wrong: bool) -> dict:
    return {
        "case_id": f"c{index}",
        "event_type": "fomc",
        "bucket": "crypto_l1l2",
        "phase": "pre",
        "release_at": (START + timedelta(days=index)).isoformat(),
        "pm_implied_bps": 30.0 if wrong else -30.0,
        "prediction": {"direction_prob": {"up": 0.8, "down": 0.2, "neutral": 0.0}},
        "outcome": {"car_20d": -0.05 if wrong else 0.05, "label": "down" if wrong else "up"},
    }


def _write(path: Path, cases: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in cases) + "\n", encoding="utf-8")


def test_model_can_pass_when_feature_separates_wrong_direction(tmp_path):
    mod = _load()
    cases = [_case(i, wrong=(i % 2 == 0)) for i in range(100)]
    cases += [_case(100 + i, wrong=True) for i in range(40)]
    path = tmp_path / "cases.jsonl"
    _write(path, cases)

    report = mod.build(cases_path=path)

    assert report["passed"] is True
    assert report["best"]["precision"] >= 0.55
    assert report["best"]["n"] >= 30


def test_returns_not_passed_when_samples_insufficient(tmp_path):
    mod = _load()
    cases = [_case(i, wrong=True) for i in range(1)]
    path = tmp_path / "cases.jsonl"
    _write(path, cases)

    report = mod.build(cases_path=path)

    assert report["passed"] is False
    assert report["reason"] == "insufficient_samples"
