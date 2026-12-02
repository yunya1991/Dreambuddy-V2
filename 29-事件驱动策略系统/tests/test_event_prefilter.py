"""test_event_prefilter.py — 事件事前预处理契约（评审修复版）。

SPEC: docs/SPEC-29事件预处理与验证分层-v0.2.md（修复后 v0.3 口径）

契约：
    * 事前过滤只使用 t0 及之前数据；事件后确认由 technical_confirm 负责；
    * 权重/影响范围越大 → 所需确认数越少、阈值越敏感；
    * 情绪档（tier=0）一律不入选；
    * tier5 免技术确认，但必须过来源可信度门；
    * 无技术数据：tier≥4 入选，tier≤3 不入选；
    * 拒绝只表示不新增 veto，不得清除已有 veto。
"""

from __future__ import annotations

from event_driven.event_consistency import build_event_polarity
from event_driven.event_prefilter import (
    CONFIRMATION_POLICIES,
    INDICATOR_SETS,
    POLICY_VERSION,
    TechSnapshot,
    attach_polarity,
    build_snapshot,
    indicators_for,
    policy_for,
    prefilter_event,
    prefilter_row,
)


def _snapshot(**overrides) -> TechSnapshot:
    base = {
        "vol20": 0.02,
        "mom20": 0.01,
        "ma_dist": 0.005,
        "dd60": -0.03,
        "xs_dispersion": 0.01,
        "volume_ratio": 1.0,
        "atr_compress": 1.0,
        "vol_regime": 0.6,
        "trend_regime": 1.0,
        "oi_change": 0.0,
        "funding_z": 0.0,
        "available_n": 8,
    }
    base.update(overrides)
    return TechSnapshot(**base)


class TestPolicyMonotonicity:
    def test_confirmations_decrease_as_tier_increases(self):
        required = [policy_for(tier)["min_confirmations"] for tier in (1, 2, 3, 4, 5)]
        assert required == sorted(required, reverse=True)
        assert required[0] > required[-1]

    def test_volume_threshold_eases_as_tier_increases(self):
        thresholds = [policy_for(tier)["vol_ratio_min"] for tier in (1, 2, 3, 4, 5)]
        assert thresholds == sorted(thresholds, reverse=True)
        assert thresholds[-1] < thresholds[0]

    def test_sensitivity_levels(self):
        assert policy_for(5)["sensitivity"] == "high"
        assert policy_for(4)["sensitivity"] == "high"
        assert policy_for(3)["sensitivity"] == "medium"
        assert policy_for(1)["sensitivity"] == "low"

    def test_sentiment_policy_is_rejection(self):
        assert CONFIRMATION_POLICIES[0]["min_confirmations"] > 3

    def test_policy_version_is_stable(self):
        assert isinstance(POLICY_VERSION, str)
        assert len(POLICY_VERSION) == 12
        assert POLICY_VERSION == POLICY_VERSION

    def test_tier4_thresholds_are_calibrated(self):
        policy = policy_for(4)
        assert policy["vol_ratio_min"] == 1.10
        assert policy["momentum_min"] == 0.002
        assert policy["dispersion_min"] == 0.006
        assert policy["required_indicators"] == ("rate_sensitive_move", "volume_spike")


class TestIndicatorSets:
    def test_systemic_uses_safe_haven(self):
        assert "safe_haven_move" in indicators_for(5)

    def test_macro_uses_rate_sensitive(self):
        assert "rate_sensitive_move" in indicators_for(4)

    def test_sector_uses_breadth_and_leader(self):
        indicators = indicators_for(3)
        assert "sector_breadth" in indicators
        assert "leader_move" in indicators

    def test_flow_uses_oi_and_funding(self):
        indicators = indicators_for(2)
        assert "open_interest_change" in indicators
        assert "funding_extreme" in indicators

    def test_idiosyncratic_uses_gap_and_trend(self):
        indicators = indicators_for(1)
        assert "price_gap" in indicators
        assert "trend_alignment" in indicators

    def test_sentiment_has_no_indicators(self):
        assert INDICATOR_SETS["sentiment_only"] == ()


