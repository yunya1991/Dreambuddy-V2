"""T5：walk-forward 挑战者 runner——产物、无泄漏、degraded 不中断、幂等。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import datetime, timedelta, timezone

import pytest
from event_driven import event_case_store as store
from event_driven.challenger_features import build_feature_matrix
from event_driven.forecast_calibration import EVAL_PLAN

SCRIPT_PATH = (
    __import__("pathlib").Path(__file__).resolve().parents[1]
    / "scripts"
    / "build_challenger_walk_forward.py"
)


def _load_script():
    spec = importlib.util.spec_from_file_location("build_challenger_walk_forward", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cases(n=80):
    start = datetime(2005, 1, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(n):
        release = start + timedelta(days=i * 25)
        label = ["up", "down", "neutral"][i % 3]
        car = 0.01 * (i % 5 - 2)
        rows.append(
            {
                "case_id": f"c-{i}",
                "event_id": f"evt-{i}",
                "event_type": "nfp" if i % 2 else "cpi",
                "bucket": "us_index" if i % 3 else "gold",
                "release_at": release.isoformat(),
                "features": {
                    "ma200_dev_pct": 0.001 * i,
                    "vol_20d_pct_rank": (i % 10) / 10,
                    "ret_20d": car,
                },
                "outcome": {
                    "label": label,
                    "car_1d": car / 4,
                    "car_5d": car / 2,
                    "car_20d": car,
                    "car_60d": car * 2,
                },
                "meta": {
                    "as_of": "2026-12-07T00:00:00+00:00",
                    "features_as_of": release.date().isoformat(),
                },
            }
        )
    return rows


def _run(tmp_path, cases, **kwargs):
    cases_path = tmp_path / "cases.jsonl"
    out_path = tmp_path / "challenger_walk_forward.jsonl"
    store.write_cases(cases_path, cases)
    script = _load_script()
    plan = dict(EVAL_PLAN)
    plan["window"] = {"start": "2008-01-01T00:00:00+00:00", "end": "2010-01-01T00:00:00+00:00"}
    stats = script.build(cases_path=cases_path, output_path=out_path, eval_plan=plan, **kwargs)
    return stats, out_path


def _read(out_path):
    return [
        json.loads(line)
        for line in out_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_runner_writes_required_fields(tmp_path):
    stats, out_path = _run(tmp_path, _cases())
    assert stats["predictions"] > 0
    rows = _read(out_path)
    required = {
        "case_id",
        "event_id",
        "event_type",
        "bucket",
        "release_at",
        "as_of",
        "actual_label",
        "predicted_label",
        "direction_prob",
        "quantiles",
        "features",
        "n_training",
        "degraded",
    }
    for row in rows:
        assert required.issubset(row.keys())
        assert row["as_of"] == row["release_at"]
    # 至少一条成功预测（pooled 样本足够）
    assert stats["with_direction"] > 0
    ok = [r for r in rows if r["direction_prob"] is not None]
    assert ok
    assert sum(ok[0]["direction_prob"].values()) == pytest.approx(1.0, abs=1e-6)


def test_no_future_leak_in_training(tmp_path):
    cases = _cases()
    _stats, out_path = _run(tmp_path, cases)
    rows = _read(out_path)
    ok = [r for r in rows if r["direction_prob"] is not None][:3]
    for row in ok:
        release = datetime.fromisoformat(row["release_at"].replace("Z", "+00:00"))
        mat = build_feature_matrix(cases, release)
        train_ids = {m["case_id"] for m in mat["meta"]}
        assert row["case_id"] not in train_ids  # 目标自身不在训练集
        assert all(m["release_at"] < row["release_at"] for m in mat["meta"])


def test_degraded_rows_do_not_abort_run(tmp_path):
    # min_pooled_n 极大 → 全部 low_pooled_n，但 run 不中断
    stats, out_path = _run(tmp_path, _cases(), min_pooled_n=100000)
    assert stats["predictions"] > 0
    assert stats["with_direction"] == 0
    assert stats["degraded_rows"] == stats["predictions"]
    rows = _read(out_path)
    assert all(any(d.startswith("low_pooled_n") for d in r["degraded"]) for r in rows)
    assert all(r["direction_prob"] is None for r in rows)


def test_runner_is_idempotent(tmp_path):
    cases = _cases()
    _s1, out_path = _run(tmp_path, cases, min_pooled_n=100000)  # 用 degraded 快速模式保证速度
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    s2, _ = _run(tmp_path, cases, min_pooled_n=100000)
    assert digest == hashlib.sha256(out_path.read_bytes()).hexdigest()
    lines = out_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == s2["predictions"]
