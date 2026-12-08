"""T2 RED：严格 as-of 特征矩阵——零未来函数。

断言：
- 只含 release_at < target 且过 embargo 的历史行；meta.features_as_of 晚于 release 的"未来特征"行被排除。
- 标签 y_dir 来自各行自身 outcome.label（非目标回填）。
- 固定输入重放两次产出一致的 X（行序按 release_at 升序，无 reset_index 乱序）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
from event_driven.challenger_features import build_feature_matrix

UTC = timezone.utc


def _case(case_id, event_type, bucket, days_ago, *, label, features_as_of_days_ago=None, target):
    release = target - timedelta(days=days_ago)
    fa = (
        target - timedelta(days=features_as_of_days_ago)
        if features_as_of_days_ago is not None
        else release
    )
    return {
        "case_id": case_id,
        "event_type": event_type,
        "bucket": bucket,
        "release_at": release.isoformat(),
        "surprise_z": 0.5,
        "pm_implied_bps": 2.0,
        "features": {"ma200_dev_pct": 0.01, "vol_20d_pct_rank": 0.4, "ret_20d": 0.02, "vix": 18.0},
        "outcome": {
            "label": label,
            "car_1d": 0.01,
            "car_5d": 0.02,
            "car_20d": 0.03,
            "car_60d": 0.04,
        },
        "meta": {"as_of": "2026-12-07T00:00:00+00:00", "features_as_of": fa.date().isoformat()},
    }


def _matrix(cases, target_release):
    m = build_feature_matrix(cases, target_release)
    return m["X"], m["y_dir"], m["y_returns"], m["meta"]


def test_excludes_future_features_as_of():
    target_release = datetime(2020, 6, 1, tzinfo=UTC)
    cases = [
        _case(
            "ok",
            "nfp",
            "us_index",
            400,
            label="up",
            features_as_of_days_ago=400,
            target=target_release,
        ),
        _case(
            "leaked",
            "nfp",
            "us_index",
            300,
            label="down",
            features_as_of_days_ago=-10,
            target=target_release,
        ),
    ]
    X, y_dir, _y_ret, meta = _matrix(cases, target_release)
    ids = [m["case_id"] for m in meta]
    assert "ok" in ids
    assert "leaked" not in ids
    assert len(X) == 1
    assert y_dir.iloc[0] == "up"


def test_only_past_and_embargoed_rows():
    target_release = datetime(2020, 6, 1, tzinfo=UTC)
    cases = [
        _case("old", "cpi", "us_index", 500, label="up", target=target_release),
        _case("too-close", "cpi", "us_index", 30, label="down", target=target_release),
    ]
    X, _y_dir, _y_ret, meta = _matrix(cases, target_release)
    ids = [m["case_id"] for m in meta]
    assert "old" in ids
    assert "too-close" not in ids
    assert all(m["release_at"] < target_release.isoformat() for m in meta)


def test_labels_from_own_outcome_not_target():
    target_release = datetime(2020, 6, 1, tzinfo=UTC)
    cases = [
        _case("a", "nfp", "us_index", 400, label="up", target=target_release),
        _case("b", "cpi", "us_index", 390, label="down", target=target_release),
        _case("c", "nfp", "gold", 380, label="neutral", target=target_release),
    ]
    X, y_dir, _y_ret, meta = _matrix(cases, target_release)
    by_id = {m["case_id"]: y_dir.iloc[i] for i, m in enumerate(meta)}
    assert by_id == {"a": "up", "b": "down", "c": "neutral"}


def test_reproducible_matrix_no_shuffle():
    target_release = datetime(2020, 6, 1, tzinfo=UTC)
    cases = [
        _case("a", "nfp", "us_index", 400, label="up", target=target_release),
        _case("b", "cpi", "us_index", 390, label="down", target=target_release),
        _case("c", "nfp", "gold", 380, label="neutral", target=target_release),
    ]
    m1 = build_feature_matrix(cases, target_release)
    m2 = build_feature_matrix(cases, target_release)
    assert [x["case_id"] for x in m1["meta"]] == [x["case_id"] for x in m2["meta"]]
    pd.testing.assert_frame_equal(m1["X"].reset_index(drop=True), m2["X"].reset_index(drop=True))
    cols = list(m1["X"].columns)
    assert any(c.startswith("event_type=") for c in cols)
    assert any(c.startswith("bucket=") for c in cols)
    assert any("__" in c for c in cols)
