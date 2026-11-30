"""test_policy_clock.py — G-04 RED：政策底→市场底冷却状态机。

TODO: docs/TODO-理论落地清单.md G-04
RESEARCH: docs/RESEARCH-周期regime与三底leadlag-v0.1.md §4.3

契约：
    * 仅 policy_support / policy_tightening 事件推进 policy_clock；
    * 冷却期（10 个交易日）内不因信号衰减而解除门禁（保持 active）；
    * 60 个交易日后重新武装（rearmed=True，新事件开启新周期）；
    * 60 天内重复政策事件不重置起点（避免无限续命）；
    * 非政策事件完全不受影响；缺失/异常 FAIL-OPEN。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)  # 周一


def add_weekdays(start: datetime, n: int) -> datetime:
    """向后推 n 个工作日（UTC，简化日历，不含节假日）。"""
    moment = start
    added = 0
    while added < n:
        moment += timedelta(days=1)
        if moment.weekday() < 5:
            added += 1
    return moment


def _gate(tmp_path, **kwargs):
    import event_driven.event_gate_runner as m

    return m.EventGateRunner(tmp_path / "event_veto_state.json", mode="live", **kwargs)


def _news(
    event_id: str,
    event_type: str,
    title: str,
    importance: float = 90.0,
    *,
    published_at: datetime | None = None,
) -> dict:
    return {
        "event_id": event_id,
        "title": title,
        "event_type": event_type,
        "topic": "rates_policy",
        "scope": "macro",
        "symbols": ["MACRO"],
        "importance": importance,
        "parts": {"source": 0.9, "corroboration": 1.0},
        "published_at": (published_at or NOW).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _policy_track(items: list[dict], *, now: datetime = NOW):
    import event_driven.news_event_source as m

    return m.NewsEventSource().aggregate(items, now=now)


def _empty_track(*, now: datetime):
    import event_driven.news_event_source as m

    return m.NewsEventSource().aggregate([], now=now)


def test_policy_support_starts_cooldown(tmp_path):
    gate = _gate(tmp_path)
    track = _policy_track(
        [_news(f"P{i}", "policy_support", "国务院部署稳市场措施") for i in range(3)]
    )
    state = gate.update(track, now=NOW)
    assert state["state"] == "active"
    clock = state["policy_clock"]
    assert clock["kind"] == "policy_support"
    assert clock["trading_days"] == 0
    assert clock["cooldown"] is True


def test_cooldown_holds_gate_when_signal_fades(tmp_path):
    gate = _gate(tmp_path)
    gate.update(
        _policy_track([_news(f"P{i}", "policy_support", "国务院部署稳市场措施") for i in range(3)]),
        now=NOW,
    )

    faded = add_weekdays(NOW, 3)
    state = gate.update(_empty_track(now=faded), now=faded)
    assert state["policy_clock"]["trading_days"] == 3
    assert state["policy_clock"]["cooldown"] is True
    assert state["state"] == "active", "冷却期内不得解除门禁"
    assert state["targets"], "冷却期应保留上一轮 targets"
    assert "policy_cooldown" in state["reason"]


def test_cooldown_expires_after_ten_trading_days(tmp_path):
    gate = _gate(tmp_path)
    gate.update(
        _policy_track([_news(f"P{i}", "policy_support", "国务院部署稳市场措施") for i in range(3)]),
        now=NOW,
    )

    later = add_weekdays(NOW, 11)
    state = gate.update(_empty_track(now=later), now=later)
    assert state["policy_clock"]["trading_days"] == 11
    assert state["policy_clock"]["cooldown"] is False
    assert state["state"] == "inactive"


def test_repeated_policy_event_does_not_reset_clock(tmp_path):
    gate = _gate(tmp_path)
    gate.update(
        _policy_track([_news(f"P{i}", "policy_support", "国务院部署稳市场措施") for i in range(3)]),
        now=NOW,
    )

    again = add_weekdays(NOW, 5)
    state = gate.update(
        _policy_track(
            [_news("P2", "policy_support", "汇金入场买入", published_at=again)], now=again
        ),
        now=again,
    )
    clock = state["policy_clock"]
    assert clock["since"].startswith(NOW.strftime("%Y-%m-%d"))
    assert clock["events"] == 2
    assert clock["trading_days"] == 5


def test_second_bottom_rearms_after_sixty_trading_days(tmp_path):
    gate = _gate(tmp_path)
    gate.update(
        _policy_track([_news(f"P{i}", "policy_support", "国务院部署稳市场措施") for i in range(3)]),
        now=NOW,
    )

    later = add_weekdays(NOW, 61)
    state = gate.update(
        _policy_track(
            [_news("P2", "policy_support", "汇金入场买入", published_at=later)], now=later
        ),
        now=later,
    )
    clock = state["policy_clock"]
    assert clock["since"].startswith(later.strftime("%Y-%m-%d"))
    assert clock["events"] == 1
    assert clock["trading_days"] == 0
    assert clock["rearmed"] is True


def test_non_policy_event_has_no_clock(tmp_path):
    gate = _gate(tmp_path)
    track = _policy_track([_news("W1", "geopolitical_conflict", "中东爆发战争，空袭升级")])
    state = gate.update(track, now=NOW)
    assert state.get("policy_clock") is None


def test_policy_clock_can_be_disabled_by_env(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT_POLICY_CLOCK", "0")
    gate = _gate(tmp_path)
    state = gate.update(
        _policy_track([_news("P1", "policy_support", "国务院部署稳市场措施")]), now=NOW
    )
    assert state.get("policy_clock") is None
