"""test_event_scope_tier.py — 事件作用域分层与权重契约。

SPEC: docs/TECHNICAL_DESIGN.md §7.7
RESEARCH: docs/RESEARCH-事件作用域分层与权重-v0.1.md

契约：
    * 六层：0 情绪 / 1 个股 / 2 资金流 / 3 赛道 / 4 宏观全局 / 5 地缘系统性；
    * 权重随层级严格递增，情绪档权重为 0；
    * “韩国救市”按“是否跨资产系统性”消歧：单一市场 → 3，系统性 → 5；
    * 资金流关键词优先于情绪关键词；
    * 央行/宏观事件不因“表示/预计”被降为情绪档；
    * 特征缺失/未知类型 → 中性值（tier=0/weight=0）。
"""

from __future__ import annotations

from event_driven.event_scope_tier import (
    NEUTRAL_SCOPE_FEATURES,
    SCOPE_FEATURE_NAMES,
    TIER4_WEIGHTS,
    TIER_FLOW,
    TIER_IDIOSYNCRATIC,
    TIER_MACRO,
    TIER_SECTOR,
    TIER_SENTIMENT,
    TIER_SYSTEMIC,
    TIER_WEIGHTS,
    classify_event,
    scope_features,
    scope_weight,
)


class TestTierWeights:
    def test_weights_strictly_increase_with_tier(self):
        ordered = [TIER_WEIGHTS[tier] for tier in range(TIER_SYSTEMIC + 1)]
        assert ordered == sorted(ordered)
        assert len(set(ordered)) == len(ordered)

    def test_sentiment_weight_is_zero(self):
        assert TIER_WEIGHTS[TIER_SENTIMENT] == 0.0

    def test_systemic_weight_is_one(self):
        assert TIER_WEIGHTS[TIER_SYSTEMIC] == 1.0


class TestBaseClassification:
    def test_monetary_policy_is_global_macro(self):
        scope = classify_event("monetary_policy", "tightening", title="美联储加息25个基点")
        assert scope.tier == TIER_MACRO
        assert scope.weight == TIER4_WEIGHTS["monetary_policy"]
        assert scope.profile == "central_bank"

    def test_macro_data_is_global_macro(self):
        scope = classify_event("macro_data", "cpi_up", title="美国CPI同比超预期")
        assert scope.tier == TIER_MACRO

    def test_tier4_weights_are_not_uniform(self):
        bank = classify_event("monetary_policy", "easing", title="美联储降息")
        cpi = classify_event("macro_data", "cpi_up", title="美国CPI超预期")
        generic = classify_event("macro_data", "pmi", title="美国PMI回落")
        election = classify_event("election_politics", "national", title="美国大选结果出炉")
        assert bank.weight > cpi.weight > generic.weight > election.weight
        assert election.weight == TIER4_WEIGHTS["election_politics"]

    def test_geopolitical_conflict_is_systemic(self):
        scope = classify_event(
            "geopolitical_conflict", "escalation", title="中东爆发全面战争，油价飙升"
        )
        assert scope.tier == TIER_SYSTEMIC

    def test_earnings_is_idiosyncratic(self):
        scope = classify_event("earnings", "beat", title="英伟达财报超预期")
        assert scope.tier == TIER_IDIOSYNCRATIC

    def test_legacy_dotted_type_is_canonicalized(self):
        scope = classify_event("macro.monetary.rate_decision", None, title="美联储利率决议")
        assert scope.tier == TIER_MACRO

    def test_unknown_type_is_sentiment_only(self):
        scope = classify_event("", None, title="某未知事件")
        assert scope.tier == TIER_SENTIMENT
        assert scope.weight == 0.0
        assert scope.sentiment_only is True
        assert scope.classified is False

    def test_opinion_is_classified_but_sentiment_only(self):
        scope = classify_event("crypto_specific", None, title="分析师预测比特币将涨")
        assert scope.tier == TIER_SENTIMENT
        assert scope.sentiment_only is True
        assert scope.classified is True


class TestDisambiguation:
    def test_korea_rescue_is_local_not_systemic(self):
        scope = classify_event(
            "financial_stability", "rescue", title="韩国政府宣布救市，稳定本地股市"
        )
        assert scope.tier == TIER_SECTOR
        assert scope.tier != TIER_SYSTEMIC

    def test_systemic_bank_run_is_systemic(self):
        scope = classify_event(
            "financial_stability", "crisis", title="全球银行挤兑引发系统性流动性危机"
        )
        assert scope.tier == TIER_SYSTEMIC

    def test_us_china_trade_war_is_systemic(self):
        scope = classify_event("trade_policy", "escalation", title="中美贸易战升级，全面加征关税")
        assert scope.tier == TIER_SYSTEMIC

    def test_local_tariff_is_sector(self):
        scope = classify_event("trade_policy", "escalation", title="对进口钢铁加征关税")
        assert scope.tier == TIER_SECTOR

    def test_crypto_policy_is_sector(self):
        scope = classify_event("crypto_specific", "regulation", title="美国通过加密行业监管框架")
        assert scope.tier == TIER_SECTOR

    def test_emergency_fed_cut_is_systemic(self):
        scope = classify_event("monetary_policy", "easing", title="美联储紧急降息应对危机")
        assert scope.tier == TIER_SYSTEMIC


