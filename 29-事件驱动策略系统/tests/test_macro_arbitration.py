"""多事件主导/降级仲裁测试（SPEC §5.2 事件叠加：主导事件优先、次事件降级、禁止强度相加）。

场景：CPI+FOMC 相邻、CPI+NFP 同日、三事件重叠、单事件回归、空窗口。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from event_driven.macro_arbitration import select_dominant
from event_driven.macro_calendar_source import MacroCalendarSource, MacroRelease
from event_driven.macro_event_source import MacroEventSource

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)


def _rel(event_type: str, offset_hours: float) -> MacroRelease:
    return MacroRelease(
        event_id=f"{event_type}.{offset_hours}",
        event_type=event_type,
        subtype=event_type,
        release_at=NOW + timedelta(hours=offset_hours),
        expected=3.1,
        previous=3.0,
    )


def _source(rows, ctx_extra):
    calendar = MacroCalendarSource(provider=lambda: rows)
    return MacroEventSource(calendar, context_provider=lambda rel, ph: dict(ctx_extra))


class TestSelectDominant:
    def test_fomc_dominates_adjacent_cpi(self):
        candidates = [(_rel("cpi", 1.0), "hard_veto"), (_rel("fomc", 2.0), "hard_veto")]
        dominant, phase, demoted = select_dominant(candidates, NOW)
        assert dominant.event_type == "fomc"
        assert [r.event_type for r in demoted] == ["cpi"]

    def test_cpi_dominates_same_day_nfp(self):
        candidates = [(_rel("nfp", -1.0), "repricing"), (_rel("cpi", -1.5), "repricing")]
        dominant, _, demoted = select_dominant(candidates, NOW)
        assert dominant.event_type == "cpi"
        assert [r.event_type for r in demoted] == ["nfp"]

    def test_triple_overlap_fomc_wins(self):
        candidates = [
            (_rel("nfp", -1.0), "repricing"),
            (_rel("cpi", 1.0), "hard_veto"),
            (_rel("fomc", 2.0), "hard_veto"),
        ]
        dominant, _, demoted = select_dominant(candidates, NOW)
        assert dominant.event_type == "fomc"
        assert len(demoted) == 2

    def test_single_event_unchanged(self):
        candidates = [(_rel("cpi", 1.0), "hard_veto")]
        dominant, phase, demoted = select_dominant(candidates, NOW)
        assert dominant.event_type == "cpi" and phase == "hard_veto" and demoted == []

    def test_empty(self):
        dominant, phase, demoted = select_dominant([], NOW)
        assert dominant is None and phase == "none" and demoted == []


class TestSourceArbitration:
    def test_source_emits_only_dominant_direction(self):
        """CPI+FOMC 相邻：view 只由主导事件（FOMC）产出，且 trace 记录降级事件。"""
        rows = [
            {
                "event_id": "cpi.1",
                "event_time": (NOW + timedelta(hours=1)).isoformat(),
                "event_type": "cpi",
                "subtype": "cpi",
                "title": "CPI",
                "expected": 3.1,
            },
            {
                "event_id": "fomc.1",
                "event_time": (NOW + timedelta(hours=2)).isoformat(),
                "event_type": "fomc",
                "subtype": "fomc",
                "title": "FOMC",
                "expected": 5.5,
            },
        ]
        source = _source(rows, {"prob_change_7d": 0.2, "dfii10_delta_5d_bp": 12.0})
        view = source.evaluate(NOW)
        assert view.event_type == "fomc"
        assert view.direction == "short"
        assert any("demoted=cpi" in node for node in view.chain_trace)

    def test_source_open_block_comes_from_dominant(self):
        """CPI+NFP 同日：主导 CPI 无 actual 的 repricing 应 FAIL-OPEN，降级 NFP 不叠加封锁。"""
        rows = [
            {
                "event_id": "nfp.1",
                "event_time": (NOW - timedelta(hours=1)).isoformat(),
                "event_type": "nfp",
                "subtype": "employment_situation",
                "title": "NFP",
                "expected": 92.0,
            },
            {
                "event_id": "cpi.1",
                "event_time": (NOW - timedelta(hours=1.5)).isoformat(),
                "event_type": "cpi",
                "subtype": "cpi",
                "title": "CPI",
                "expected": 3.1,
            },
        ]
        source = _source(rows, {})
        payload = source.evaluate_gate_view(NOW)
        assert payload["component"]["event_type"] == "cpi"
        # 主导 CPI 无 actual → 降级放行；次事件不得再叠加 open_block=both
        assert payload["open_block"]["mode"] == "none"
