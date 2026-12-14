# -*- coding: utf-8 -*-
"""VS2-P1-01：估值契约、条件权重与 fallback 测试。"""

import pytest

from force_vector.valuation.types import MethodResult, percentile_rank
from force_vector.valuation.method_registry import (
    METHOD_WEIGHTS,
    registry_for,
    resolve_weights,
)


def _result(method, available=True, *, imputed=False, confidence=0.8, degraded=()):
    return MethodResult(
        method=method,
        available=available,
        confidence=confidence,
        imputed=0.4 if imputed else None,
        degraded=tuple(degraded),
    )


def test_method_result_serializes_contract_and_clamps_confidence():
    result = MethodResult(
        method="token_holder_p_f",
        available=True,
        raw=12.4,
        vertical_percentile=35.0,
        horizontal_percentile=28.0,
        confidence=1.7,
        provenance="defillama.fees_uniswap",
        degraded=["stale_input"],
    )

    payload = result.to_dict()

    assert payload["schema"] == "valuation_v2.method.v1"
    assert payload["method"] == "token_holder_p_f"
    assert payload["confidence"] == 1.0
    assert payload["available"] is True
    assert payload["provenance"] == "defillama.fees_uniswap"
    assert payload["degraded"] == ["stale_input"]
    assert payload["residual_pct"] is None


def test_percentile_rank_requires_minimum_history_and_handles_inversion():
    assert percentile_rank([1, 2, 3, 4], 3, min_samples=4) == 75.0
    assert percentile_rank([1, 2, 3], 3, min_samples=4) is None
    assert percentile_rank([], 1, min_samples=1) is None
    # 越小越便宜的倍数，分位越低越低估；reverse 用于收益率等反向指标。
    assert percentile_rank([1, 2, 3, 4], 3, min_samples=4, reverse=True) == 25.0


def test_registry_uses_registered_group_and_asset_class_fallback():
    assert "token_holder_p_f" in registry_for("crypto.defi")
    assert registry_for("crypto.l1_major")["nvt"] == 0.40
    assert registry_for("etf.sector_semis")["flow"] == 0.50
    assert registry_for("unknown.group") == {}
    assert METHOD_WEIGHTS["crypto.defi"]["quality"] == 0.15


def test_unavailable_methods_zeroed_and_remaining_weights_normalized():
    methods = [
        _result("token_holder_p_f"),
        _result("residual_p_f", False, degraded=("insufficient_history",)),
        _result("mc_tvl", False),
        _result("quality", False, degraded=("quality_missing",)),
        _result("vertical_mc"),
    ]

    resolution = resolve_weights("crypto.defi", methods)

    # residual .20、mc_tvl .20、quality .15 回并主 P/F .35；vertical .10 保留。
    assert resolution["weights"]["token_holder_p_f"] == pytest.approx(0.90)
    assert resolution["weights"]["vertical_mc"] == pytest.approx(0.10)
    assert resolution["weights"]["residual_p_f"] == 0.0
    assert resolution["weights"]["mc_tvl"] == 0.0
    assert resolution["weights"]["quality"] == 0.0
    assert resolution["real_weight_ratio"] == 1.0
    assert resolution["composite_allowed"] is True


def test_unconfigured_available_method_does_not_gain_weight():
    methods = [_result("token_holder_p_f"), _result("unknown_method")]
    resolution = resolve_weights("crypto.defi", methods)
    assert resolution["weights"]["token_holder_p_f"] == 1.0
    assert "unknown_method" not in resolution["weights"]


def test_no_real_method_or_real_weight_below_half_blocks_composite():
    only_imputed = [
        _result("token_holder_p_f", imputed=True, confidence=0.3),
        _result("vertical_mc", imputed=True, confidence=0.3),
    ]
    resolution = resolve_weights("crypto.defi", only_imputed)
    assert resolution["real_weight_ratio"] == 0.0
    assert resolution["composite_allowed"] is False
    assert "no_real_method" in resolution["blockers"]

    mixed = [
        _result("token_holder_p_f", imputed=True),
        _result("mc_tvl", imputed=True),
        _result("quality", imputed=True),
        _result("vertical_mc"),
    ]
    # 只有 vertical .10 为真实方法，其余补维；真实权重 <50%。
    resolution = resolve_weights("crypto.defi", mixed, allow_imputed=True)
    assert resolution["real_weight_ratio"] < 0.5
    assert resolution["composite_allowed"] is False


def test_imputed_contribution_capped_at_thirty_percent():
    methods = [
        _result("token_holder_p_f"),
        _result("residual_p_f", imputed=True),
        _result("mc_tvl", imputed=True),
        _result("quality"),
        _result("vertical_mc"),
    ]
    resolution = resolve_weights("crypto.defi", methods, allow_imputed=True)
    assert resolution["imputed_weight_ratio"] <= 0.30
    assert "imputed_weight_capped" in resolution["degraded"]


def test_stale_method_is_treated_unavailable():
    methods = [
        _result("token_holder_p_f", degraded=("stale_input",)),
        _result("vertical_mc"),
    ]
    resolution = resolve_weights("crypto.defi", methods)
    assert resolution["weights"]["token_holder_p_f"] == 0.0
    assert resolution["weights"]["vertical_mc"] == 1.0
