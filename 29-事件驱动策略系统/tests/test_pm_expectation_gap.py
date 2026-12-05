"""N4 共识隐含概率与预期差单测（SPEC-29 §5.2 / P1-3）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = BASE_DIR / "scripts"
for _path in (BASE_DIR, SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_expectation_gap import (  # noqa: E402
    consensus_prob,
    delta_hawk,
    fedwatch_prob,
    hawk_prob,
    norm_cdf,
    sign,
    surprise_z,
)


def test_norm_cdf_reference_points():
    assert norm_cdf(0.0) == pytest.approx(0.5)
    assert norm_cdf(1.96) == pytest.approx(0.975, abs=1e-3)
    assert norm_cdf(-1.96) == pytest.approx(0.025, abs=1e-3)


def test_consensus_prob_above_below_and_between():
    # F=3.0, σ=0.2, K=3.2 → (K-F)/σ = 1.0
    assert consensus_prob("above", forecast=3.0, sigma=0.2, threshold=3.0) == pytest.approx(0.5)
    assert consensus_prob("above", forecast=3.0, sigma=0.2, threshold=3.2) == pytest.approx(
        0.1587, abs=1e-3
    )
    assert consensus_prob("below", forecast=3.0, sigma=0.2, threshold=3.2) == pytest.approx(
        0.8413, abs=1e-3
    )
    between = consensus_prob("between", forecast=3.0, sigma=0.2, threshold=2.8, value_hi=3.2)
    assert between == pytest.approx(norm_cdf(1.0) - norm_cdf(-1.0), abs=1e-6)


def test_consensus_prob_rejects_unsupported_inputs():
    assert consensus_prob("exact", forecast=3.0, sigma=0.2, threshold=3.0) is None
    assert consensus_prob("above", forecast=None, sigma=0.2, threshold=3.0) is None
    assert consensus_prob("above", forecast=3.0, sigma=None, threshold=3.0) is None
    assert consensus_prob("above", forecast=3.0, sigma=0.0, threshold=3.0) is None
    assert consensus_prob("above", forecast=3.0, sigma=0.2, threshold=None) is None
    assert consensus_prob("between", forecast=3.0, sigma=0.2, threshold=3.2, value_hi=3.0) is None


def test_fedwatch_prob_coarse_actions_only():
    kwargs = {"cut_prob": 0.2, "hold_prob": 0.5, "hike_prob": 0.3}
    assert fedwatch_prob("cut", **kwargs) == pytest.approx(0.2)
    assert fedwatch_prob("hold", **kwargs) == pytest.approx(0.5)
    assert fedwatch_prob("hike", **kwargs) == pytest.approx(0.3)
    assert fedwatch_prob("cut_25", **kwargs) is None
    assert fedwatch_prob("cut", cut_prob=None, hold_prob=0.5, hike_prob=0.3) is None


def test_hawk_prob_direction_mapping():
    assert hawk_prob("above", 0.7) == pytest.approx(0.7)
    assert hawk_prob("below", 0.7) == pytest.approx(0.3)
    assert hawk_prob("hike", 0.4) == pytest.approx(0.4)
    assert hawk_prob("cut", 0.4) == pytest.approx(0.6)
    assert hawk_prob("hold", 0.9) == pytest.approx(0.5)
    assert hawk_prob("between", 0.9) is None
    assert hawk_prob("above", None) is None
    assert hawk_prob("above", 1.2) is None


def test_delta_hawk_and_sign():
    assert delta_hawk(0.6, 0.4) == pytest.approx(0.2)
    assert delta_hawk(None, 0.4) is None
    assert sign(0.2) == 1
    assert sign(-0.2) == -1
    assert sign(0.0) == 0
    assert sign(0.01, tol=0.05) == 0


def test_surprise_z():
    assert surprise_z(3.2, 3.0, 0.2) == pytest.approx(1.0)
    assert surprise_z(3.2, 3.0, 0.0) is None
    assert surprise_z(None, 3.0, 0.2) is None


PUBLISHED_MS = 1736515830000


def _pair(*, entity="nfp", action="above", value=3.0, period="2024-12"):
    return {
        "market": {
            "market_uid": "polymarket:test",
            "entity": entity,
            "action": action,
            "value": value,
            "value_hi": None,
            "period": period,
        },
        "news": {
            "entity": entity,
            "action": "print",
            "value": 3.2,
            "period": period,
            "title": "美国12月非农3.2万人",
            "published_ms": PUBLISHED_MS,
        },
    }


def _row(*, entity="nfp", p_pre=0.6, outcome_label=1):
    return {
        "market_uid": "polymarket:test",
        "entity": entity,
        "news_published_ms": PUBLISHED_MS,
        "p_pre": p_pre,
        "outcome_label": outcome_label,
        "label_consistent": True,
    }


def _reader(tmp_path, *, macro=None, fed=None):
    from pm_n4_expectation_gap import ConsensusReader

    path = tmp_path / "fixture.json"
    path.write_text(json.dumps({"macro": macro or [], "fedwatch": fed or []}), encoding="utf-8")
    return ConsensusReader(fixture=str(path))


def test_build_record_computes_consensus_and_surprise(tmp_path):
    from pm_n4_expectation_gap import build_record

    reader = _reader(
        tmp_path,
        macro=[
            {
                "indicator": "nfp",
                "period": "2024-12",
                "forecast": 3.0,
                "sigma": 0.2,
                "actual": 3.2,
                "available_at": PUBLISHED_MS - 1000,
            }
        ],
    )
    record = build_record(_row(), _pair(), reader, {})
    assert record["status"] == "ok"
    assert record["p_cons"] == pytest.approx(0.5)
    assert record["surprise_z"] == pytest.approx(1.0)
    assert record["delta_hawk"] == pytest.approx(0.1)


def test_build_record_rejects_future_forecast(tmp_path):
    from pm_n4_expectation_gap import build_record

    reader = _reader(
        tmp_path,
        macro=[
            {
                "indicator": "nfp",
                "period": "2024-12",
                "forecast": 3.0,
                "sigma": 0.2,
                "actual": 3.2,
                "available_at": PUBLISHED_MS + 1000,
            }
        ],
    )
    record = build_record(_row(), _pair(), reader, {})
    assert record["status"] == "unsupported"
    assert record["reason"] == "forecast_not_available"


def test_build_record_marks_bps_tier_and_missing_fedwatch(tmp_path):
    from pm_n4_expectation_gap import build_record

    reader = _reader(tmp_path)
    bps = build_record(
        _row(entity="fed_rate"), _pair(entity="fed_rate", action="cut", value=25.0), reader, {}
    )
    assert bps["status"] == "unsupported"
    assert bps["reason"] == "bps_tier_not_mapped"

    coarse = build_record(
        _row(entity="fed_rate"), _pair(entity="fed_rate", action="cut", value=0.0), reader, {}
    )
    assert coarse["status"] == "unsupported"
    assert coarse["reason"] == "missing_fedwatch"


def test_build_record_uses_fedwatch_for_coarse_action(tmp_path):
    from pm_n4_expectation_gap import build_record

    reader = _reader(
        tmp_path,
        fed=[
            {
                "period": "2024-12",
                "cut_prob": 0.2,
                "hold_prob": 0.5,
                "hike_prob": 0.3,
                "available_at": PUBLISHED_MS - 1000,
            }
        ],
    )
    record = build_record(
        _row(entity="fed_rate"), _pair(entity="fed_rate", action="cut", value=0.0), reader, {}
    )
    assert record["status"] == "ok"
    assert record["p_cons"] == pytest.approx(0.2)
    assert record["p_hawk_pm"] == pytest.approx(0.4)
    assert record["p_hawk_cons"] == pytest.approx(0.8)
    assert record["delta_hawk"] == pytest.approx(-0.4)


def test_build_record_without_p_pre_is_unsupported(tmp_path):
    from pm_n4_expectation_gap import build_record

    record = build_record(_row(p_pre=None), _pair(), _reader(tmp_path), {})
    assert record["status"] == "unsupported"
    assert record["reason"] == "no_p_pm"
