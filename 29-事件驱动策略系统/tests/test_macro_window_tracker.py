"""RED: macro_window_tracker — 宏观事件事前/事中/事后窗口。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §4.1 A2
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from event_driven.macro_window_tracker import MacroWindowTracker

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
TRACKER = MacroWindowTracker()


def _at(hours: float = 0.0, minutes: float = 0.0) -> datetime:
    return NOW + timedelta(hours=hours, minutes=minutes)


class TestPreEvent:
    def test_outside_window(self):
        release = _at(hours=30)
        assert TRACKER.phase("cpi", release, NOW) == "none"

    def test_pre_event_24h(self):
        release = _at(hours=20)
        assert TRACKER.phase("cpi", release, NOW) == "pre_event"

    def test_hard_veto_4h(self):
        release = _at(hours=3, minutes=12)
        assert TRACKER.phase("cpi", release, NOW) == "hard_veto"

    def test_ppi_uses_shorter_window(self):
        release = _at(hours=20)
        assert TRACKER.phase("ppi", release, NOW) == "none"
        release = _at(hours=10)
        assert TRACKER.phase("ppi", release, NOW) == "pre_event"
        release = _at(hours=1)
        assert TRACKER.phase("ppi", release, NOW) == "hard_veto"


class TestDuringAndAfter:
    def test_release_minute(self):
        release = _at(minutes=-5)
        assert TRACKER.phase("cpi", release, NOW) == "release"

    def test_repricing_after_one_hour(self):
        release = _at(hours=-2)
        assert TRACKER.phase("cpi", release, NOW) == "repricing"

    def test_post_event_after_time_stop(self):
        release = _at(hours=-100)
        assert TRACKER.phase("cpi", release, NOW) == "post_event"

    def test_fomc_press_conference_low_confidence_window(self):
        # 14:00 决议 → 14:30 发布会之间不是 release，而是 press_conf
        release = _at(minutes=-10)
        assert TRACKER.phase("fomc", release, NOW) == "press_conf"
        release = _at(minutes=-45)
        assert TRACKER.phase("fomc", release, NOW) == "release"


class TestGuards:
    def test_missing_release_is_none(self):
        assert TRACKER.phase("cpi", None, NOW) == "none"

    def test_hours_to_release(self):
        release = _at(hours=3, minutes=12)
        assert TRACKER.hours_to_release(release, NOW) == 3.2
        assert TRACKER.hours_to_release(None, NOW) is None

    def test_hard_veto_helper(self):
        assert TRACKER.is_directional_block_phase("hard_veto") is True
        assert TRACKER.is_directional_block_phase("pre_event") is True
        assert TRACKER.is_directional_block_phase("press_conf") is False
        assert TRACKER.is_directional_block_phase("none") is False
