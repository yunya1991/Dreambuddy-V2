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


def test_generic_etf_and_sec_are_not_crypto_topics():
    t = load()
    for title in (
        "ETF午评：酒ETF领涨2.23%，化工ETF领跌4.77%",
        "美国SEC发布上市公司信息披露指引",
    ):
        assert "crypto_reg" not in t.classify_event(title)["topics"]


def test_cryptography_and_generic_hack_are_not_crypto_events():
    t = load()
    cyber = t.classify_event("美国加密技术升级呼声推动网络安全股大涨")
    assert "crypto_reg" not in cyber["topics"]
    assert cyber["event_class"] != "crypto"

    hack = t.classify_event("某科技公司遭黑客攻击，客户数据泄露")
    assert hack["event_class"] == "tech"
    assert hack["event_type"] == "tech.cyber.breach"


def test_crypto_etf_still_recognizes_crypto_topic():
    t = load()
    r = t.classify_event("比特币现货ETF正式获批上市")
    assert "crypto_reg" in r["topics"]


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


# ── G-05：surprise / capacity 结构化打标（news_tags/v2）──────────


def test_version_bumped_to_v2():
    t = load()
    assert t.classify_event("美联储宣布降息25个基点")["version"] == "news_tags/v2"


def test_surprise_numeric_diff_parsed():
    """预期 X / 实际 Y → 差值（actual - expected，clamp ±3）。"""
    t = load()
    r = t.classify_event("美国10月CPI预期2.8%，实际2.5%")
    assert r["surprise"] is not None
    assert abs(r["surprise"] - (-0.3)) < 1e-6


def test_surprise_keyword_fallback():
    t = load()
    assert t.classify_event("美国10月CPI同比上涨3.2%，高于预期的3.0%")["surprise"] == 1.0
    assert t.classify_event("非农就业不及预期，市场回落")["surprise"] == -1.0


def test_surprise_missing_is_none():
    t = load()
    assert t.classify_event("这是一条普通消息")["surprise"] is None


def test_capacity_landed_planned_discussed():
    t = load()
    assert t.classify_event("国务院决定降准0.5个百分点，政策正式落地")["capacity"] == 0.9
    assert t.classify_event("发改委计划推出新一轮刺激措施")["capacity"] == 0.6
    assert t.classify_event("官员讨论是否调整关税")["capacity"] == 0.3


def test_capacity_missing_is_none():
    t = load()
    assert t.classify_event("这是一条普通消息")["capacity"] is None