class TestSourceGate:
    def test_systemic_requires_authoritative_actor(self):
        decision = prefilter_event(
            "geopolitical_conflict",
            "escalation",
            title="中东爆发全面战争",
            actor="白宫",
        )
        assert decision.admitted is True
        assert decision.credibility >= 0.4

    def test_systemic_two_sources_pass_without_actor(self):
        decision = prefilter_event(
            "geopolitical_conflict",
            "escalation",
            title="中东爆发全面战争",
            source_count=2,
            credibility=0.5,
        )
        assert decision.admitted is True

    def test_systemic_two_sources_pass_without_credibility(self):
        decision = prefilter_event(
            "geopolitical_conflict",
            "escalation",
            title="中东爆发全面战争",
            source_count=2,
        )
        assert decision.admitted is True
        assert decision.credibility == 0.4

    def test_systemic_missing_source_rejected(self):
        decision = prefilter_event("geopolitical_conflict", "escalation", title="中东爆发全面战争")
        assert decision.admitted is False
        assert decision.reason == "missing_source_credibility"

    def test_systemic_low_credibility_rejected(self):
        decision = prefilter_event(
            "sanctions",
            "new",
            title="某自媒体称全面制裁",
            actor="自媒体",
            source_count=1,
        )
        assert decision.admitted is False
        assert decision.reason == "low_credibility"

    def test_systemic_insufficient_source_rejected(self):
        decision = prefilter_event(
            "geopolitical_conflict",
            "escalation",
            title="局部冲突升级",
            actor="媒体",
            credibility=0.6,
            source_count=1,
        )
        assert decision.admitted is False
        assert decision.reason == "insufficient_source"

    def test_non_systemic_explicit_low_credibility_rejected(self):
        decision = prefilter_event(
            "macro_data",
            "cpi_up",
            title="美国CPI超预期",
            credibility=0.2,
        )
        assert decision.admitted is False
        assert decision.reason == "low_credibility"


class TestAdmission:
    def test_sentiment_always_rejected(self):
        decision = prefilter_event("crypto_specific", None, title="分析师预测比特币上涨")
        assert decision.admitted is False
        assert decision.reason == "sentiment_only_excluded"

    def test_systemic_admitted_without_technical_confirmation(self):
        decision = prefilter_event(
            "geopolitical_conflict",
            "escalation",
            title="中东爆发全面战争",
            actor="白宫",
        )
        assert decision.admitted is True
        assert decision.required_confirmations == 0
        assert decision.reason == "systemic_no_confirmation_required"

    def test_macro_admitted_with_one_confirmation(self):
        decision = prefilter_event(
            "monetary_policy",
            "easing",
            title="美联储降息",
            snapshot=_snapshot(volume_ratio=1.20, xs_dispersion=0.001),
        )
        assert decision.admitted is True
        assert decision.confirmed >= 1

    def test_macro_rejected_without_confirmation(self):
        decision = prefilter_event(
            "monetary_policy",
            "easing",
            title="美联储降息",
            snapshot=_snapshot(
                volume_ratio=0.85,
                xs_dispersion=0.001,
                vol_regime=0.1,
                vol20=0.0,
                mom20=0.0,
                ma_dist=0.0,
            ),
        )
        assert decision.admitted is False
        assert decision.reason == "required_indicator_missing"

    def test_macro_requires_rate_move_even_with_volume(self):
        decision = prefilter_event(
            "monetary_policy",
            "easing",
            title="美联储降息",
            snapshot=_snapshot(volume_ratio=1.30, mom20=0.0, ma_dist=0.0),
        )
        assert decision.admitted is False
        assert decision.reason == "required_indicator_missing"

    def test_sector_admitted_by_breadth(self):
        decision = prefilter_event(
            "crypto_specific",
            "regulation",
            title="加密行业监管框架通过",
            snapshot=_snapshot(volume_ratio=1.05, xs_dispersion=0.006, mom20=0.0, ma_dist=0.0),
        )
        assert decision.admitted is True
        assert "sector_breadth" in decision.matched

    def test_flow_needs_two_confirmations(self):
        decision = prefilter_event(
            "crypto_specific",
            "etf",
            title="比特币现货ETF净流入",
            snapshot=_snapshot(
                volume_ratio=1.30,
                funding_z=2.0,
                oi_change=0.001,
                mom20=0.001,
                xs_dispersion=0.0,
            ),
        )
        assert decision.admitted is True
        assert decision.confirmed >= 2

    def test_idiosyncratic_needs_three_confirmations(self):
        decision = prefilter_event(
            "earnings",
            "beat",
            title="某公司财报超预期",
            snapshot=_snapshot(
                volume_ratio=1.6,
                mom20=0.001,
                ma_dist=0.001,
                trend_regime=0.0,
                xs_dispersion=0.0,
            ),
        )
        assert decision.admitted is False
        assert decision.confirmed < 3

    def test_no_tech_high_weight_admits(self):
        decision = prefilter_event(
            "macro_data", "cpi_up", title="美国CPI超预期", snapshot=_snapshot(available_n=0)
        )
        assert decision.admitted is True
        assert decision.reason == "no_tech_high_weight_admit"

    def test_no_tech_low_weight_rejects(self):
        decision = prefilter_event(
            "crypto_specific",
            "reg",
            title="加密监管政策",
            snapshot=_snapshot(available_n=0),
        )
        assert decision.admitted is False
        assert decision.reason == "no_tech_low_weight_reject"


