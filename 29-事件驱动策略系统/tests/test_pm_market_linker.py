"""PM 种子映射规则单元测试（SPEC-29 v0.2 §17.5）。

口径：
    * 强规则（>=0.8）→ active；弱规则（0.6~0.8）→ candidate；未命中 → 不产出；
    * 目标桶必须来自 EXPOSURE_BUCKETS；最多 2 个目标；
    * 同一天同市场同桶 dedupe_key 稳定（重跑幂等），payload_hash 与置信度绑定。
"""

from __future__ import annotations

from datetime import datetime, timezone

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.pm_market_linker as m

    return m


def test_bitcoin_maps_to_crypto_l1l2_active():
    specs = _mod().build_link_specs("polymarket:1", "Will Bitcoin hit 200k?", valid_from=NOW)
    assert specs and specs[0]["target_id"] == "crypto_l1l2"
    assert specs[0]["status"] == "active"
    assert specs[0]["confidence"] >= 0.8
    assert specs[0]["target_type"] == "topic"
    assert specs[0]["relation"] == "about"


def test_fed_and_cpi_map_to_rates_credit():
    mod = _mod()
    fed = mod.classify_text("Will the Fed cut interest rates in March?")
    cpi = mod.classify_text("CPI inflation above 3 percent?")
    assert fed[0][0] == "rates_credit"
    assert cpi[0][0] == "rates_credit"


def test_commodity_and_fx_buckets():
    mod = _mod()
    assert mod.classify_text("Gold above 3000 by year end?")[0][0] == "precious_metal"
    assert mod.classify_text("WTI crude oil above 90?")[0][0] == "energy"
    assert mod.classify_text("Will the dollar index fall?")[0][0] == "fx"


def test_political_markets_have_no_asset_bucket():
    mod = _mod()
    assert mod.classify_text("Xi Jinping out before 2027?") == []
    assert mod.classify_text("Democratic Presidential Nominee 2028") == []


def test_weak_rule_becomes_candidate_not_active():
    specs = _mod().build_link_specs(
        "polymarket:2", "Will there be a recession in 2027?", valid_from=NOW
    )
    assert specs and specs[0]["target_id"] == "us_index"
    assert specs[0]["status"] == "candidate"
    assert 0.6 <= specs[0]["confidence"] < 0.8


def test_max_two_targets_sorted_by_confidence():
    text = "Gold, oil and copper all rally in one macro shock"
    targets = _mod().classify_text(text)
    assert len(targets) == 2
    assert [bucket for bucket, _ in targets] == ["precious_metal", "energy"]
    assert targets[0][1] >= targets[1][1]


def test_dedupe_key_idempotent_and_payload_hash_bound_to_confidence():
    mod = _mod()
    a = mod.build_link_specs("polymarket:3", "Bitcoin ETF approval", valid_from=NOW)[0]
    b = mod.build_link_specs("polymarket:3", "Bitcoin ETF approval", valid_from=NOW)[0]
    assert a["dedupe_key"] == b["dedupe_key"]
    assert a["payload_hash"] == b["payload_hash"]
    other = mod.payload_hash_for("polymarket:3", "crypto_l1l2", 0.5, a["method"])
    assert other != a["payload_hash"]


def test_fed_description_with_defined_does_not_leak_defi():
    text = (
        "Will there be no change in Fed interest rates after the December meeting? "
        "The FED interest rates are defined by the upper bound of the target range."
    )
    buckets = [bucket for bucket, _ in _mod().classify_text(text)]
    assert "rates_credit" in buckets
    assert "crypto_l3l4" not in buckets


def test_defi_still_matches_crypto_l3l4():
    buckets = [bucket for bucket, _ in _mod().classify_text("Will DeFi protocol revenue double?")]
    assert "crypto_l3l4" in buckets


def test_market_text_skips_empty_parts():
    mod = _mod()
    assert mod.market_text("Bitcoin", None, "", "crypto") == "Bitcoin crypto"
