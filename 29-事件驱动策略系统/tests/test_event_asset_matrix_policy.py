"""test_event_asset_matrix_policy.py — P0-8a RED：政策事件 × 美股敞口桶 + 四要素标签

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §0 D13 / §5.0 / §9 P0-8
RESEARCH: docs/RESEARCH-事件驱动理论-可计算代理-v0.1.md §3
RESEARCH: docs/RESEARCH-金融理论深化汇总-v0.1.md §4

范围（D13：美股为主）:
    1. 新增 canonical ``policy_support`` / ``policy_tightening``，中英文关键词归一；
    2. 政策事件对 ``us_index / us_stock / us_etf`` 的方向（支持=正、收紧=负）；
    3. 宏观政策广播到美股桶；个股级事件不外溢；
    4. 事件标签四要素 ``actor / surprise / credibility / capacity``（带 quality），
       缺失 actor 或 credibility<0.4 → 只收紧；
    5. 新闻同一 event_id 只计权一次（矩阵先验为准）。

RED 阶段：``event_driven/event_tag.py`` 尚未实现（ModuleNotFoundError）；
矩阵尚未含 policy_* 行（断言失败）。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

import pytest

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _matrix():
    import event_driven.event_asset_matrix as m

    return m


def _tag_mod():
    """延迟导入，保证 RED 阶段逐条失败为 ModuleNotFoundError。"""
    import event_driven.event_tag as t

    return t


def _news_mod():
    import event_driven.news_event_source as m

    return m


# ================================================================
# A. canonical 归一（中英文关键词）
# ================================================================


def test_policy_canonical_types_registered():
    m = _matrix()
    assert "policy_support" in m.CANONICAL_EVENT_TYPES
    assert "policy_tightening" in m.CANONICAL_EVENT_TYPES


@pytest.mark.parametrize(
    "raw,topic,title,expected",
    [
        ("policy_support", None, None, "policy_support"),
        ("policy.tightening", None, None, "policy_tightening"),
        ("macro_other", "policy", "国常会部署稳市场措施", "policy_support"),
        ("macro_other", "policy", "国家队入场买入ETF维稳", "policy_support"),
        ("macro_other", "policy", "设立平准基金托底", "policy_support"),
        ("macro_other", "policy", "汇金增持四大行", "policy_support"),
        ("macro_other", "policy", "监管收紧，平台经济专项整顿", "policy_tightening"),
        ("macro_other", "policy", "两融保证金比例上调，去杠杆", "policy_tightening"),
        ("macro_other", "other", "Policy support package unveiled", "policy_support"),
        ("macro_other", "other", "Regulatory crackdown tightens", "policy_tightening"),
    ],
)
def test_policy_canonical_mapping(raw, topic, title, expected):
    m = _matrix()
    assert m.canonical_event_type(raw, topic=topic, title=title) == expected


@pytest.mark.parametrize(
    "event_type,title,expected",
    [
        ("policy_support", "国家队入场买入ETF", "emergency"),
        ("policy_support", "设立平准基金稳定市场", "emergency"),
        ("policy_support", "出台减税与产业补贴", "stimulus"),
        ("policy_support", "放宽平台经济监管", "regulatory_relief"),
        ("policy_tightening", "两融保证金比例上调", "liquidity"),
        ("policy_tightening", "监管收紧，专项整顿", "regulatory"),
    ],
)
def test_policy_infer_sub_type(event_type, title, expected):
    m = _matrix()
    assert m.infer_sub_type(event_type, title) == expected


def test_policy_sub_type_missing_degrades_to_tighten_only():
    m = _matrix()
    assert m.is_tighten_only("policy_support", None) is True
    assert m.is_tighten_only("policy_tightening", None) is True


# ================================================================
# B. 矩阵完整性 + 美股方向
# ================================================================


def test_policy_rows_cover_all_buckets():
    m = _matrix()
    for event_type in ("policy_support", "policy_tightening"):
        assert event_type in m.EVENT_ASSET_MATRIX
        for sub_type, cells in m.EVENT_ASSET_MATRIX[event_type].items():
            assert set(cells.keys()) == set(m.EXPOSURE_BUCKETS), f"{event_type}/{sub_type} 桶缺失"


def test_policy_support_is_positive_for_us_equities():
    m = _matrix()
    for bucket in ("us_index", "us_stock", "us_etf"):
        assert m.sign("policy_support", "emergency", bucket) == 2, bucket
        assert m.sign("policy_support", "stimulus", bucket) >= 1, bucket


def test_policy_tightening_is_negative_for_us_equities():
    m = _matrix()
    for bucket in ("us_index", "us_stock", "us_etf"):
        assert m.sign("policy_tightening", "liquidity", bucket) == -2, bucket
    # 监管收紧更偏个股/平台，指数跌幅弱于流动性收紧
    assert m.sign("policy_tightening", "regulatory", "us_stock") == -2
    assert m.sign("policy_tightening", "regulatory", "us_index") == -1


def test_policy_support_broadcast_covers_us_buckets():
    m = _matrix()
    directions = m.class_directions("policy_support", "emergency")
    assert set(directions.keys()) == set(m.EXPOSURE_BUCKETS)
    for bucket in ("us_index", "us_stock", "us_etf"):
        assert directions[bucket] > 0, bucket

    targets = m.resolve_targets("policy_support", "emergency", symbols=["MACRO"], scope="broadcast")
    assert "MACRO" not in targets
    for bucket in ("us_index", "us_stock", "us_etf"):
        assert targets.get(bucket, 0) > 0, bucket


def test_policy_single_symbol_maps_without_spill():
    m = _matrix()
    assert m.resolve_targets("policy_support", "emergency", symbols=["SPY"], scope="single") == {
        "SPY": 2
    }
    assert m.resolve_targets(
        "policy_tightening", "liquidity", symbols=["NVDA"], scope="single"
    ) == {"NVDA": -2}


def test_policy_unclassified_still_tighten_only():
    m = _matrix()
    assert m.resolve_targets("policy_support", None, symbols=["MACRO"], scope="broadcast") == {}


# ================================================================
# C. 四要素标签：actor / surprise / credibility / capacity
# ================================================================


def test_actor_authority_ladder():
    t = _tag_mod()
    assert t.actor_authority("国务院") == pytest.approx(1.0)
    assert t.actor_authority("美联储") == pytest.approx(0.9)
    assert t.actor_authority("证监会") == pytest.approx(0.9)
    assert t.actor_authority("汇金") == pytest.approx(0.9)
    assert t.actor_authority("交易所") == pytest.approx(0.75)
    assert t.actor_authority("媒体") == pytest.approx(0.4)
    assert t.actor_authority("自媒体") == pytest.approx(0.2)
    # 缺失 actor 与媒体同级，且触发降级
    assert t.actor_authority(None) == pytest.approx(0.4)


def test_compute_credibility_formula():
    t = _tag_mod()
    # A=1, N=1, I=1, F=1 → C=1
    assert t.compute_credibility(
        "国务院", repeat_count_90d=0, institutional=1.0, follow_through=1.0
    ) == pytest.approx(1.0)
    # 90 天重复 3 次 → N=1/sqrt(4)=0.5 → ×0.75
    assert t.compute_credibility(
        "国务院", repeat_count_90d=3, institutional=1.0, follow_through=1.0
    ) == pytest.approx(0.75)
    # 自媒体 + 低制度化 + 无落实 → <0.4，视为喊话
    assert (
        t.compute_credibility("自媒体", repeat_count_90d=0, institutional=0.3, follow_through=0.0)
        < 0.4
    )


def test_build_event_tag_full_fields_not_tighten_only():
    t = _tag_mod()
    tag = t.build_event_tag(
        "policy_support",
        "emergency",
        actor="国务院",
        surprise=1.0,
        capacity=0.8,
        repeat_count_90d=0,
        institutional=1.0,
        follow_through=1.0,
    )
    assert tag.tighten_only is False
    assert tag.credibility == pytest.approx(1.0)
    assert tag.quality >= 0.9
    assert tag.event_type == "policy_support"
    assert tag.sub_type == "emergency"


def test_build_event_tag_missing_actor_degrades_to_tighten_only():
    t = _tag_mod()
    tag = t.build_event_tag("policy_support", "emergency", actor=None, surprise=1.0, capacity=0.8)
    assert tag.tighten_only is True
    assert tag.credibility < 0.4
    assert "actor_missing" in tag.notes
    assert tag.quality < 0.9


def test_build_event_tag_low_credibility_degrades_to_tighten_only():
    t = _tag_mod()
    tag = t.build_event_tag(
        "policy_support",
        "emergency",
        actor="自媒体",
        surprise=1.0,
        capacity=0.8,
        institutional=0.3,
        follow_through=0.0,
    )
    assert tag.credibility < 0.4
    assert tag.tighten_only is True


def test_build_event_tag_missing_capacity_uses_floor_without_forcing_tighten():
    t = _tag_mod()
    tag = t.build_event_tag(
        "policy_support",
        "emergency",
        actor="国务院",
        surprise=1.0,
        capacity=None,
        institutional=1.0,
        follow_through=1.0,
    )
    assert tag.capacity == pytest.approx(0.4)  # 研究 §3.3：缺 → 0.4 并缩短持有窗
    assert "capacity_missing" in tag.notes
    assert tag.tighten_only is False
    assert tag.quality < 1.0


def test_build_event_tag_unclassified_forced_tighten_only():
    t = _tag_mod()
    tag = t.build_event_tag("unclassified", None, actor="国务院")
    assert tag.tighten_only is True


def test_strength_multiplier_bounds_and_monotonic():
    t = _tag_mod()
    strong = t.build_event_tag(
        "policy_support",
        "emergency",
        actor="国务院",
        surprise=1.0,
        capacity=1.0,
        institutional=1.0,
        follow_through=1.0,
    )
    weak = t.build_event_tag("policy_support", "emergency", actor=None, capacity=None)

    strong_m = t.strength_multiplier(strong)
    weak_m = t.strength_multiplier(weak)
    assert 1.0 < strong_m <= 1.4
    assert 0.6 <= weak_m < strong_m


# ================================================================
# D. 新闻单次计权（矩阵先验为准）
# ================================================================


def _policy_news(event_id: str = "EV-PS", duplicate: bool = False) -> dict:
    return {
        "event_id": event_id,
        "title": "国常会部署稳市场措施，国家队入场买入ETF",
        "event_type": "policy.support",
        "topic": "policy",
        "scope": "macro",
        "symbols": ["MACRO"],
        "importance": 90.0,
        "source_count": 3,
        "parts": {"source": 0.9, "corroboration": 1.0},
        "published_at": "2026-11-30T04:00:00Z",
        "sentiment": {"score": 0.9, "label": "利好"},
    }


def test_policy_support_news_maps_long_us_buckets():
    src = _news_mod().NewsEventSource()
    track = src.aggregate([_policy_news()], now=NOW)
    for bucket in ("us_index", "us_stock", "us_etf"):
        assert bucket in track.targets, bucket
        assert track.targets[bucket].direction == "long", bucket
        assert track.targets[bucket].score > 0, bucket


def test_duplicate_event_id_counted_once():
    src = _news_mod().NewsEventSource()
    item = _policy_news()
    single = src.aggregate([item], now=NOW)
    doubled = src.aggregate([item, dict(item)], now=NOW)

    for bucket in ("us_index", "us_stock", "us_etf"):
        assert doubled.targets[bucket].score == pytest.approx(single.targets[bucket].score)
        assert doubled.targets[bucket].strength == pytest.approx(single.targets[bucket].strength)
        assert doubled.targets[bucket].heat == pytest.approx(single.targets[bucket].heat)


def test_duplicate_event_id_does_not_double_sentiment_heat():
    src = _news_mod().NewsEventSource()
    item = _policy_news(duplicate=True)
    single = src.aggregate([item], now=NOW)
    doubled = src.aggregate([item, dict(item)], now=NOW)
    assert doubled.sentiment_score == pytest.approx(single.sentiment_score)


# ================================================================
# E. 美股标的覆盖（asset_classes 全量成员）
# ================================================================


@pytest.mark.parametrize(
    "symbol,bucket",
    [
        ("US100", "us_index"),
        ("SPX", "us_index"),
        ("QQQ", "us_etf"),
        ("IWM", "us_etf"),
        ("SMH", "us_etf"),
        ("XLE", "us_etf"),
        ("XLV", "us_etf"),
        ("XBI", "us_etf"),
        ("URNM", "us_etf"),
        ("AMZN", "us_stock"),
        ("META", "us_stock"),
        ("NFLX", "us_stock"),
        ("TSLA", "us_stock"),
        ("GS", "us_stock"),
        ("JPM", "us_stock"),
        ("V", "us_stock"),
        ("BRKB", "us_stock"),
        ("IBKR", "us_stock"),
        ("COIN", "us_stock"),
        ("MSTR", "us_stock"),
        ("HOOD", "us_stock"),
        ("CRCL", "us_stock"),
        ("XOM", "us_stock"),
        ("CVX", "us_stock"),
        ("OXY", "us_stock"),
        ("GE", "us_stock"),
        ("DELL", "us_stock"),
    ],
)
def test_us_symbols_bucket_coverage(symbol, bucket):
    m = _matrix()
    assert m.bucket_of(symbol) == bucket, symbol