class TestFlowAndOpinion:
    def test_bitcoin_etf_flow_is_micro_flow(self):
        scope = classify_event("crypto_specific", "etf", title="美国比特币现货ETF净流入创纪录")
        assert scope.tier == TIER_FLOW
        assert scope.weight == TIER_WEIGHTS[TIER_FLOW]

    def test_whale_accumulation_is_micro_flow(self):
        scope = classify_event("crypto_specific", "onchain", title="巨鲸地址增持1万枚BTC")
        assert scope.tier == TIER_FLOW

    def test_analyst_prediction_is_sentiment_only(self):
        scope = classify_event("crypto_specific", None, title="分析师预测比特币将涨到10万美元")
        assert scope.tier == TIER_SENTIMENT
        assert scope.weight == 0.0
        assert scope.sentiment_only is True

    def test_founder_comment_is_sentiment_only(self):
        scope = classify_event("product_tech", None, title="某项目创始人表示看好后市")
        assert scope.tier == TIER_SENTIMENT

    def test_analyst_talk_beats_flow_keyword(self):
        scope = classify_event("crypto_specific", None, title="分析师：ETF净流入预示上涨")
        assert scope.tier == TIER_SENTIMENT

    def test_pure_flow_data_is_micro_flow(self):
        scope = classify_event("crypto_specific", "etf", title="美国比特币现货ETF净流入5亿美元")
        assert scope.tier == TIER_FLOW

    def test_geopolitical_opinion_is_sentiment(self):
        scope = classify_event(
            "geopolitical_conflict", "escalation", title="分析：美伊冲突或推升油价与市场波动"
        )
        assert scope.tier == TIER_SENTIMENT

    def test_fed_speech_not_downgraded(self):
        scope = classify_event("monetary_policy", "easing", title="美联储主席表示将考虑降息")
        assert scope.tier == TIER_MACRO


class TestV05Types:
    def test_opec_supply_cut_is_macro(self):
        scope = classify_event("commodity_supply", "supply_cut", title="OPEC 宣布减产")
        assert scope.tier == TIER_MACRO

    def test_single_inventory_is_sector(self):
        scope = classify_event(
            "commodity_supply", "supply_increase", title="EIA 原油库存超预期增加"
        )
        assert scope.tier == TIER_SECTOR

    def test_sovereign_rating_downgrade_is_macro(self):
        scope = classify_event("sovereign_credit", "downgrade", title="穆迪下调美国主权评级")
        assert scope.tier == TIER_MACRO

    def test_sovereign_default_is_systemic(self):
        scope = classify_event("sovereign_credit", "downgrade", title="某国主权违约引发债务危机")
        assert scope.tier == TIER_SYSTEMIC

    def test_national_election_is_macro(self):
        scope = classify_event("election_politics", "resolution", title="美国大选结果出炉")
        assert scope.tier == TIER_MACRO

    def test_local_election_is_sector(self):
        scope = classify_event("election_politics", "uncertainty", title="某国地方选举进入计票")
        assert scope.tier == TIER_SECTOR

    def test_market_wide_circuit_breaker_is_macro(self):
        scope = classify_event("market_structure", "disruption", title="全市场熔断暂停交易")
        assert scope.tier == TIER_MACRO

    def test_index_rebalance_is_sector(self):
        scope = classify_event("market_structure", "rebalance", title="标普指数季度再平衡")
        assert scope.tier == TIER_SECTOR

    def test_fund_flow_is_micro_flow(self):
        scope = classify_event("fund_flow", "inflow", title="比特币现货ETF净流入创纪录")
        assert scope.tier == TIER_FLOW


class TestFeatures:
    def test_feature_names_are_stable(self):
        assert SCOPE_FEATURE_NAMES == (
            "event_scope_tier",
            "event_scope_weight",
            "event_scope_sentiment_only",
            "event_scope_effective_strength",
        )

    def test_features_normalize_tier(self):
        features = scope_features(
            "geopolitical_conflict", "escalation", title="战争升级", importance=80.0
        )
        assert features["event_scope_tier"] == 1.0
        assert features["event_scope_weight"] == 1.0
        assert features["event_scope_sentiment_only"] == 0.0
        assert features["event_scope_effective_strength"] == 0.8

    def test_missing_importance_keeps_weight(self):
        features = scope_features("earnings", "beat", title="财报超预期", importance=None)
        assert features["event_scope_effective_strength"] == features["event_scope_weight"]

    def test_sentiment_features_are_zero(self):
        features = scope_features("crypto_specific", None, title="交易员喊单")
        assert features["event_scope_tier"] == 0.0
        assert features["event_scope_weight"] == 0.0
        assert features["event_scope_sentiment_only"] == 1.0
        assert features["event_scope_effective_strength"] == 0.0

    def test_scope_weight_matches_classify(self):
        title = "美国CPI超预期"
        assert (
            scope_weight("macro_data", "cpi_up", title=title)
            == classify_event("macro_data", "cpi_up", title=title).weight
        )

    def test_neutral_features_cover_all_names(self):
        assert tuple(NEUTRAL_SCOPE_FEATURES) == SCOPE_FEATURE_NAMES
