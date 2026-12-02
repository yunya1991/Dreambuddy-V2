"""P2-1/P2-2：角色/家族注册与家族份额归一。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from core.mappings import (
    SOURCE_FAMILY,
    SOURCE_FAMILY_SHARE,
    SOURCE_SINGLE_CAP,
    SOURCE_WEIGHT_MAP,
    family_of,
    role_of,
)
from core.path_synthesis import allocate_source_shares, synthesize_paths

NOW = datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)


def _evidence(source, symbol="BTC-USDT-SWAP", direction="long", confidence=0.8, **kw):
    base = {
        "source": source,
        "symbol": symbol,
        "direction": direction,
        "confidence": confidence,
        "horizon": "days",
        "ts": "2026-12-02T00:00:00Z",
        "expires_at": "2026-12-04T00:00:00Z",
        "provenance": "42-bus",
        "payload": {},
    }
    base.update(kw)
    return base


def test_role_and_family_registration():
    assert role_of("40-macro-constraint") == "constraint"
    assert role_of("43-strategic") == "macro_factor"
    assert role_of("40-cycle") == "macro_force"
    assert role_of("11-bcrm") == "external"
    assert family_of("40-macro-constraint") == "40-family"
    assert family_of("43-strategic") == "40-family"
    assert family_of("11-bcrm-tactical") == "11-family"


def test_family_shares_frozen_and_sum_to_one():
    assert SOURCE_FAMILY_SHARE["40-family"] == 0.35
    assert SOURCE_FAMILY_SHARE["11-family"] == 0.65
    assert SOURCE_SINGLE_CAP == 0.20
    assert abs(sum(SOURCE_FAMILY_SHARE.values()) - 1.0) < 1e-9


def test_allocate_external_family_caps_single_source_and_redistributes():
    sources = [s for s in SOURCE_FAMILY if s.startswith("11-")]
    raw = {s: SOURCE_WEIGHT_MAP[s] for s in sources}
    shares = allocate_source_shares(sources, raw)
    assert abs(sum(shares.values()) - 0.65) < 1e-9
    assert shares["11-bcrm-tactical"] <= SOURCE_SINGLE_CAP + 1e-9
    assert max(shares.values()) <= SOURCE_SINGLE_CAP + 1e-9


def test_allocate_unfilled_family_when_no_raw_weight():
    shares = allocate_source_shares(
        ["43-strategic", "40-cycle"], {"43-strategic": 0.0, "40-cycle": 0.0}
    )
    assert shares == {"43-strategic": 0.0, "40-cycle": 0.0}


def test_43_initial_weight_is_0_10_and_does_not_fill_family():
    """43 放行 0.10；40-family 其余 0.25 未启用，不得被 43 吃满到 0.35。"""
    paths = synthesize_paths([_evidence("43-strategic")], now=NOW)
    assert len(paths) == 1
    meta = paths[0].metadata
    assert meta["family"] == "40-family"
    assert meta["source_share"] == pytest.approx(0.10)
    assert meta["weight"] == pytest.approx(0.10)
    assert meta["family_share"] == 0.35


def test_confidence_normalization_does_not_dilute_by_path_count():
    paths = synthesize_paths(
        [
            _evidence("11-bdsm", symbol="BTC-USDT-SWAP", confidence=0.8),
            _evidence("11-bdsm", symbol="ETH-USDT-SWAP", confidence=0.4),
        ],
        now=NOW,
    )
    by_symbol = {p.symbol: p for p in paths}
    source_share = by_symbol["BTC-USDT-SWAP"].metadata["source_share"]
    total = (
        by_symbol["BTC-USDT-SWAP"].metadata["weight"]
        + by_symbol["ETH-USDT-SWAP"].metadata["weight"]
    )
    assert abs(total - source_share) < 1e-9
    assert (
        by_symbol["BTC-USDT-SWAP"].metadata["weight"]
        > by_symbol["ETH-USDT-SWAP"].metadata["weight"]
    )
