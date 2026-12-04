"""M-B0 CI 门禁：scenario_lab 全场景 + 全局不变量 + 附录 B 覆盖率 + 生产链接线。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §5。
full 场景：golden + 不变量全过才绿；gap 场景：只强制不变量，缺口显式登记。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.macro_calendar_source import MacroCalendarSource
from event_driven.macro_event_source import MacroEventSource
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
