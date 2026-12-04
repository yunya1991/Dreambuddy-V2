"""M-B0 CI 门禁：scenario_lab 全场景 + 全局不变量 + 附录 B 覆盖率 + 生产链接线。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §5。
full 场景：golden + 不变量全过才绿；gap 场景：只强制不变量，缺口显式登记。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.macro_calendar_source import MacroCalendarSource
from event_driven.macro_event_source import MacroEventSource
from event_driven.rate_expectation_chain import evaluate_macro
from scenario_lab import CATEGORIES, SCENARIOS, coverage, run_all, run_scenario

FULL = [s for s in SCENARIOS if s.support == "full"]
GAP = [s for s in SCENARIOS if s.support == "gap"]
NOW = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("scn", FULL, ids=lambda s: s.scenario_id)
def test_full_scenario_golden_and_invariants(scn):
    result = run_scenario(scn)
    assert not result.invariant_violations, f"{scn.scenario_id}: {result.invariant_violations}"
    assert not result.golden_failures, f"{scn.scenario_id}: {result.golden_failures}"


@pytest.mark.parametrize("scn", SCENARIOS, ids=lambda s: s.scenario_id)
def test_global_invariants_hold_for_every_scenario(scn):
    result = run_scenario(scn)
    assert not result.invariant_violations, f"{scn.scenario_id}: {result.invariant_violations}"


class TestCoverage:
    def test_appendix_b_all_categories_covered(self):
        cov = coverage()
        assert set(cov) == set(CATEGORIES)
        assert len(CATEGORIES) == 17  # 附录 B 16 类 + 通用降级
        for category, stat in cov.items():
            assert stat["total"] >= 4, f"{category} 场景不足 4 个"
            assert stat["full"] + stat["gap"] == stat["total"]

    def test_minimum_scenario_count(self):
        assert len(SCENARIOS) >= 66
        assert len(FULL) >= 30  # 已支持语义必须有实质覆盖，不允许全挂 gap

    def test_gap_scenarios_document_known_gap(self):
        for scn in GAP:
            assert scn.gap_note, f"{scn.scenario_id} 缺 gap_note"
            assert scn.rationale, f"{scn.scenario_id} 缺金融语义说明"

    def test_run_all_no_exception(self):
        results = run_all()
        assert len(results) == len(SCENARIOS)


# ---------------------------------------------------------------- 生产链接线
def _source(phase: str, ctx_extra: dict, *, release_at, actual=None, expected=3.1):
    calendar = MacroCalendarSource(
        provider=lambda: [
            {
                "event_id": "scn.1",
                "event_time": release_at.isoformat(),
                "event_type": "cpi",
                "subtype": "cpi",
                "title": "CPI",
                "expected": expected,
                "actual": actual,
            }
        ]
    )
    return MacroEventSource(
        calendar, context_provider=lambda rel, ph: dict(ctx_extra), tracker=None
    )


class TestGateContract:
    def test_open_block_both_produces_no_direction_targets(self):
        """open_block=both ⇒ view 必须为空（下游无方向目标 ⇒ 平仓意图恒 0）。"""
        release_at = NOW + timedelta(hours=2)  # hard_veto
        source = _source("hard_veto", {"prob_change_7d": 0.02}, release_at=release_at)
        payload = source.evaluate_gate_view(NOW)
        assert payload["open_block"]["mode"] == "both"
        assert payload["view"] == {}
        assert payload["component"]["direction"] == "neutral"

    def test_pre_phase_never_consumes_actual_even_if_calendar_has_it(self):
        """H8：日历行已有 actual 时，事前阶段仍不得消费（由 source 强制剥离）。"""
        release_at = NOW + timedelta(hours=2)
        source = _source(
            "hard_veto",
            {"prob_change_7d": 0.18, "dfii10_delta_5d_bp": 12.0},
            release_at=release_at,
            actual=9.9,
            expected=3.1,
        )
        payload = source.evaluate_gate_view(NOW)
        # 若 actual 泄漏会走 post_event（z 缺失→降级）；正确路径是 pre_event 定向
        assert payload["component"]["reason"] == "pre_event_expectation"
        assert payload["component"]["direction"] == "short"

    def test_post_event_direction_produces_targets(self):
        """有 actual+σ 的事后重定价：方向生效且 open_block=none。"""
        release_at = NOW - timedelta(hours=2)  # repricing
        source = _source(
            "repricing",
            {"actual": 2.8, "surprise_z": -2.0},
            release_at=release_at,
        )
        payload = source.evaluate_gate_view(NOW)
        assert payload["open_block"]["mode"] == "none"
        assert payload["component"]["direction"] == "long"
        assert "crypto_l1l2" in payload["view"]


# ---------------------------------------------------------------------------
# 新通道语义锁定（B 阶段 batch：初请 4w 拐点 / JOLTS 离职率留痕 / 流动性通道 / NFP 供给改善）
# 所有新字段均为可选，缺失时必须回退到原 surprise_z 逻辑（零回归）。
# ---------------------------------------------------------------------------
def _post_ctx(event_type: str, **kw):
    ctx = {
        "event_type": event_type,
        "phase": "repricing",
        "regime": "policy_dominant",
        "expected": 3.1,
        "previous": 3.0,
        "prob_change_7d": 0.3,
        "dfii10_delta_5d_bp": 2.0,
        "cross_asset": {"gold_z": 0.3, "dxy_z": 0.2},
    }
    ctx.update(kw)
    return ctx


class TestNewChannelSemantics:
    def test_claims_four_week_avg_turn_sign(self):
        up = evaluate_macro(
            _post_ctx(
                "jobless_claims",
                actual=240,
                surprise_z=1.2,
                claims_4w_avg=240.0,
                claims_4w_avg_prev=210.0,
            )
        )
        assert up.direction == "long"  # 初请升 = 劳动力走弱 = 宽松 = 利多
        assert up.reason == "claims_4w_turn"
        down = evaluate_macro(
            _post_ctx(
                "jobless_claims",
                actual=180,
                surprise_z=-1.2,
                claims_4w_avg=180.0,
                claims_4w_avg_prev=210.0,
            )
        )
        assert down.direction == "short"
        assert down.reason == "claims_4w_turn"

    def test_claims_without_four_week_field_falls_back(self):
        """缺 4w 字段时回退原逻辑：单周强信号仍按 surprise_z 定向（claims.strong_policy 不变）。"""
        v = evaluate_macro(_post_ctx("jobless_claims", actual=260, surprise_z=-1.6))
        assert v.direction == "long"
        assert v.reason == "post_event_surprise"

    def test_liquidity_channel_tga_rrp_walcl(self):
        tga_up = evaluate_macro(
            _post_ctx("tga", actual=800, surprise_z=1.0, tga_balance=800, tga_balance_prev=600)
        )
        assert tga_up.direction == "short"  # TGA 重建抽准备金 = 利空
        assert tga_up.reason == "liquidity_channel"
        rrp_down = evaluate_macro(
            _post_ctx("rrp", actual=0, surprise_z=-1.0, rrp_balance=0, rrp_balance_prev=300)
        )
        assert rrp_down.direction == "long"  # RRP 耗尽释放 = 利多
        assert rrp_down.reason == "liquidity_channel"
        walcl_up = evaluate_macro(
            _post_ctx("qra", actual=100, surprise_z=0.0, walcl=9000, walcl_prev=8000)
        )
        assert walcl_up.direction == "long"  # 扩表 = 利多

    def test_liquidity_event_without_balance_fields_falls_back(self):
        """流动性事件缺余额字段时回退默认 surprise_z（qra/auction gap 行为不变）。"""
        v = evaluate_macro(_post_ctx("qra", actual=120, surprise_z=1.5))
        assert v.direction == "short"
        assert v.reason == "post_event_surprise"  # 未走 liquidity_channel

    def test_nfp_labor_supply_improvement(self):
        v = evaluate_macro(
            _post_ctx(
                "nfp",
                actual=100,
                surprise_z=-0.8,
                unemployment_rate=4.2,
                unemployment_rate_prev=4.0,
                participation_rate=62.0,
                participation_rate_prev=61.8,
            )
        )
        assert v.direction == "long"
        assert v.reason == "labor_supply_easing"
        assert any("labor_supply_improvement" in t for t in v.chain_trace)

    def test_nfp_without_participation_field_falls_back(self):
        """缺参与率字段时不触发供给改善分支，回退默认逻辑（nfp.strong_policy 不变）。"""
        v = evaluate_macro(
            _post_ctx(
                "nfp", actual=330, surprise_z=1.8, unemployment_rate=4.2, unemployment_rate_prev=4.0
            )
        )
        assert v.reason == "post_event_surprise"

    def test_jolts_quit_rate_traced_but_reference_only(self):
        v = evaluate_macro(
            _post_ctx("jolts", actual=9000, surprise_z=-1.2, quit_rate=2.0, quit_rate_prev=2.3)
        )
        assert v.direction == "neutral"
        assert v.reason == "reference_only"
        assert any("quit_rate" in t for t in v.chain_trace)


# ---------------------------------------------------------------------------
# B 方案 batch-2 语义锁定：零售控制组/价格效应 · GDP 质量与轮次 ·
# 拍卖尾差流动性通道 · 海外央行（BOJ 套息平仓 / ECB 外溢）
# 所有新字段可选，缺失回退原 surprise_z 逻辑（零回归）。
# ---------------------------------------------------------------------------
class TestBatch2ChannelSemantics:
    # ---- 零售 ----
    def test_retail_price_effect_nominal_strong_real_weak(self):
        v = evaluate_macro(
            _post_ctx(
                "retail_sales",
                actual=0.8,
                surprise_z=1.5,
                retail_control_group_mom=0.8,
                retail_real_mom=-0.2,
            )
        )
        assert v.direction == "short"
        assert v.reason == "retail_price_effect"
        assert any("retail_price_effect" in t for t in v.chain_trace)

    def test_retail_control_group_drives_direction(self):
        v = evaluate_macro(
            _post_ctx("retail_sales", actual=0.6, surprise_z=1.2, retail_control_group_mom=0.6)
        )
        assert v.direction == "short"
        assert v.reason == "retail_control_group"
        assert any("retail_control_group" in t for t in v.chain_trace)

    def test_retail_without_semantic_fields_falls_back(self):
        v = evaluate_macro(_post_ctx("retail_sales", actual=0.6, surprise_z=1.2))
        assert v.reason == "post_event_surprise"

    # ---- GDP ----
    def test_gdp_poor_quality_discounts_strength(self):
        v = evaluate_macro(
            _post_ctx(
                "gdp",
                actual=3.8,
                surprise_z=1.6,
                gdp_growth_pct=3.8,
                gdp_consumption_pct=0.4,
            )
        )
        assert v.direction == "short"
        assert v.reason == "gdp_quality_or_round"
        assert any("gdp_poor_quality" in t for t in v.chain_trace)
        base = evaluate_macro(_post_ctx("gdp", actual=3.8, surprise_z=1.6))
        assert v.strength < base.strength  # 质量差降权

    def test_gdp_second_estimate_round_discount(self):
        v = evaluate_macro(
            _post_ctx("gdp", actual=3.2, surprise_z=0.6, gdp_estimate_round="second")
        )
        assert v.reason == "gdp_quality_or_round"
        assert any("gdp_round_second" in t for t in v.chain_trace)
        base = evaluate_macro(_post_ctx("gdp", actual=3.2, surprise_z=0.6))
        assert v.strength < base.strength

    def test_gdp_without_fields_falls_back(self):
        v = evaluate_macro(_post_ctx("gdp", actual=3.8, surprise_z=1.6))
        assert v.reason == "post_event_surprise"

    # ---- 拍卖尾差（流动性通道） ----
    def test_qra_supply_surprise_wide_tail_liquidity_short(self):
        v = evaluate_macro(
            _post_ctx(
                "qra",
                actual=120,
                surprise_z=1.5,
                auction_tail_bp=2.5,
                auction_tail_bp_prev=0.5,
                auction_bid_to_cover=2.2,
            )
        )
        assert v.direction == "short"
        assert v.reason == "liquidity_channel"
        assert any("liquidity_channel" in t for t in v.chain_trace)

    def test_auction_tail_liquidity_short(self):
        v = evaluate_macro(
            _post_ctx(
                "auction", actual=1.5, surprise_z=1.0, auction_tail_bp=3.0, auction_bid_to_cover=2.0
            )
        )
        assert v.direction == "short"
        assert v.reason == "liquidity_channel"

    def test_auction_without_tail_fields_falls_back(self):
        v = evaluate_macro(_post_ctx("auction", actual=1.5, surprise_z=1.0))
        assert v.reason == "post_event_surprise"  # 缺尾差回退默认

    # ---- 海外央行 ----
    def test_boj_hike_carry_unwind(self):
        v = evaluate_macro(
            _post_ctx(
                "boj", actual=0.5, surprise_z=2.0, boj_policy_rate=0.5, boj_policy_rate_prev=0.1
            )
        )
        assert v.direction == "short"
        assert v.reason == "boj_carry_unwind"
        assert any("carry_unwind" in t for t in v.chain_trace)

    def test_ecb_hike_spillover(self):
        v = evaluate_macro(
            _post_ctx(
                "ecb",
                actual=0.5,
                surprise_z=1.5,
                ecb_deposit_rate=4.5,
                ecb_deposit_rate_prev=4.25,
            )
        )
        assert v.direction == "short"
        assert v.reason == "ecb_policy_spillover"
        assert any("ecb_spillover" in t for t in v.chain_trace)

    def test_overseas_without_rate_fields_falls_back(self):
        v = evaluate_macro(_post_ctx("boj", actual=0.5, surprise_z=2.0))
        assert v.reason == "post_event_surprise"
