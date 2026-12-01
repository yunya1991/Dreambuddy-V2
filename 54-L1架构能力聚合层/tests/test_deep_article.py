# -*- coding: utf-8 -*-
"""SPEC-54e v0.4：深度文章维度与展示性可用性测试（纯函数，无 I/O）。"""

from __future__ import annotations

from l1agg.availability import evaluate
from l1agg.suggest import generate_candidates, rank_candidates

NOW = 1_790_000_000
DAY = 86400


def _availability(**overrides):
    base = {
        "price": "ready",
        "compare": "ready",
        "correlation": "ready",
        "persistence": "ready",
        "news": "ready",
        "fundamental": "ready",
        "event": "ready",
        "series": "ready",
        "deep_article": "ready",
    }
    base.update(overrides)
    return base


def _cands(availability=None, current=None):
    return generate_candidates(
        "ETH",
        current=current or {"intent": "price_query", "entity": "ETH"},
        availability=availability or _availability(),
        peer="BTC",
    )


def test_deep_article_availability_ready_stale_missing():
    assert (
        evaluate(
            {"deep_article": {"has_recent_article": True, "newest_ts": NOW - 2 * DAY}},
            now_ts=NOW,
        )["deep_article"]
        == "ready"
    )
    assert (
        evaluate(
            {"deep_article": {"has_recent_article": False, "newest_ts": NOW - 45 * DAY}},
            now_ts=NOW,
        )["deep_article"]
        == "stale"
    )
    assert (
        evaluate(
            {"deep_article": {"has_recent_article": False, "newest_ts": NOW - 120 * DAY}},
            now_ts=NOW,
        )["deep_article"]
        == "missing"
    )
    assert (
        evaluate({"deep_article": {"has_recent_article": False}}, now_ts=NOW)["deep_article"]
        == "missing"
    )
    assert (
        evaluate(
            {"deep_article": {"has_recent_article": True, "degraded": True}},
            now_ts=NOW,
        )["deep_article"]
        == "missing"
    )


def test_deep_article_candidate_generated_with_label():
    found = [c for c in _cands() if c["dimension"] == "deep_article"]
    assert found
    chip = found[0]
    assert chip["intent"] == "deep_article_search"
    assert chip["query"] == "以太坊深度文章"
    assert "深度文章" in chip["label"]


def test_deep_article_missing_not_generated():
    cands = _cands(_availability(deep_article="missing"))
    assert all(c["dimension"] != "deep_article" for c in cands)


def test_deep_article_base_edge_deduped_with_derived_edge():
    found = [c for c in _cands() if c["dimension"] == "deep_article"]
    assert len(found) == 1
    assert found[0]["hop"] == 0


def test_subject_mode_deep_article_points_to_subject():
    cands = generate_candidates(
        "",
        current={"intent": "data_query", "entity": "美股"},
        availability={"news": "ready", "deep_article": "ready"},
        subject="美股",
    )
    chip = [c for c in cands if c["dimension"] == "deep_article"]
    assert chip
    assert chip[0]["entity"] == "美股"
    assert chip[0]["query"] == "美股深度文章"


def test_rank_excludes_missing_deep_article():
    cands = _cands(_availability(deep_article="missing"))
    out = rank_candidates(cands, current={"intent": "price_query", "entity": "ETH"}, limit=10)
    assert all(c["dimension"] != "deep_article" for c in out)
