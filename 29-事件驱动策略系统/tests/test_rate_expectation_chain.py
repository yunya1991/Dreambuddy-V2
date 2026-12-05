"""RED: rate_expectation_chain — 数据→政策预期→实际利率→风险资产方向 + 置信度闸门。

SPEC: docs/SPEC-29宏观日历预期门禁-v0.1.md §5（v0.2）
不变量：无 consensus 不定向；低置信 open_block=both 且绝不产生方向目标；degraded 不拦不平。
"""

from __future__ import annotations

from event_driven.rate_expectation_chain import (
    CONF_FLOOR,
    RISK_BUCKETS,
    evaluate_macro,
)


def _base(**over):
    ctx = {
        "event_type": "cpi",
        "phase": "hard_veto",
        "expected": 3.1,  # consensus
        "previous": 3.0,
        "actual": None,
        "surprise_z": None,
        "minutes_since_release": None,
        "prob_change_7d": 0.18,  # 加息预期升温
        "dfii10_delta_5d_bp": 12.0,
        "regime": "policy_dominant",
        "cross_asset": {},
        "jev_abstain": False,
        "degraded": False,
    }
    ctx.update(over)
    return ctx


class TestPreEventDirection:
    def test_hike_expectation_rising_gives_short(self):
        view = evaluate_macro(_base())
        assert view.direction == "short"
        assert view.strength >= 0.75
        assert view.open_block == "none"
        assert view.confidence >= CONF_FLOOR
        assert view.chain_trace  # 无 trace 视为缺陷

    def test_cut_expectation_rising_gives_long_blocks_shorts(self):
        view = evaluate_macro(_base(prob_change_7d=-0.15, dfii10_delta_5d_bp=-12.0))
        assert view.direction == "long"
        assert view.open_block == "none"

    def test_no_expectation_edge_is_unclear_and_blocks_both(self):
        view = evaluate_macro(_base(prob_change_7d=0.02, dfii10_delta_5d_bp=1.0))
        assert view.direction == "neutral"
        assert view.open_block == "both"
        assert view.strength == 0.0

    def test_real_rate_confirmation_raises_strength_to_close_tier(self):
        weak = evaluate_macro(_base(dfii10_delta_5d_bp=0.0))
        strong = evaluate_macro(_base(dfii10_delta_5d_bp=15.0))
        assert strong.strength > weak.strength
        assert strong.strength >= 0.85


class TestConfidenceGate:
    def test_missing_consensus_never_produces_direction(self):
        view = evaluate_macro(_base(expected=None))
        assert view.direction == "neutral"
        assert view.open_block == "both"
        assert "no_consensus" in view.reason

    def test_signal_conflict_blocks_both(self):
        view = evaluate_macro(_base(cross_asset={"usd": "down", "ust2y": "down"}))  # 与加息升温矛盾
        assert view.direction == "neutral"
        assert view.open_block == "both"
        assert "signal_conflict" in view.reason

    def test_jev_abstain_blocks_both(self):
        view = evaluate_macro(_base(jev_abstain=True))
        assert view.open_block == "both"
        assert view.direction == "neutral"

    def test_degraded_is_tighten_only_not_block(self):
        view = evaluate_macro(_base(degraded=True))
        assert view.open_block == "none"
        assert view.direction == "neutral"
        assert view.tighten_only is True
        assert view.available is False


