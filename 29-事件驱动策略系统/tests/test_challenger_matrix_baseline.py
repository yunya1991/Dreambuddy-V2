"""T1 RED：matrix baseline 历史频率方向概率——解锁准入门。

断言：
- 有历史标签 → 返回归一化 up/down/neutral 频率（和=1）。
- 历史为空 / 无有效标签 → None（保持 matrix_baseline_missing，不兜底）。
- 未来样本（release_at >= target）被排除，不进入频率。
- walk_forward 在有历史时 brier_improvement 非 None；无历史标签时仍 matrix_baseline_missing。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.forecast_calibration import (
    EVAL_PLAN,
    matrix_baseline_direction_prob,
    summarize_prediction_group,
    walk_forward_predictions,
)

UTC = timezone.utc


def _hist(label: str, days_ago: int, *, target: datetime, case_id: str) -> dict:
    release = target - timedelta(days=days_ago)
    return {
        "case_id": case_id,
        "release_at": release.isoformat(),
        "outcome": {"label": label, "car_20d": 0.01 if label == "up" else -0.01},
        "meta": {"as_of": "2026-12-07T00:00:00+00:00"},
    }


def test_matrix_baseline_returns_normalized_label_frequencies():
    target = {"release_at": datetime(2020, 1, 1, tzinfo=UTC).isoformat()}
    history = [
        _hist("up", 400, target=datetime(2020, 1, 1, tzinfo=UTC), case_id="a"),
        _hist("up", 300, target=datetime(2020, 1, 1, tzinfo=UTC), case_id="b"),
        _hist("down", 250, target=datetime(2020, 1, 1, tzinfo=UTC), case_id="c"),
        _hist("neutral", 200, target=datetime(2020, 1, 1, tzinfo=UTC), case_id="d"),
    ]
    prob = matrix_baseline_direction_prob(target, history)
    assert prob is not None
    assert set(prob) == {"up", "down", "neutral"}
    assert sum(prob.values()) == pytest.approx(1.0, abs=1e-9)
    assert prob["up"] == pytest.approx(0.5)
    assert prob["down"] == pytest.approx(0.25)
    assert prob["neutral"] == pytest.approx(0.25)


def test_matrix_baseline_empty_history_returns_none():
    target = {"release_at": datetime(2020, 1, 1, tzinfo=UTC).isoformat()}
    assert matrix_baseline_direction_prob(target, []) is None


def test_matrix_baseline_ignores_missing_labels():
    target = {"release_at": datetime(2020, 1, 1, tzinfo=UTC).isoformat()}
    history = [
        {"case_id": "x", "release_at": "2019-01-01T00:00:00+00:00", "outcome": {"label": None}},
        {"case_id": "y", "release_at": "2019-02-01T00:00:00+00:00", "outcome": {}},
        {"case_id": "z", "release_at": "2019-03-01T00:00:00+00:00"},
    ]
    # 全部标签无效 → 等价于无历史 → None，禁止用 0.333 兜底
    assert matrix_baseline_direction_prob(target, history) is None


def test_matrix_baseline_excludes_future_samples():
    target_release = datetime(2020, 6, 1, tzinfo=UTC)
    target = {"release_at": target_release.isoformat()}
    history = [
        _hist("up", 400, target=target_release, case_id="past"),
        # 这条 release_at 晚于 target，必须被排除
        {
            "case_id": "future",
            "release_at": (target_release + timedelta(days=10)).isoformat(),
            "outcome": {"label": "down"},
        },
    ]
    prob = matrix_baseline_direction_prob(target, history)
    assert prob is not None
    # 只剩 past 的 up → up=1.0
    assert prob["up"] == pytest.approx(1.0)
    assert prob["down"] == pytest.approx(0.0)


def _synthetic_cases(prediction_none: bool = True) -> list[dict]:
    rows = []
    start = datetime(2006, 1, 1, tzinfo=UTC)
    for i in range(24):
        release = start + timedelta(days=i * 100)
        car = 0.01 if i % 3 else -0.01
        rows.append(
            {
                "case_id": f"case-{i}",
                "event_type": "other",
                "bucket": "us_index",
                "release_at": release.isoformat(),
                "phase": "post",
                "features": {"ma200_dev_pct": 0.01 * i, "vol_20d_pct_rank": 0.3 + (i % 5) * 0.1},
                "regime": {"quadrant": "recovery", "prob": {"recovery": 1.0}},
                "prediction": None if prediction_none else {"direction": "up", "confidence": 0.6},
                "outcome": {
                    "car_1d": car / 5,
                    "car_5d": car / 2,
                    "car_20d": car,
                    "car_60d": car * 2,
                    "label": "up" if car > 0 else "down",
                },
                "meta": {"as_of": "2026-12-07T00:00:00+00:00"},
            }
        )
    return rows


def test_walk_forward_with_history_unlocks_brier_improvement():
    cases = _synthetic_cases(prediction_none=True)
    plan = dict(EVAL_PLAN)
    plan["window"] = {"start": "2010-01-01T00:00:00+00:00", "end": "2013-01-01T00:00:00+00:00"}
    records = walk_forward_predictions(cases, eval_plan=plan)
    assert records
    # 有历史 → 至少一条记录带 matrix_direction_prob
    assert any(row.get("matrix_direction_prob") is not None for row in records)
    summary = summarize_prediction_group(records, shadow_events=50, bootstrap_b=20)
    # matrix baseline 解锁：brier_improvement 不再恒为 None
    assert summary["brier_improvement"] is not None
    assert "matrix_baseline_missing" not in summary["admission"]["reasons"]


def test_walk_forward_without_outcome_labels_still_missing_matrix():
    cases = _synthetic_cases(prediction_none=True)
    for case in cases:
        case["outcome"]["label"] = None  # 全部标签缺失 → matrix 无历史频率
    plan = dict(EVAL_PLAN)
    plan["window"] = {"start": "2010-01-01T00:00:00+00:00", "end": "2013-01-01T00:00:00+00:00"}
    records = walk_forward_predictions(cases, eval_plan=plan)
    summary = summarize_prediction_group(records, shadow_events=50, bootstrap_b=20)
    assert summary["brier_improvement"] is None
    assert "matrix_baseline_missing" in summary["admission"]["reasons"]