class TestVetoSemantics:
    def test_admitted_allows_new_veto(self):
        decision = prefilter_event(
            "geopolitical_conflict",
            "escalation",
            title="中东爆发全面战争",
            actor="白宫",
        )
        assert decision.veto_action == "allow_new_veto"
        assert decision.preserve_existing_veto is True

    def test_rejected_skips_new_veto_but_preserves_existing(self):
        decision = prefilter_event("crypto_specific", None, title="分析师预测比特币上涨")
        assert decision.veto_action == "skip_new_veto"
        assert decision.preserve_existing_veto is True


class TestSnapshot:
    def test_empty_row_has_no_available_fields(self):
        snapshot = build_snapshot({})
        assert snapshot.available_n == 0
        assert snapshot.volume_ratio == 1.0

    def test_reads_features_and_micro(self):
        row = {
            "features": {"vol20": 0.02, "mom20": 0.01, "ma_dist": 0.005, "dd60": -0.03},
            "micro_features": {"mv_volume_ratio": 1.4, "mv_vol_regime": 0.7},
        }
        snapshot = build_snapshot(row)
        assert snapshot.vol20 == 0.02
        assert snapshot.volume_ratio == 1.4
        assert snapshot.available_n >= 4

    def test_prefilter_row_uses_title(self):
        row = {
            "event_type": "crypto_specific",
            "sub_type": None,
            "title": "交易员喊单：比特币将暴涨",
            "features": {},
            "micro_features": {},
        }
        decision = prefilter_row(row)
        assert decision.admitted is False
        assert decision.reason == "sentiment_only_excluded"

    def test_prefilter_row_reads_nested_event_tag(self):
        row = {
            "event_type": "geopolitical_conflict",
            "sub_type": "escalation",
            "title": "中东爆发全面战争",
            "event_tag": {"actor": "白宫", "credibility": 0.95},
            "features": {},
            "micro_features": {},
        }
        decision = prefilter_row(row)
        assert decision.admitted is True
        assert decision.credibility == 0.95
        assert decision.policy_version == POLICY_VERSION


class TestPolarityAttachment:
    def test_attach_polarity_sets_score_label_and_consistency(self):
        decision = prefilter_event("monetary_policy", "easing", title="美联储降息")
        attached = attach_polarity(decision, build_event_polarity(0.9), type_direction=1)
        assert attached.polarity_score == 0.9
        assert attached.polarity_label == "bullish"
        assert attached.type_polarity_consistency == "aligned"
        assert decision.polarity_score is None

    def test_attach_polarity_without_polarity_is_identity(self):
        decision = prefilter_event("monetary_policy", "easing", title="美联储降息")
        assert attach_polarity(decision, None) is decision

    def test_explicit_consistency_overrides_computed(self):
        decision = prefilter_event("monetary_policy", "easing", title="美联储降息")
        attached = attach_polarity(
            decision,
            build_event_polarity(0.1),
            type_direction=1,
            consistency="opposed",
        )
        assert attached.polarity_label == "bearish"
        assert attached.type_polarity_consistency == "opposed"

    def test_prefilter_row_reads_event_polarity(self):
        row = {
            "event_type": "monetary_policy",
            "sub_type": "easing",
            "title": "美联储降息",
            "event_polarity": {
                "score": 0.8,
                "label": "bullish",
                "confidence": 0.7,
                "source": "news_archive",
            },
            "type_polarity_consistency": "aligned",
            "features": {},
            "micro_features": {},
        }
        decision = prefilter_row(row)
        assert decision.polarity_score == 0.8
        assert decision.polarity_label == "bullish"
        assert decision.polarity_confidence == 0.7
        assert decision.type_polarity_consistency == "aligned"

    def test_prefilter_row_without_polarity_keeps_unknown(self):
        row = {
            "event_type": "monetary_policy",
            "sub_type": "easing",
            "title": "美联储降息",
            "features": {},
            "micro_features": {},
        }
        decision = prefilter_row(row)
        assert decision.polarity_score is None
        assert decision.polarity_label == "unknown"
        assert decision.type_polarity_consistency == "unknown"
