"""C4 当下宏观语义：真实最新观测定向，不替代历史统计门槛。"""

from __future__ import annotations

import math
from types import SimpleNamespace

from dreambuddy_evolution.feature_layer import macro_current as MC


def _month(day: int) -> int:
    import datetime as dt

    return int(dt.datetime(2026, day, 1, tzinfo=dt.timezone.utc).timestamp())


def test_monthly_cooling_keeps_persistent_long_direction_with_latest_release():
    result = MC.assess_monthly_change(
        "cpi_z_momentum",
        timestamps=[_month(10), _month(11)],
        values=[337.476, 337.196],
        release_ts=[_month(11) + 9 * 86400, _month(12) + 10 * 86400],
        as_of=_month(12) + 14 * 86400,
    )

    assert result["direction"] == 1
    assert result["strength"] is None
    assert result["direction_label"] == "降温偏多"
    assert result["observation_ts"] == _month(11)
    assert result["release_ts"] == _month(12) + 10 * 86400
    assert result["release_age_days"] == 4
    assert result["latest_value"] == 337.196
    assert result["previous_value"] == 337.476
    assert round(result["value_change"], 6) == -0.28
    assert result["basis"] == "latest_observation_change"
    assert result["calibrated"] is False


def test_monthly_not_yet_released_observation_is_not_visible_at_as_of():
    result = MC.assess_monthly_change(
        "cpi_z_momentum",
        timestamps=[_month(10), _month(11)],
        values=[337.476, 337.196],
        release_ts=[_month(11) + 9 * 86400, _month(12) + 20 * 86400],
        as_of=_month(12) + 14 * 86400,
    )

    assert result["observation_ts"] == _month(10)
    assert result["release_ts"] == _month(11) + 9 * 86400


def test_latest_direction_uses_current_assessment_without_changing_force():
    factor = {
        "force": {"latest": None},
        "series": [],
        "current_assessment": {"direction": -1},
    }
    assert MC.latest_direction(factor) == -1


def test_monthly_flat_is_neutral_and_missing_previous_value_does_not_guess():
    flat = MC.assess_monthly_change(
        "fed_funds",
        timestamps=[_month(10), _month(11)],
        values=[3.88, 3.88],
        release_ts=None,
        as_of=_month(12),
    )
    assert flat["direction"] == 0
    assert flat["direction_label"] == "维持不变"

    missing = MC.assess_monthly_change(
        "cpi_z_momentum",
        timestamps=[_month(10), _month(11)],
        values=[math.nan, 337.196],
        release_ts=None,
        as_of=_month(12),
    )
    assert missing["direction"] is None
    assert missing["strength"] is None
    assert missing["reason"] == "previous_observation_missing"


def test_hike_and_hold_use_current_probability_without_pretending_calibration():
    hike = MC.assess_policy_probability("fed_hike_prob", 0.804, observed_ts=1797206400)
    hold = MC.assess_policy_probability("fed_hold_prob", 0.196, observed_ts=1797206400)

    assert hike["direction"] == -1
    assert hike["strength"] == 0.804
    assert hike["direction_label"] == "加息预期偏空"
    assert hike["calibrated"] is False
    assert hike["basis"] == "current_policy_probability"
    assert hold["direction"] == 1
    assert hold["strength"] == 0.196
    assert hold["direction_label"] == "持稳预期偏多"


def test_load_current_assessment_accepts_string_db_path(monkeypatch):
    from pathlib import Path

    raw = SimpleNamespace(n=1, values=[0.804], timestamps=[1797206400])
    seen = {}

    def fake_load(db_path, *_args, **_kwargs):
        seen["db_path"] = db_path
        return raw

    monkeypatch.setattr(MC.PS, "load_metric_series", fake_load)

    result = MC.load_current_assessment(
        "/tmp/factor_panel.db",
        "fed_hike_prob",
        as_of=1797206400,
    )

    assert isinstance(seen["db_path"], Path)
    assert result is not None
    assert result["direction"] == -1
    assert result["strength"] == 0.804


def test_zero_probability_is_neutral_but_missing_or_invalid_is_null():
    assert MC.assess_policy_probability("fed_hike_prob", 0.0, observed_ts=1)["direction"] == 0
    for value in (None, math.nan, -0.01, 1.01, "bad"):
        result = MC.assess_policy_probability("fed_hold_prob", value, observed_ts=1)
        assert result["direction"] is None
        assert result["strength"] is None
        assert result["reason"] == "current_probability_missing"
