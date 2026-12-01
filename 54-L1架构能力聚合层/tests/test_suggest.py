# -*- coding: utf-8 -*-
"""SPEC-54e P0：确定性联想推荐纯函数测试（RRF + MMR + IDF）。"""

from __future__ import annotations

import hashlib
import json

import pytest
from l1agg.suggest import (
    DEFAULT_LIMIT,
    build_suggestions,
    escalation_candidate,
    generate_candidates,
    rank_candidates,
)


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
    }
    base.update(overrides)
    return base


def _cands(availability=None, derived=None, current=None):
    return generate_candidates(
        "ETH",
        current=current or {"intent": "persistence_strength", "entity": "ETH"},
        derived=derived or {},
        availability=availability or _availability(),
        peer="BTC",
        leader="BTC",
    )


def _canonical(items):
    return json.dumps(items, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def test_subject_mode_only_market_dims():
    """美股主题在仅有新闻/事件可用时：围绕龙头池，不出现 BTC/ETH。"""
    cands = generate_candidates(
        "",
        current={"intent": "data_query", "entity": "美股"},
        availability={"news": "ready", "event": "ready"},
        subject="美股",
    )
    assert {c["dimension"] for c in cands} == {"news"}
    assert {c["entity"] for c in cands} <= {"NVDA", "AAPL", "MSFT"}
    assert all("BTC" not in c["label"] and "ETH" not in c["label"] for c in cands)


def test_stock_subject_full_pool_includes_compare_and_ranking():
    avail = {
        "news": "ready",
        "event": "ready",
        "compare": "ready",
        "persistence": "ready",
        "ranking": "ready",
        "calendar": "ready",
        "macro": "ready",
    }
    cands = generate_candidates(
        "",
        current={"intent": "event_listing", "entity": "美股"},
        availability=avail,
        subject="美股",
    )
    dims = {c["dimension"] for c in cands}
    assert {"compare", "persistence", "ranking", "calendar", "macro"} <= dims
    labels = " ".join(str(c["label"]) for c in cands)
    assert "龙头排名" in labels
    assert "经济日历" in labels
    assert "CPI" in labels
    out = rank_candidates(cands, current={"intent": "event_listing", "entity": "美股"}, limit=3)
    assert len(out) == 3
    assert all("BTC" not in c["label"] and "ETH" not in c["label"] for c in out)


def test_macro_subject_offers_calendar_and_cpi():
    cands = generate_candidates(
        "",
        current={"intent": "data_query", "entity": "宏观"},
        availability={"calendar": "ready", "macro": "ready"},
        subject="宏观",
    )
    assert {c["dimension"] for c in cands} == {"calendar", "macro"}
    assert all(c["intent"] in {"calendar_event", "metric_series"} for c in cands)


def test_macro_subject_news_points_to_us_stocks():
    """宏观落点是美股：新闻维度只指向美股主题，不出现 BTC/ETH。"""
    cands = generate_candidates(
        "",
        current={"intent": "calendar_event", "entity": "宏观"},
        availability={"calendar": "ready", "macro": "ready", "news": "ready"},
        subject="宏观",
    )
    news = [c for c in cands if c["dimension"] == "news"]
    assert len(news) == 1
    assert news[0]["entity"] == "美股"
    labels = " ".join(str(c["label"]) for c in cands)
    assert "BTC" not in labels and "ETH" not in labels


def test_subject_mode_respects_missing_news():
    cands = generate_candidates(
        "",
        current={"intent": "event_listing", "entity": "美股"},
        availability={"news": "missing", "calendar": "ready"},
        subject="美股",
    )
    assert [c["dimension"] for c in cands] == ["calendar"]


def test_prediction_market_candidate_requires_event_context():
    event = generate_candidates(
        "BTC",
        current={"intent": "event_listing", "entity": "BTC"},
        availability={"prediction_market": "ready"},
    )
    assert len(event) == 1
    assert event[0]["intent"] == "prediction_market_search"
    assert event[0]["dimension"] == "prediction_market"
    assert event[0]["query"] == "BTC 相关预测市场"

    for intent in ("price_query", "technical_indicator", "risk_control"):
        assert (
            generate_candidates(
                "BTC",
                current={"intent": intent, "entity": "BTC"},
                availability={"prediction_market": "ready"},
            )
            == []
        )


def test_generate_candidates_filters_missing_dimension():
    cands = _cands(availability=_availability(news="missing"))
    assert all(c["dimension"] != "news" for c in cands)
    assert cands, "至少应有价格/相关性等基础候选"


def test_rank_excludes_current_and_asked():
    cands = _cands()
    out = rank_candidates(
        cands,
        current={"intent": "persistence_strength", "entity": "ETH"},
        asked=[("price_query", "ETH")],
        limit=3,
    )
    got = {(c["intent"], c["entity"]) for c in out}
    assert ("persistence_strength", "ETH") not in got
    assert ("price_query", "ETH") not in got


def test_rank_limit_and_dimension_diversity():
    out = rank_candidates(
        _cands(), current={"intent": "price_query", "entity": "ETH"}, asked=[], limit=3
    )
    assert len(out) <= DEFAULT_LIMIT
    assert len({c["dimension"] for c in out}) >= 2


def test_normalized_score_range_and_rounding():
    out = rank_candidates(_cands(), current={"intent": "x", "entity": "NONE"}, asked=[], limit=3)
    for c in out:
        # 归一化后的 RRF 分数落在 (0, 1]，最高分为 1.0
        assert 0 < c["score"] <= 1.0
        assert c["score"] == round(c["score"], 6)
    assert out[0]["score"] == 1.0


def test_deterministic_tie_break():
    cands = _cands()
    a = rank_candidates(cands, current={"intent": "x", "entity": "NONE"}, asked=[], limit=3)
    b = rank_candidates(
        list(reversed(cands)), current={"intent": "x", "entity": "NONE"}, asked=[], limit=3
    )
    assert _canonical(a) == _canonical(b)


def test_byte_level_stable_hash():
    cands = _cands()
    a = rank_candidates(cands, current={"intent": "x", "entity": "NONE"}, asked=[], limit=3)
    b = rank_candidates(cands, current={"intent": "x", "entity": "NONE"}, asked=[], limit=3)
    assert (
        hashlib.sha256(_canonical(a).encode()).hexdigest()
        == hashlib.sha256(_canonical(b).encode()).hexdigest()
    )


def test_idf_degenerate_when_dimensions_uniform():
    # 只开 4 个维度且各一条（compare 关闭 → 不产生换实体边），idf_norm 全等
    av = {
        "price": "ready",
        "correlation": "ready",
        "persistence": "ready",
        "news": "ready",
    }
    # 用无对应维度的 current，避免触发「同维度换实体」而打散维度均匀性
    cands = _cands(availability=av, current={"intent": "x", "entity": "NONE"})
    from collections import Counter

    counts = Counter(c["dimension"] for c in cands)
    assert set(counts.values()) == {1}
    out = rank_candidates(cands, current={"intent": "x", "entity": "NONE"}, asked=[], limit=3)
    assert len(out) == 3


def test_entity_swap_candidate_present():
    cands = _cands()
    swaps = [c for c in cands if c.get("swap") is True]
    assert len(swaps) == 1
    assert swaps[0]["entity"] == "BTC"


def test_derive_series_from_correlation():
    cands = _cands(derived={"top_metric": "恐惧贪婪指数"})
    derived_series = [
        c for c in cands if c["dimension"] == "series" and c["entity"] == "恐惧贪婪指数"
    ]
    assert derived_series, "相关性 Top1 应派生指标序列候选"
    assert derived_series[0]["hop"] == 1
    assert "近 30 日" in derived_series[0]["label"]


def test_escalation_contract_and_stability():
    a = escalation_candidate(
        reason="l1_no_executor", question="帮我做个组合再平衡", entity="ETH", has_model=True
    )
    b = escalation_candidate(
        reason="l1_no_executor", question="帮我做个组合再平衡", entity="ETH", has_model=True
    )
    assert a == b
    assert a["kind"] == "escalate_l2"
    assert a["l1_reason"] == "l1_no_executor"
    assert a["dimension"] == "escalation"
    assert a["availability"] == "requires_model"
    assert a["id"].startswith("esc:l1_no_executor:")

    no_model = escalation_candidate(reason="l1_no_executor", question="q", has_model=False)
    assert no_model["availability"] == "requires_model"
    assert no_model["action"]["type"] == "configure_model"


def test_build_suggestions_end_to_end():
    out = build_suggestions(
        "ETH",
        current={"intent": "persistence_strength", "entity": "ETH"},
        asked=[("price_query", "ETH")],
        derived={"top_metric": "恐惧贪婪指数"},
        availability=_availability(),
        peer="BTC",
        leader="BTC",
        limit=3,
    )
    assert 0 < len(out) <= 3
    ids = [c["id"] for c in out]
    assert len(ids) == len(set(ids))


# ---- AC2：asked 顺序无关（禁止裸 set 迭代导致顺序敏感） ----
def test_asked_order_does_not_change_output():
    a = rank_candidates(
        _cands(),
        current={"intent": "x", "entity": "NONE"},
        asked=[("price_query", "ETH"), ("event_listing", "ETH")],
        limit=3,
    )
    b = rank_candidates(
        _cands(),
        current={"intent": "x", "entity": "NONE"},
        asked=[("event_listing", "ETH"), ("price_query", "ETH")],
        limit=3,
    )
    assert _canonical(a) == _canonical(b)


# ---- AC6：决策路径无模型调用（源码不得引入模型客户端） ----
def test_no_model_client_in_suggest_module():
    import inspect

    import l1agg.suggest as suggest

    src = inspect.getsource(suggest).lower()
    for token in ("openai", "anthropic", "requests.", "httpx", "llm.", "chat.completion"):
        assert token not in src


# ---- AC13：escalation 只带原始问题与公开实体，不拼接凭证 ----
def test_escalation_query_is_original_without_secrets():
    q = "帮我做个组合再平衡"
    esc = escalation_candidate(reason="l1_no_executor", question=q, entity="ETH")
    assert esc["query"] == q
    blob = json.dumps(esc, ensure_ascii=False).lower()
    for token in ("api_key", "apikey", "私钥", "secret", "password", "token="):
        assert token not in blob


# ---- AC14：三路名次按字典序确定；RRF 基础名次随分值单调 ----
def _manual_candidate(cid, entity, dimension="price", intent="price_query"):
    return {
        "id": cid,
        "kind": "next_question",
        "intent": intent,
        "dimension": dimension,
        "entity": entity,
        "label": "x",
        "query": "q",
        "reason": "r",
        "hop": 0,
        "availability": "ready",
        "availability_score": 1.0,
        "novelty_base": 1.0,
        "evidence_ref": "test:manual",
    }


def test_tie_break_lexicographic_on_entity():
    # 同维度同分：并列按 (intent, entity, id) 字典序，entity 优先于 id
    cands = [
        _manual_candidate("sug:1", "C"),
        _manual_candidate("sug:2", "B"),
        _manual_candidate("sug:3", "A"),
    ]
    out = rank_candidates(cands, current={"intent": "x", "entity": "NONE"}, asked=[], limit=3)
    assert [c["entity"] for c in out] == ["A", "B", "C"]


def test_rank_list_is_monotonic():
    from l1agg.suggest import _rank_list

    pool = [
        {"id": "a", "relevance": 1.0, "entity": "A", "intent": "i"},
        {"id": "b", "relevance": 0.5, "entity": "B", "intent": "i"},
        {"id": "c", "relevance": 0.5, "entity": "C", "intent": "i"},
    ]
    ranks = _rank_list(pool, "relevance")
    assert ranks["a"] == 1  # 分值最高 → 名次 1
    assert ranks["b"] == 2 and ranks["c"] == 3  # 同分按字典序


# ---- AC15：SUGGEST_SCORER 两模式均返回合法契约 ----
def test_linear_scorer_contract():
    out = rank_candidates(
        _cands(), current={"intent": "x", "entity": "NONE"}, asked=[], limit=3, scorer="linear"
    )
    assert 0 < len(out) <= 3
    for c in out:
        for key in ("id", "intent", "entity", "label", "query", "reason", "score"):
            assert key in c
        assert 0 < c["score"] <= 1.0


# ---- AC19：纯函数 1000 次 p95 ≤ 15ms ----
def test_p95_latency_under_15ms():
    import time

    cands = _cands()
    samples = []
    for _ in range(1000):
        start = time.perf_counter()
        rank_candidates(cands, current={"intent": "x", "entity": "NONE"}, asked=[], limit=3)
        samples.append((time.perf_counter() - start) * 1000.0)
    samples.sort()
    p95 = samples[int(len(samples) * 0.95) - 1]
    assert p95 <= 15.0, f"p95={p95:.3f}ms"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
