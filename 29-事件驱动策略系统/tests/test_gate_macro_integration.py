"""集成：宏观日历轨 → gate_runner → VetoState 1.3 → veto_reader（方向一致性 + 低置信双向禁开）。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §4.1 A4/A5
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from event_driven.event_gate_runner import EventGateRunner
from event_driven.macro_calendar_source import MacroCalendarSource
from event_driven.macro_event_source import MacroEventSource
from event_driven.news_event_source import NewsTrack
from event_driven.veto_reader import evaluate_symbol_veto, load_veto_state

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)


def _macro_source(*, expected=3.1, prob_change=0.18, dfii10=12.0):
    release = NOW + timedelta(hours=3, minutes=12)
    calendar = MacroCalendarSource(
        provider=lambda: [
            {
                "event_id": "us.cpi.test",
                "event_time": release.isoformat(),
                "event_type": "cpi",
                "subtype": "cpi",
                "title": "Consumer Price Index",
                "expected": expected,
            }
        ]
    )
    return MacroEventSource(
        calendar,
        context_provider=lambda rel, phase: {
            "prob_change_7d": prob_change,
            "dfii10_delta_5d_bp": dfii10,
        },
    )


def _run(tmp_path, source):
    runner = EventGateRunner(
        state_path=tmp_path / "event_veto_state.json",
        mode="live",
        macro_provider=source.evaluate_gate_view,
    )
    return runner.update(NewsTrack(targets={}), now=NOW)


class TestDirectionalVeto:
    def test_hike_expectation_blocks_long_only(self, tmp_path):
        state = _run(tmp_path, _macro_source())
        assert state["schema_version"] == "1.4"
        assert state["state"] == "active"
        assert state["open_block"]["mode"] == "none"
        assert state["components"]["macro"]["direction"] == "short"
        assert state["components"]["macro"]["chain_trace"]

        target = next(t for t in state["targets"] if t["asset_class"] == "crypto_l1l2")
        assert target["direction"] == "short"
        assert target["hard_veto"] is True  # 宏观-only 桶也能产目标（新闻轨为空）

        path = tmp_path / "event_veto_state.json"
        blocked = evaluate_symbol_veto("BTC", "long", path=path, now=NOW)
        assert blocked["vetoed"] is True
        assert blocked["match"]["hard_veto"] is True
        allowed = evaluate_symbol_veto("BTC", "short", path=path, now=NOW)
        assert allowed["vetoed"] is False

    def test_cut_expectation_blocks_short_only(self, tmp_path):
        state = _run(tmp_path, _macro_source(prob_change=-0.15, dfii10=-12.0))
        assert state["components"]["macro"]["direction"] == "long"
        path = tmp_path / "event_veto_state.json"
        assert evaluate_symbol_veto("BTC", "short", path=path, now=NOW)["vetoed"] is True
        assert evaluate_symbol_veto("BTC", "long", path=path, now=NOW)["vetoed"] is False


class TestLowConfidenceOpenBlock:
    def test_missing_consensus_blocks_both_and_never_closes(self, tmp_path):
        state = _run(tmp_path, _macro_source(expected=None))
        assert state["open_block"]["mode"] == "both"
        assert state["open_block"]["reason"] == "no_consensus"
        # 低置信：不得产出任何方向目标（无平仓素材）
        assert state["targets"] == []
        assert state["state"] == "active"  # 使 enforce 生效以拦截开仓

        path = tmp_path / "event_veto_state.json"
        for direction in ("long", "short"):
            result = evaluate_symbol_veto("BTC", direction, path=path, now=NOW)
            assert result["vetoed"] is True
            assert result["match"]["layer"] == "open_block"
            assert result["match"]["close_allowed"] is False

    def test_view_exposes_open_block(self, tmp_path):
        _run(tmp_path, _macro_source(expected=None))
        view = load_veto_state(tmp_path / "event_veto_state.json", now=NOW)
        assert view["open_block"]["mode"] == "both"
        assert view["enforce"] is True


class TestFailOpen:
    def test_macro_provider_crash_does_not_break_gate(self, tmp_path):
        def _boom(moment):
            raise RuntimeError("dal down")

        runner = EventGateRunner(state_path=tmp_path / "s.json", mode="live", macro_provider=_boom)
        state = runner.update(NewsTrack(targets={}), now=NOW)
        assert state["open_block"]["mode"] == "none"
        assert state["components"]["macro"]["degraded"] is True

    def test_no_macro_provider_keeps_legacy_behaviour(self, tmp_path):
        runner = EventGateRunner(state_path=tmp_path / "s.json", mode="live")
        state = runner.update(NewsTrack(targets={}), now=NOW)
        assert state["open_block"]["mode"] == "none"
        assert state["components"]["macro"]["available"] is False


def _macro_source_with_pm(*, apply: bool, mode: str = "long"):
    release = NOW + timedelta(hours=3, minutes=12)
    calendar = MacroCalendarSource(
        provider=lambda: [
            {
                "event_id": "us.cpi.test",
                "event_time": release.isoformat(),
                "event_type": "cpi",
                "subtype": "cpi",
                "title": "Consumer Price Index for November 2026",
                "expected": None,
            }
        ]
    )

    def _pm(release_obj, phase, now):
        return {
            "mode": mode,
            "apply": apply,
            "reason": "pm_above_previous",
            "source": "pm",
            "confidence": 0.6,
        }

    return MacroEventSource(calendar, context_provider=None, pm_pre_event_provider=_pm)


class TestPmPreEventOpenBlock:
    def test_enforce_directional_blocks_long_only(self, tmp_path):
        state = _run(tmp_path, _macro_source_with_pm(apply=True, mode="long"))
        assert state["open_block"]["mode"] == "long"
        assert state["open_block"]["reason"] == "pm_pre_event:pm_above_previous"
        assert state["components"]["pm_pre_event"]["mode"] == "long"
        assert state["targets"] == []  # 只禁开，不产方向 targets

        path = tmp_path / "event_veto_state.json"
        blocked = evaluate_symbol_veto("BTC", "long", path=path, now=NOW)
        assert blocked["vetoed"] is True
        assert blocked["match"]["reason_code"] == "EVENT_MACRO_BLOCK_LONG_29"
        assert blocked["match"]["close_allowed"] is False
        allowed = evaluate_symbol_veto("BTC", "short", path=path, now=NOW)
        assert allowed["vetoed"] is False

    def test_shadow_keeps_both_and_writes_audit(self, tmp_path):
        state = _run(tmp_path, _macro_source_with_pm(apply=False, mode="long"))
        assert state["open_block"]["mode"] == "both"
        assert state["components"]["pm_pre_event"]["mode"] == "long"
