# -*- coding: utf-8 -*-
"""VS2-P1-07：合成分、宏观缺失门禁与完整快照契约测试。"""

import pytest
from force_vector.valuation.orchestrator import (
    build_macro_state,
    build_valuation_snapshot,
    compose_composite,
)
from force_vector.valuation.types import MethodResult


def _pf(pct=20.0, confidence=0.8, **kwargs):
    return MethodResult(
        method="token_holder_p_f",
        available=True,
        raw=12.0,
        vertical_percentile=pct,
        confidence=confidence,
        **kwargs,
    )


def test_composite_uses_min_evidence_confidence_and_quality_gate():
    result = compose_composite(
        "crypto.defi",
        [_pf()],
        quality={"score": 0.8, "available": True},
        evidence={"token_holder_p_f": {"data_quality": 0.5, "freshness": 0.9}},
    )

    assert result["composite_allowed"] is True
    assert result["weighted_percentile"] == 20.0
    assert result["evidence_confidence"] == 0.5
    assert result["quality_gate"] == 1.0
    assert result["undervalued_score"] == pytest.approx(0.6)


def test_low_or_missing_quality_uses_seven_tenths_not_fake_full_quality():
    low = compose_composite("crypto.defi", [_pf()], quality={"score": 0.2, "available": True})
    assert low["quality_gate"] == 0.7
    assert low["undervalued_score"] == pytest.approx(0.42)

    missing = compose_composite("crypto.defi", [_pf()], quality=None)
    assert missing["quality_score"] is None
    assert missing["quality_gate"] == 0.7
    assert "quality_missing" in missing["degraded"]


def test_real_weight_gate_blocks_score_and_interval():
    imputed = _pf(imputed=0.4, confidence=0.3)
    result = compose_composite(
        "crypto.defi",
        [imputed],
        allow_imputed=True,
        percentile_interval=[10.0, 30.0],
    )
    assert result["composite_allowed"] is False
    assert result["undervalued_score"] is None
    assert result["interval"] is None
    assert "no_real_method" in result["blockers"]


def test_supplied_percentile_interval_is_transformed_not_fabricated():
    result = compose_composite(
        "crypto.defi",
        [_pf()],
        quality={"score": 0.8, "available": True},
        percentile_interval=[10.0, 30.0],
    )
    assert result["interval"] == [pytest.approx(0.4), pytest.approx(0.8)]
    assert result["interval_basis"] == "supplied_confidence_band"

    missing = compose_composite("crypto.defi", [_pf()])
    assert missing["interval"] is None
    assert missing["interval_basis"] is None
    assert "interval_unavailable" in missing["degraded"]


def test_bootstrap_histories_generate_composite_interval_with_provenance():
    history = [float(i + 1) for i in range(180)]
    result = _pf(pct=20.0)
    composed = compose_composite(
        "crypto.defi",
        [result],
        quality={"score": 0.8, "available": True},
        bootstrap_histories={"token_holder_p_f": history},
        bootstrap_iterations=100,
        bootstrap_seed=7,
    )
    assert composed["interval"] is not None
    assert composed["interval_basis"] == "block_bootstrap"
    assert composed["interval_details"]["iterations"] == 100
    assert composed["interval_details"]["history_size"] == 180
    assert "interval_unavailable" not in composed["degraded"]


def test_twelve_week_history_generates_interval_and_short_history_degradation():
    history = [float(i + 1) for i in range(12)]
    method = _pf(pct=100.0, degraded=("short_history",))
    composed = compose_composite(
        "crypto.defi",
        [method],
        quality={"score": 0.8, "available": True},
        bootstrap_histories={"token_holder_p_f": history},
        bootstrap_iterations=100,
        bootstrap_seed=7,
    )
    assert composed["composite_allowed"] is True
    assert composed["interval"] is not None
    assert composed["interval_details"]["history_size"] == 12
    assert "short_history" in composed["degraded"]


def test_all_neutral_methods_are_flagged():
    result = compose_composite(
        "crypto.defi",
        [_pf(pct=50.0)],
        quality={"score": 0.8, "available": True},
    )
    assert result["weighted_percentile"] == 50.0
    assert result["undervalued_score"] == 0.0
    assert "neutral_all" in result["degraded"]


def test_macro_without_significant_beta_or_regime_is_unknown_and_zero_support():
    macro = build_macro_state(regime=None, betas=None)
    assert macro["regime"] == "unknown"
    assert macro["macro_support"] == 0.0
    assert macro["beta"] == {}
    assert macro["significant"] is False
    assert macro["input_confidence"] == 0.0
    assert "regime_unknown" in macro["degraded"]


def test_snapshot_has_complete_v2_sections_but_never_overwrites_legacy_values():
    method = _pf()
    composite = compose_composite("crypto.defi", [method])
    snapshot = build_valuation_snapshot(
        symbol="UNI",
        asset_class="crypto",
        peer_group="crypto.defi",
        leader="UNI",
        as_of="2026-12-13",
        methods=[method],
        composite=composite,
        peer_center={"class_center": 42.0, "members_used": 2},
        macro=build_macro_state(),
        legacy_fundamental_pct=77.0,
        technical_pct=66.0,
        legacy_confidence=0.4,
        normalized_revenue={"annualized_token_holder_revenue": 100.0},
        enabled=True,
    )

    assert snapshot["schema"] == "valuation_v2.snapshot.v1"
    assert snapshot["status"] == "shadow"
    assert snapshot["symbol"] == "UNI"
    assert snapshot["as_of"] == "2026-12-13"
    assert set(snapshot) >= {
        "macro",
        "peer_center",
        "methods",
        "composite",
        "data_quality",
        "degraded",
        "health",
    }
    assert snapshot["fundamental_valuation_percentile"] == 77.0
    assert snapshot["technical_extension_percentile"] == 66.0
    assert snapshot["evidence_confidence"] == 0.4  # 旧 confidence 字段不被 v2 覆盖
    assert snapshot["composite"]["undervalued_score"] is not None
    assert snapshot["health"]["legacy_fields_unchanged"] is True
