"""多场 PM 加权共识单测（SPEC-29 PM 多场加权共识 v0.1 / P0）。"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
for _path in (BASE_DIR,):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_consensus_index import (  # noqa: E402
    confidence_label,
    effective_n,
    size_weights,
    weighted_consensus,
)


def test_equal_weights_when_size_missing():
    result = weighted_consensus([0.2, 0.8])
    assert result["p_mkt"] == pytest.approx(0.5)
    assert result["n"] == 2
    assert result["weights"] == pytest.approx([0.5, 0.5])
    assert result["n_eff"] == pytest.approx(2.0)
    assert result["disp"] == pytest.approx(0.3)
    assert "size_missing" in result["degraded"]
    assert result["confidence"] == "low"


def test_sqrt_scheme_weights_and_dispersion():
    result = weighted_consensus([0.2, 0.8], sizes=[100, 400], scheme="sqrt")
    assert result["weights"] == pytest.approx([1 / 3, 2 / 3])
    assert result["p_mkt"] == pytest.approx(0.6)
    assert result["n_eff"] == pytest.approx(1.8)
    assert result["disp"] == pytest.approx(math.sqrt(0.08))
    assert "low_n_eff" in result["degraded"]
    assert result["confidence"] == "reference"


def test_linear_scheme_weights():
    result = weighted_consensus([0.2, 0.8], sizes=[100, 400], scheme="linear", cap=1.0)
    assert result["weights"] == pytest.approx([0.2, 0.8])
    assert result["p_mkt"] == pytest.approx(0.68)
    assert result["n_eff"] == pytest.approx(1 / 0.68)


def test_weight_cap_prevents_single_venue_dominance():
    result = weighted_consensus([0.1, 0.5, 0.9], sizes=[10000, 1, 1], cap=0.5)
    assert result["weights"] == pytest.approx([0.5, 0.25, 0.25])
    assert result["p_mkt"] == pytest.approx(0.4)
    assert result["n_eff"] == pytest.approx(1 / 0.375)
    assert result["confidence"] == "low"


def test_single_market_is_reference_only():
    result = weighted_consensus([0.7], sizes=[100])
    assert result["p_mkt"] == pytest.approx(0.7)
    assert result["n_eff"] == pytest.approx(1.0)
    assert result["disp"] is None
    assert result["confidence"] == "reference"
    assert "single_market" in result["degraded"]


def test_partial_or_invalid_size_falls_back_to_equal():
    for sizes in ([100, None], [0, 100], [-1, 100]):
        result = weighted_consensus([0.2, 0.8], sizes=sizes)
        assert result["weights"] == pytest.approx([0.5, 0.5])
        assert "size_missing" in result["degraded"]


def test_empty_and_invalid_prices():
    empty = weighted_consensus([])
    assert empty["p_mkt"] is None
    assert empty["n_eff"] is None
    assert empty["confidence"] == "reference"
    assert empty["degraded"] == ["empty"]

    with pytest.raises(ValueError):
        weighted_consensus([1.2, 0.3])
    with pytest.raises(ValueError):
        weighted_consensus([0.2, 0.3], sizes=[1, 2, 3])


def test_cap_infeasible_raises():
    with pytest.raises(ValueError):
        size_weights([1, 1, 1], scheme="equal", cap=0.3)


def test_effective_n_and_confidence_thresholds():
    assert effective_n([0.5, 0.5]) == pytest.approx(2.0)
    assert effective_n([]) is None
    assert confidence_label(2.0, 0.03) == "high"
    assert confidence_label(2.0, 0.10) == "medium"
    assert confidence_label(2.0, 0.20) == "low"
    assert confidence_label(1.0, None) == "reference"
    assert confidence_label(2.0, None) == "reference"


def test_size_weights_schemes_normalize():
    for scheme in ("equal", "linear", "sqrt"):
        weights = size_weights([1, 4, 9], scheme=scheme, cap=1.0)
        assert sum(weights) == pytest.approx(1.0)
        assert all(weight >= 0 for weight in weights)

    with pytest.raises(ValueError):
        size_weights([1, 2], scheme="unknown")
