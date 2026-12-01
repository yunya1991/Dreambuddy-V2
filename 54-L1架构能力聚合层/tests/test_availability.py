# -*- coding: utf-8 -*-
"""SPEC-54e §4.4：可用性门控纯函数测试（注入事实，禁止 I/O）。"""

from __future__ import annotations

import pytest
from l1agg.availability import DIMENSIONS, evaluate

HOUR = 3600
DAY = 24 * HOUR
NOW = 1_790_000_000


def test_all_missing_when_facts_empty():
    out = evaluate({}, now_ts=NOW)
    assert set(out) == set(DIMENSIONS)
    assert set(out.values()) == {"missing"}


def test_prediction_market_availability_uses_injected_quality_facts():
    assert (
        evaluate({"prediction_market": {"non_empty": True, "degraded": False}}, now_ts=NOW)[
            "prediction_market"
        ]
        == "ready"
    )
    assert (
        evaluate({"prediction_market": {"non_empty": True, "degraded": True}}, now_ts=NOW)[
            "prediction_market"
        ]
        == "stale"
    )
    assert (
        evaluate({"prediction_market": {"non_empty": False}}, now_ts=NOW)["prediction_market"]
        == "missing"
    )


def test_news_fresh_ready():
    out = evaluate({"news": {"mtime_ts": NOW - HOUR, "non_empty": True}}, now_ts=NOW)
    assert out["news"] == "ready"


def test_news_stale_and_missing_by_age():
    stale = evaluate({"news": {"mtime_ts": NOW - 30 * HOUR, "non_empty": True}}, now_ts=NOW)
    assert stale["news"] == "stale"

    expired = evaluate({"news": {"mtime_ts": NOW - 48 * HOUR, "non_empty": True}}, now_ts=NOW)
    assert expired["news"] == "missing"

    empty = evaluate({"news": {"mtime_ts": NOW - HOUR, "non_empty": False}}, now_ts=NOW)
    assert empty["news"] == "missing"


def test_correlation_requires_exists_and_status():
    assert evaluate({"correlation": {"exists": True}}, now_ts=NOW)["correlation"] == "ready"
    assert evaluate({"correlation": {"exists": False}}, now_ts=NOW)["correlation"] == "missing"
    assert (
        evaluate({"correlation": {"exists": True, "status": "rejected"}}, now_ts=NOW)["correlation"]
        == "missing"
    )
    stale = evaluate({"correlation": {"exists": True, "eval_at": NOW - 8 * DAY}}, now_ts=NOW)
    assert stale["correlation"] == "stale"


def test_leader_resolved_dimensions_and_min_n():
    facts = {
        "price": {"resolved": True},
        "compare": {"resolved": True, "min_n_ok": True},
        "persistence": {"resolved": True},
    }
    out = evaluate(facts, now_ts=NOW)
    assert out["price"] == "ready"
    assert out["compare"] == "ready"
    assert out["persistence"] == "ready"

    assert evaluate({"price": {"resolved": False}}, now_ts=NOW)["price"] == "missing"
    assert (
        evaluate({"compare": {"resolved": True, "min_n_ok": False}}, now_ts=NOW)["compare"]
        == "missing"
    )


def test_fundamental_event_default_missing_and_threshold():
    out = evaluate({}, now_ts=NOW)
    assert out["fundamental"] == "missing"
    assert out["event"] == "missing"

    fresh = evaluate(
        {"fundamental": {"mtime_ts": NOW - 2 * DAY}, "event": {"mtime_ts": NOW - DAY}},
        now_ts=NOW,
    )
    assert fresh["fundamental"] == "ready"
    assert fresh["event"] == "ready"

    expired = evaluate({"fundamental": {"mtime_ts": NOW - 10 * DAY}}, now_ts=NOW)
    assert expired["fundamental"] == "missing"


def test_series_resolved_flag():
    assert evaluate({"series": {"resolved": True}}, now_ts=NOW)["series"] == "ready"
    assert evaluate({"series": {"resolved": False}}, now_ts=NOW)["series"] == "missing"


def test_clock_injection_changes_verdict_without_io():
    facts = {"news": {"mtime_ts": NOW - 20 * HOUR, "non_empty": True}}
    assert evaluate(facts, now_ts=NOW)["news"] == "ready"
    # 同一份事实，仅推进时钟 10h（到期 30h）→ 变为 stale，证明时间由调用方注入、无隐藏时钟
    assert evaluate(facts, now_ts=NOW + 10 * HOUR)["news"] == "stale"


def test_anomalous_facts_never_raise():
    bad = {
        "news": {"mtime_ts": "not-a-number", "non_empty": True},
        "correlation": "oops",
        "price": None,
        "fundamental": {"mtime_ts": None},
    }
    out = evaluate(bad, now_ts=NOW)
    assert set(out) == set(DIMENSIONS)
    assert out["news"] == "missing"
    assert out["correlation"] == "missing"
    assert out["price"] == "missing"
    assert out["fundamental"] == "missing"


def test_stale_days_is_parameterized():
    facts = {"fundamental": {"mtime_ts": NOW - 5 * DAY}}
    assert evaluate(facts, now_ts=NOW, stale_days=7)["fundamental"] == "ready"
    assert evaluate(facts, now_ts=NOW, stale_days=3)["fundamental"] == "missing"


def test_wilson_low_sample_downgrades_ready_to_stale():
    # 低样本 ready（2/30）→ Wilson 下界 < 0.5 → stale
    low = evaluate({"price": {"resolved": True, "observations": 2, "expected": 30}}, now_ts=NOW)
    assert low["price"] == "stale"
    # 满样本（30/30）→ 保持 ready
    full = evaluate({"price": {"resolved": True, "observations": 30, "expected": 30}}, now_ts=NOW)
    assert full["price"] == "ready"
    # 未注入样本量 → 不降级
    none = evaluate({"price": {"resolved": True}}, now_ts=NOW)
    assert none["price"] == "ready"


def test_wilson_uses_mers_not_local_formula():
    # AC17：降级判据必须调用 l1agg.mers.wilson_lower_bound，suggest.py 不得复刻公式
    import inspect

    import l1agg.availability as availability
    import l1agg.suggest as suggest

    assert "wilson_lower_bound" in inspect.getsource(availability)
    assert "wilson" not in inspect.getsource(suggest).lower()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
