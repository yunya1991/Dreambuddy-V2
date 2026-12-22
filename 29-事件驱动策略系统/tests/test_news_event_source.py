"""test_news_event_source.py — P0-1 RED：新闻轨聚合（news_shock）

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.1 / §5.2
依赖: event_driven/event_asset_matrix.py（已实现）

被测模块（尚未实现）: event_driven/news_event_source.py

契约:
    NewsEventSource(path=None, *, window_h=24, min_importance=60.0,
                     min_corroboration=0.815, heat_ref=3.0)
    .aggregate(items, *, now=None) -> NewsTrack
    .load(*, now=None) -> NewsTrack
    .sentiment_for_symbol(track, symbol) -> float ∈ [0,1]

    NewsTarget: asset_class, direction("long"/"short"/"neutral"), strength∈[0,1],
                score∈[-1,1], heat∈[0,1], symbols, event_ids
    NewsTrack : targets(dict[bucket, NewsTarget]), symbol_hits(dict[symbol, int]),
                sentiment_score∈[0,1], as_of, degraded, degraded_reason,
                tighten_event_ids

聚合口径（§5.1）:
    w_i    = (importance/100) × corroboration
    s_i(c) = sign_i(c) / 2
    S_c    = Σ(w_i·s_i) / Σ(w_i)      # sign=0 的桶不进入分母
    heat_c = min(1, Σ(w_i) / HEAT_REF)
    S0_c   = |S_c| × heat_c
    direction: |S|>0.15 才判 long/short，否则 neutral
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.news_event_source as m

    return m


def _news(
    *,
    event_id: str = "EV-1",
    title: str = "美联储宣布降息25个基点",
    event_type: str = "macro.monetary.rate_decision",
    topic: str = "rates_policy",
    importance: float = 90.0,
    corroboration: float = 1.0,
    scope: str = "macro",
    symbols: list[str] | None = None,
    published_at: str = "2026-11-30T04:00:00Z",
) -> dict:
    return {
        "event_id": event_id,
        "title": title,
        "event_type": event_type,
        "topic": topic,
        "scope": scope,
        "symbols": symbols if symbols is not None else ["US500"],
        "importance": importance,
        "parts": {"source": 0.8, "corroboration": corroboration},
        "published_at": published_at,
        "sentiment": {"score": -0.8, "label": "利空"},
    }


def _aggregate(items):
    return _mod().NewsEventSource().aggregate(items, now=NOW)


# ================================================================
# A. 空数据 / 降级
# ================================================================


def test_empty_items_produce_no_targets():
    track = _aggregate([])
    assert track.targets == {}
    assert track.symbol_hits == {}
    assert track.sentiment_score == 0.5
    assert track.degraded is False


def test_load_missing_file_degrades():
    track = _mod().NewsEventSource("/tmp/__no_such_hot_news_29__.json").load(now=NOW)
    assert track.degraded is True
    assert track.targets == {}
    assert track.sentiment_score == 0.5


# ================================================================
# B. 宏观广播：按类别定向
# ================================================================


def test_macro_broadcast_directions():
    track = _aggregate([_news()])  # 降息 → easing
    assert set(track.targets.keys()) >= {
        "us_index",
        "us_stock",
        "rates_credit",
        "fx",
        "precious_metal",
        "crypto_l1l2",
        "crypto_l3l4",
    }
    assert track.targets["us_index"].direction == "long"
    assert track.targets["crypto_l1l2"].direction == "long"
    # 降息利空美元（fx 为 DXY）
    assert track.targets["fx"].direction == "short"
    for target in track.targets.values():
        assert 0.0 <= target.strength <= 1.0
        assert -1.0 <= target.score <= 1.0
        assert 0.0 <= target.heat <= 1.0


def test_geopolitical_is_tighten_only_without_direction():
    """2026-12-22：geopolitical_conflict 整族只收紧不产方向（超额收益回放证明无信息）。"""
    war = _news(
        event_id="EV-WAR",
        title="中东爆发战争，空袭升级",
        event_type="geo.conflict.war",
        topic="geopolitics",
        importance=88.0,
    )
    track = _aggregate([war])
    assert track.targets == {}


def test_trade_policy_escalation_class_directions():
    tariff = _news(
        event_id="EV-TARIFF",
        title="美国宣布对华加征关税，贸易战升级",
        event_type="trade.policy.tariff",
        topic="trade_policy",
        importance=88.0,
    )
    track = _aggregate([tariff])
    assert track.targets["precious_metal"].direction == "long"
    assert track.targets["energy"].direction == "short"
    assert track.targets["crypto_l1l2"].direction == "short"
    assert track.targets["crypto_l3l4"].direction == "short"


def test_more_corroborated_news_raises_strength():
    one = _news(event_id="EV-1", importance=80.0)
    two = _news(event_id="EV-2", importance=80.0)
    s1 = _aggregate([one]).targets["crypto_l1l2"].strength
    s2 = _aggregate([one, two]).targets["crypto_l1l2"].strength
    assert s2 >= s1
    assert s1 > 0


# ================================================================
# C. 边界：sign=0 不波及、个股不外溢、只收紧
# ================================================================


def test_sign_zero_bucket_not_affected():
    """半导体个股发布事件只落在 NVDA，不产生加密/黄金类别 target。"""
    item = _news(
        event_id="EV-NVDA",
        title="英伟达发布新一代芯片",
        event_type="tech.semiconductor.launch",
        topic="tech_ai",
        scope="single",
        symbols=["NVDA"],
    )
    track = _aggregate([item])
    assert "crypto_l1l2" not in track.targets
    assert "precious_metal" not in track.targets
    assert track.symbol_hits.get("NVDA") == 1


def test_single_scope_earnings_does_not_spill():
    item = _news(
        event_id="EV-EARN",
        title="英伟达财报不及预期",
        event_type="corporate.earnings.release",
        topic="earnings",
        scope="single",
        symbols=["NVDA"],
    )
    track = _aggregate([item])
    assert track.symbol_hits == {"NVDA": -2}
    assert "us_stock" not in track.targets


def test_unclassified_is_tighten_only():
    item = _news(
        event_id="EV-OTHER",
        title="某地举办行业展会",
        event_type="other.other",
        topic="other",
        scope="macro",
    )
    track = _aggregate([item])
    assert track.targets == {}
    assert "EV-OTHER" in track.tighten_event_ids


# ================================================================
# D. 去噪门槛
# ================================================================


def test_low_importance_filtered():
    track = _aggregate([_news(importance=50.0)])
    assert track.targets == {}


def test_low_corroboration_filtered():
    track = _aggregate([_news(corroboration=0.5)])
    assert track.targets == {}


def test_out_of_window_filtered():
    stale = _news(published_at="2026-11-28T00:00:00Z")  # 距 NOW 约 29h > 24h
    track = _aggregate([stale])
    assert track.targets == {}


# ================================================================
# E. news_sentiment_score 回写
# ================================================================


def test_sentiment_writeback_in_unit_interval():
    src = _mod().NewsEventSource()
    easing = src.aggregate([_news()], now=NOW)
    btc = src.sentiment_for_symbol(easing, "BTC")
    assert 0.5 < btc <= 1.0

    war = src.aggregate(
        [
            _news(
                title="美国宣布对华加征关税，贸易战升级",
                event_type="trade.policy.tariff",
                topic="trade_policy",
            )
        ],
        now=NOW,
    )
    btc_war = src.sentiment_for_symbol(war, "BTC")
    assert 0.0 <= btc_war < 0.5

    # 未知标的回退全局，仍必须在 [0,1]
    assert 0.0 <= src.sentiment_for_symbol(war, "UNKNOWN") <= 1.0


def test_sentiment_score_global_range():
    track = _aggregate([_news()])
    assert 0.0 <= track.sentiment_score <= 1.0
    assert track.sentiment_score > 0.5


# ================================================================
# F. 多标的 / 从文件加载
# ================================================================


def test_multi_scope_resolves_per_symbol_and_bucket():
    item = _news(scope="multi", symbols=["BTC", "NVDA"])
    track = _aggregate([item])
    assert track.symbol_hits.get("BTC") == 2
    assert track.symbol_hits.get("NVDA") == 2
    assert track.targets["crypto_l1l2"].direction == "long"
    assert track.targets["us_stock"].direction == "long"


def test_load_from_file(tmp_path):
    import json

    payload = {
        "generated_at": "2026-11-30T05:00:00Z",
        "window_h": 24,
        "top": [_news()],
    }
    path = tmp_path / "hot_news.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    track = _mod().NewsEventSource(str(path)).load(now=NOW)
    assert track.degraded is False
    assert track.targets["crypto_l1l2"].direction == "long"
    assert 0.0 <= track.sentiment_score <= 1.0
