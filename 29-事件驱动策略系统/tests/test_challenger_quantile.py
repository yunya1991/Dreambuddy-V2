"""T4 RED：正则化分位回归区间头（单调不交叉 + CRPS + coverage）。

断言：
- 预测分位强制单调 p10≤p25≤p50≤p75≤p90（含非单调输入被修正）。
- CRPS = 2*mean(pinball) 与既有 pinball_loss 口径一致。
- 80% coverage 用 p10–p90；分位缺失时标 degraded 不报错。
- fit/predict 端到端产出每 horizon 的 5 个单调分位。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from event_driven.challenger_features import build_feature_matrix, prediction_frame
from event_driven.challenger_quantile import (
    QUANTILE_TAUS,
    QuantileIntervalHead,
    coverage_80,
    enforce_monotone,
    quantile_crps,
)
from event_driven.forecast_calibration import pinball_loss

UTC = timezone.utc


def test_enforce_monotone_fixes_crossing():
    crossed = {"p10": 5.0, "p25": 1.0, "p50": 4.0, "p75": 2.0, "p90": 3.0}
    fixed = enforce_monotone(crossed)
    keys = ["p10", "p25", "p50", "p75", "p90"]
    vals = [fixed[k] for k in keys]
    assert all(vals[i] <= vals[i + 1] for i in range(4))
    # 已单调输入保持不变（值集合相同）
    mono = {"p10": 1.0, "p25": 2.0, "p50": 3.0, "p75": 4.0, "p90": 5.0}
    assert enforce_monotone(mono) == mono


def test_crps_matches_pinball_formula():
    actual = 3.0
    forecast = {"p10": 1.0, "p25": 2.0, "p50": 3.0, "p75": 4.0, "p90": 5.0}
    expected = 2.0 * float(
        np.mean([pinball_loss(actual, forecast[k], tau) for k, tau in QUANTILE_TAUS])
    )
    assert quantile_crps(actual, forecast) == pytest.approx(expected)


def test_coverage_80_uses_p10_p90():
    forecast = {"p10": 1.0, "p25": 2.0, "p50": 3.0, "p75": 4.0, "p90": 5.0}
    assert coverage_80(3.0, forecast) == 1.0
    assert coverage_80(0.5, forecast) == 0.0
    assert coverage_80(6.0, forecast) == 0.0
    # 缺失分位 → None（degraded），不抛错
    assert coverage_80(3.0, {"p50": 3.0}) is None


def _synthetic(n=40):
    target = datetime(2021, 1, 1, tzinfo=UTC)
    rng = np.random.default_rng(7)
    cases = []
    for i in range(n):
        release = target - timedelta(days=400 + i * 4)
        ret = float(rng.normal(0, 0.04))
        label = "up" if ret > 0 else "down"
        cases.append(
            {
                "case_id": f"q-{i}",
                "event_type": "nfp" if i % 2 else "cpi",
                "bucket": "us_index" if i % 3 else "gold",
                "release_at": release.isoformat(),
                "surprise_z": float(rng.normal(0, 1)),
                "features": {
                    "ret_20d": ret,
                    "vol_20d_pct_rank": float(rng.uniform(0, 1)),
                    "vix": float(rng.uniform(12, 30)),
                },
                "outcome": {
                    "label": label,
                    "car_1d": ret / 4,
                    "car_5d": ret / 2,
                    "car_20d": ret,
                    "car_60d": ret * 2,
                },
                "meta": {
                    "as_of": "2026-12-07T00:00:00+00:00",
                    "features_as_of": release.date().isoformat(),
                },
            }
        )
    return cases, target


def test_fit_predict_produces_monotone_quantiles_per_horizon():
    cases, target = _synthetic()
    mat = build_feature_matrix(cases, target)
    head = QuantileIntervalHead(random_state=42).fit(mat["X"], mat["y_returns"])
    X_pred = prediction_frame(cases[0], mat["vocab"], mat["columns"], mat["medians"])
    pred = head.predict(X_pred)
    for horizon in ("1d", "5d", "20d", "60d"):
        q = pred[horizon]
        assert set(q) == {"p10", "p25", "p50", "p75", "p90"}
        vals = [q["p10"], q["p25"], q["p50"], q["p75"], q["p90"]]
        assert all(vals[i] <= vals[i + 1] + 1e-9 for i in range(4))
