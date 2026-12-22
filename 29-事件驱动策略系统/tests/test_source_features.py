"""source_features 来源门四维特征单测（P1）。

口径：只用事件自身字段，缺失一律落中性 0；不按 event_type 反推 actor。
"""

from __future__ import annotations

import math

from event_driven.source_features import (
    NEUTRAL_VALUES,
    SOURCE_FEATURE_NAMES,
    aggregate_source_features,
    extract_source_features,
)


def test_extract_full_event():
    event = {
        "importance": 80.0,
        "credibility": 0.6426,
        "source_count": 2,
        "actor": "美联储",
    }
    out = extract_source_features(event)
    assert out["src_importance"] == 0.8
    assert out["src_credibility"] == 0.6426
    assert out["src_source_count_log"] == math.log1p(2)
    assert out["src_actor_known"] == 1.0
    assert set(out) == set(SOURCE_FEATURE_NAMES)


def test_extract_missing_falls_back_to_neutral():
    out = extract_source_features({})
    assert out == NEUTRAL_VALUES


def test_actor_from_tags():
    out = extract_source_features({"tags": {"actor": "白宫"}})
    assert out["src_actor_known"] == 1.0


def test_values_are_clamped():
    out = extract_source_features({"importance": 150, "credibility": 1.5})
    assert out["src_importance"] == 1.0
    assert out["src_credibility"] == 1.0


def test_non_numeric_fields_are_neutral():
    out = extract_source_features({"importance": "高", "credibility": None, "source_count": "多"})
    assert out == NEUTRAL_VALUES


def test_source_count_zero_is_log1p_zero():
    out = extract_source_features({"source_count": 0})
    assert out["src_source_count_log"] == 0.0


def test_aggregate_takes_max_and_any_actor():
    events = [
        {"importance": 40.0, "credibility": 0.3, "source_count": 1},
        {"importance": 80.0, "credibility": 0.7, "source_count": 3, "actor": "白宫"},
    ]
    out = aggregate_source_features(events)
    assert out["src_importance"] == 0.8
    assert out["src_credibility"] == 0.7
    assert out["src_source_count_log"] == math.log1p(3)
    assert out["src_actor_known"] == 1.0


def test_aggregate_empty_is_neutral():
    assert aggregate_source_features([]) == NEUTRAL_VALUES
    assert aggregate_source_features([None, "x"]) == NEUTRAL_VALUES
