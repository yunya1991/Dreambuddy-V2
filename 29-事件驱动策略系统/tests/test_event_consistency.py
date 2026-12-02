"""事件极性/一致性/方向增强测试（P0）。

覆盖：
    * -1..1 与 0..1 分数归一化；
    * 极性标签边界；
    * type_polarity / polarity_market 两个一致性；
    * 29 执行 vs 42/50 增强的动作表；
    * direction_bias 不自动反向。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from event_driven.event_consistency import (  # noqa: E402
    aggregate_polarity_by_bucket,
    build_event_polarity,
    compute_direction_bias,
    consistency_action,
    normalize_score,
    polarity_market_consistency,
    type_polarity_consistency,
)


def test_aggregate_polarity_by_bucket_confidence_weighted():
    rows = [
        {
            "asset_class": "crypto_l1l2",
            "event_polarity": {"score": 0.9, "confidence": 0.8, "source": "finbert"},
        },
        {
            "asset_class": "crypto_l1l2",
            "event_polarity": {"score": 0.5, "confidence": 0.2, "source": "finbert"},
        },
        {
            "asset_class": "us_index",
            "event_polarity": {"score": 0.1, "confidence": 0.5, "source": "rule"},
        },
        {"asset_class": "unknown_bucket"},
        {"asset_class": "macro", "event_polarity": {"score": None}},
    ]
    result = aggregate_polarity_by_bucket(rows)
    crypto = result["crypto_l1l2"]
    assert crypto["score"] == pytest.approx(0.82)
    assert crypto["label"] == "bullish"
    assert crypto["confidence"] == pytest.approx(0.5)
    assert crypto["source"] == "finbert"
    assert crypto["n"] == 2
    assert result["us_index"]["label"] == "bearish"
    assert "unknown_bucket" not in result
    assert "macro" not in result


def test_aggregate_polarity_by_bucket_marks_mixed_source():
    rows = [
        {
            "asset_class": "us_index",
            "event_polarity": {"score": 0.7, "confidence": 1.0, "source": "a"},
        },
        {
            "asset_class": "us_index",
            "event_polarity": {"score": 0.7, "confidence": 1.0, "source": "b"},
        },
    ]
    assert aggregate_polarity_by_bucket(rows)["us_index"]["source"] == "mixed"


def test_normalize_score_supports_both_scales():
    assert normalize_score(-1.0, scale="minus_one_to_one") == 0.0
    assert normalize_score(0.0, scale="minus_one_to_one") == 0.5
    assert normalize_score(1.0, scale="minus_one_to_one") == 1.0
    assert normalize_score(0.0, scale="zero_to_one") == 0.0
    assert normalize_score(0.7, scale="zero_to_one") == 0.7
    assert normalize_score(None) == 0.5
    # auto 无法区分 0 的量纲，按中性兜底。
    assert normalize_score(0.0) == 0.5


def test_polarity_label_uses_neutral_band():
    assert build_event_polarity(0.8).label == "bullish"
    assert build_event_polarity(0.2).label == "bearish"
    assert build_event_polarity(0.5).label == "neutral"
    assert build_event_polarity(None).label == "unknown"
    assert build_event_polarity(0.0, scale="zero_to_one").label == "bearish"


def test_type_polarity_consistency():
    bullish = build_event_polarity(0.8)
    bearish = build_event_polarity(0.2)
    neutral = build_event_polarity(0.5)
    assert type_polarity_consistency(1, bullish) == "aligned"
    assert type_polarity_consistency(1, bearish) == "opposed"
    assert type_polarity_consistency(0, bullish) == "type_neutral"
    assert type_polarity_consistency(1, neutral) == "polarity_neutral"
    assert type_polarity_consistency(None, bullish) == "unknown"


def test_polarity_market_consistency():
    bullish = build_event_polarity(0.8)
    neutral = build_event_polarity(0.5)
    assert polarity_market_consistency(bullish, 1) == "aligned"
    assert polarity_market_consistency(bullish, -1) == "opposed"
    assert polarity_market_consistency(bullish, 0) == "market_unconfirmed"
    assert polarity_market_consistency(neutral, 1) == "polarity_neutral"


def test_execution_action_is_conservative_for_high_tier_conflict():
    assert consistency_action(5, "opposed", consumer="execution") == "allow_new_veto"
    assert consistency_action(4, "opposed", consumer="execution") == "no_new_position"
    assert consistency_action(2, "opposed", consumer="execution") == "skip_new_veto"
    assert consistency_action(5, "aligned", consumer="execution") == "allow_new_veto"


def test_enhancement_action_never_auto_reverses():
    assert consistency_action(5, "aligned", consumer="enhancement") == "full"
    assert consistency_action(5, "opposed", consumer="enhancement") == "shrink"
    assert consistency_action(5, "polarity_neutral", consumer="enhancement") == "type_only"
    assert consistency_action(5, "market_unconfirmed", consumer="enhancement") == "none"


def test_direction_bias_shrinks_on_conflict_but_keeps_type_sign():
    aligned = compute_direction_bias(
        1, build_event_polarity(0.9), scope_weight=1.0, state="aligned"
    )
    opposed = compute_direction_bias(
        1, build_event_polarity(0.1), scope_weight=1.0, state="opposed"
    )
    assert 0 < opposed.bias < aligned.bias
    assert opposed.components["polarity_direction"] < 0


def test_direction_bias_without_type_uses_polarity_only():
    result = compute_direction_bias(
        0, build_event_polarity(0.9), scope_weight=1.0, state="type_neutral"
    )
    assert 0 < result.bias <= 1
    assert result.components["type_direction"] == 0