class TestPostEvent:
    def test_hot_cpi_is_short(self):
        view = evaluate_macro(_base(phase="repricing", actual=3.4, surprise_z=2.0))
        assert view.direction == "short"
        assert view.strength >= 0.75

    def test_cool_cpi_is_long(self):
        view = evaluate_macro(_base(phase="repricing", actual=2.9, surprise_z=-2.0))
        assert view.direction == "long"

    def test_in_line_print_blocks_both(self):
        view = evaluate_macro(_base(phase="repricing", actual=3.1, surprise_z=0.2))
        assert view.direction == "neutral"
        assert view.open_block == "both"

    def test_nfp_regime_flip(self):
        policy = evaluate_macro(
            _base(event_type="nfp", phase="repricing", actual=250.0, surprise_z=2.0)
        )
        growth = evaluate_macro(
            _base(
                event_type="nfp",
                phase="repricing",
                actual=250.0,
                surprise_z=2.0,
                regime="growth_dominant",
            )
        )
        assert policy.direction == "short"
        assert growth.direction == "long"
        # 通胀类不受 regime 影响
        cpi_growth = evaluate_macro(
            _base(phase="repricing", actual=3.4, surprise_z=2.0, regime="growth_dominant")
        )
        assert cpi_growth.direction == "short"


class TestActualMissing:
    """actual 缺口纪律：release 只封 20 分钟，repricing 一律放行（FAIL-OPEN）。

    2026-12-04 用户口径：actual 缺失不得让 open_block=both 蔓延到 72h。
    """

    def test_release_without_actual_blocks_within_hold_window(self):
        view = evaluate_macro(
            _base(phase="release", actual=None, surprise_z=None, minutes_since_release=5)
        )
        assert view.direction == "neutral"
        assert view.open_block == "both"
        assert "no_actual" in view.reason

    def test_release_without_actual_after_hold_window_is_fail_open(self):
        view = evaluate_macro(
            _base(phase="release", actual=None, surprise_z=None, minutes_since_release=25)
        )
        assert view.open_block == "none"
        assert view.direction == "neutral"
        assert view.tighten_only is True
        assert view.reason == "actual_missing_degraded"

    def test_repricing_without_actual_is_fail_open(self):
        view = evaluate_macro(
            _base(phase="repricing", actual=None, surprise_z=None, minutes_since_release=300)
        )
        assert view.open_block == "none"
        assert view.direction == "neutral"
        assert view.tighten_only is True
        assert view.reason == "actual_missing_degraded"

    def test_actual_without_sigma_is_fail_open_not_block(self):
        # 有 actual 但历史不足算不出 σ：证据不完整，只降级不封锁
        view = evaluate_macro(
            _base(phase="repricing", actual=3.4, surprise_z=None, minutes_since_release=300)
        )
        assert view.open_block == "none"
        assert view.direction == "neutral"
        assert view.tighten_only is True
        assert view.reason == "surprise_uncomputable"


class TestContract:
    def test_risk_buckets_scope(self):
        assert "crypto_l1l2" in RISK_BUCKETS and "us_stock" in RISK_BUCKETS
        assert "rates_credit" not in RISK_BUCKETS  # 只产方向不拦（M5）

    def test_trace_records_inputs(self):
        view = evaluate_macro(_base())
        joined = " ".join(view.chain_trace)
        assert "prob_change_7d" in joined


class TestPmPreEventFallback:
    """expected 缺失时 PM 兜底：仅 apply=True 改 open_block 方向，shadow 保持 both。"""

    def test_pm_apply_directional_blocks_one_side(self):
        view = evaluate_macro(
            _base(expected=None, pm_pre_event={"mode": "long", "apply": True, "reason": "pm_x"})
        )
        assert view.direction == "neutral"
        assert view.open_block == "long"
        assert view.pm_pre_event == {}  # evaluate_macro 不自带 pm（由 macro_event_source 挂载）

    def test_pm_shadow_keeps_both(self):
        view = evaluate_macro(
            _base(expected=None, pm_pre_event={"mode": "long", "apply": False, "reason": "pm_x"})
        )
        assert view.open_block == "both"
        assert view.reason == "no_consensus"

    def test_pm_tighten_applies_without_block(self):
        view = evaluate_macro(
            _base(expected=None, pm_pre_event={"mode": "tighten", "apply": True, "reason": "pm_y"})
        )
        assert view.open_block == "none"
        assert view.tighten_only is True
        assert "pm_pre_event" in view.reason
