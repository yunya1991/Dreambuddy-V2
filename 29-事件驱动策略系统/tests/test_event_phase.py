"""事件阶段判定：pre / announce / post / unknown。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def test_two_hours_before_release_is_pre():
    from event_driven.event_phase import phase_of

    assert phase_of(NOW + timedelta(hours=2), NOW) == "pre"


def test_within_announce_window_is_observe_only_phase():
    from event_driven.event_phase import phase_of

    assert phase_of(NOW + timedelta(minutes=30), NOW) == "announce"
    assert phase_of(NOW - timedelta(minutes=30), NOW) == "announce"
    assert phase_of(NOW, NOW) == "announce"


def test_after_announce_window_is_post():
    from event_driven.event_phase import phase_of

    assert phase_of(NOW - timedelta(hours=1), NOW) == "post"


def test_beyond_pre_window_is_unknown():
    from event_driven.event_phase import phase_of

    assert phase_of(NOW + timedelta(hours=73), NOW) == "unknown"


def test_missing_or_invalid_release_at_is_unknown():
    from event_driven.event_phase import phase_of

    assert phase_of(None, NOW) == "unknown"
    assert phase_of("not-a-time", NOW) == "unknown"


def test_iso_string_and_naive_datetime_are_supported():
    from event_driven.event_phase import phase_of

    assert phase_of((NOW + timedelta(hours=1)).isoformat(), NOW) == "pre"
    naive = (NOW + timedelta(hours=1)).replace(tzinfo=None)
    assert phase_of(naive, NOW) == "pre"
