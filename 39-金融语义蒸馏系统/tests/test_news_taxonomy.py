# -*- coding: utf-8 -*-
"""news_taxonomy 契约测试（SPEC-20261130 §4.3）。"""

import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "news_taxonomy.py"


def load():
    spec = importlib.util.spec_from_file_location("news_taxonomy_under_test", MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rate_cut_maps_to_monetary_rate_decision():
    t = load()
    r = t.classify_event("美联储宣布降息25个基点")
    assert r["event_class"] == "macro"
    assert r["event_type"] == "macro.monetary.rate_decision"
    assert r["legacy_type"] == "rate_decision"


def test_gdp_is_growth_not_other():
    t = load()
    r = t.classify_event("美国三季度GDP同比增长2.8%")
    assert r["event_type"] == "macro.growth.gdp"


def test_cpi_and_ppi_are_distinct():
    t = load()
    assert t.classify_event("美国10月CPI同比3.2%")["event_type"] == "macro.inflation.cpi"
    assert t.classify_event("美国10月PPI环比上涨0.3%")["event_type"] == "macro.inflation.ppi"


def test_tariff_is_geopolitics_trade():
    t = load()
    r = t.classify_event("美国宣布对华加征关税")
    assert r["event_type"] == "geo.trade.tariff"
    assert r["event_class"] == "geopolitics"


def test_buyback_and_insider_trade_do_not_collide():
    t = load()
    assert (
        t.classify_event("腾讯宣布回购100亿港元股份")["event_type"] == "corporate.capital.buyback"
    )
    assert (
        t.classify_event("大股东减持公司股份2%")["event_type"]
        == "corporate.governance.insider_trade"
    )


def test_fallback_uses_legacy_type():
    t = load()
    r = t.classify_event("某公司召开例行会议", legacy_type="product")
    assert r["event_type"] == "corporate.operations.product"


def test_unknown_only_when_nothing_matches():
    t = load()
    r = t.classify_event("这是一条普通消息")
    assert r["event_type"] == "other.other"
    assert r["event_class"] == "other"


def test_topics_are_multilabel():
    t = load()
    r = t.classify_event("美联储降息，比特币大涨")
    assert "rates_policy" in r["topics"]
    assert "crypto_reg" in r["topics"]


def test_leaf_registry_is_wellformed():
    t = load()
    leaves = [leaf for leaf, _cn, _en in t.LEAF_RULES]
    assert len(leaves) == len(set(leaves))
    assert 50 <= len(leaves) <= 100
    for leaf in leaves:
        assert leaf == "other.other" or len(leaf.split(".")) == 3
        assert t.event_class_of(leaf) in t.EVENT_CLASSES


def test_topic_of_keeps_legacy_single_label():
    t = load()
    assert t.topic_of("美联储降息") == "rates_policy"
    assert t.topic_of("无关文本") == "other"


# ── G-02：actor 标签 ─────────────────────────────────────────────


def test_actor_tag_is_normalized():
    t = load()
    assert t.classify_event("美联储宣布降息25个基点")["actor"] == "美联储"
    assert t.classify_event("证监会发布减持新规")["actor"] == "中国证监会"
    assert t.classify_event("白宫宣布新的产业政策")["actor"] == "白宫"
    assert t.classify_event("国务院部署稳市场措施")["actor"] == "国务院"


def test_actor_missing_returns_none():
    t = load()
    assert t.classify_event("这是一条普通消息")["actor"] is None


# ── G-02：sanctions / financial_stability 叶子 ──────────────────


def test_sanctions_leaf_is_geo_sanctions():
    t = load()
    r = t.classify_event("美国宣布制裁俄油出口")
    assert r["event_type"].startswith("geo.sanctions")
    assert r["event_class"] == "geopolitics"

    r2 = t.classify_event("美国对华实施出口管制，新增实体清单")
    assert r2["event_type"].startswith("geo.sanctions")


def test_financial_stability_leaf_is_macro():
    t = load()
    r = t.classify_event("某银行挤兑引发流动性危机")
    assert r["event_type"] == "macro.financial_stability.distress"
    assert r["event_class"] == "macro"


def test_legacy_row_without_tags_still_classifies():
    """旧数据无 tags 时补打不得报错，且 actor 为 None。"""
    t = load()
    r = t.classify_event("某公司召开例行会议", legacy_type="product")
    assert r["event_type"] == "corporate.operations.product"
    assert r["actor"] is None
