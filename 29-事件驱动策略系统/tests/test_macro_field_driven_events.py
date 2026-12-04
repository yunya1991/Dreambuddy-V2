"""字段驱动型宏观事件端到端测试（真实链路形态）。

背景：mm_events 新接入 boj/ecb/auction 官方日历行（无 expected/actual），
mm_metrics 数值（政策利率/拍卖尾差）由 MacroDalContext 注入。
铁律：这三类事件在**事后阶段**（release/repricing）由字段直接驱动方向，
不得被 no_consensus / in_line_print 拦截；事前阶段不得消费利率变化。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from event_driven.macro_calendar_source import MacroCalendarSource, canonical_release_type
from event_driven.macro_event_source import MacroEventSource

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _row(event_type: str, release_at: datetime, event_id: str) -> dict:
    """真实官方日历行形态：只有时刻与类型，无 expected/previous/actual。"""
    return {
        "event_id": event_id,
        "event_time": int(release_at.timestamp()),
        "event_type": event_type,
        "subtype": "",
        "source": "official_calendar",
        "title": "",
        "expected": None,
        "previous": None,
        "actual": None,
    }


def _source(row: dict, fields: dict) -> MacroEventSource:
    return MacroEventSource(
        calendar=MacroCalendarSource(provider=lambda: [row]),
        context_provider=lambda release, phase: fields,
    )


def test_canonical_aliases_cover_new_official_types():
    assert canonical_release_type("boj", "", "") == "boj"
    assert canonical_release_type("ecb", "", "") == "ecb"
    assert canonical_release_type("auction", "", "") == "auction"
    # 既有别名不回归
    assert canonical_release_type("retail", "", "") == "retail_sales"
    assert canonical_release_type("gdp", "", "") == "gdp"


def test_boj_hike_repricing_without_consensus_drives_short():
    """BOJ 会议后 2h（repricing）：利率 0.1→0.5 加息 → 套息平仓 short。"""
    row = _row("boj", NOW - timedelta(hours=2), "boj:2026-12-05")
    view = _source(row, {"boj_policy_rate": 0.5, "boj_policy_rate_prev": 0.1}).evaluate(NOW)
    assert view.event_type == "boj"
    assert view.phase == "repricing"
    assert view.direction == "short"
    assert view.reason == "boj_carry_unwind"
    assert view.open_block == "none"
    assert any("carry_unwind" in t for t in view.chain_trace)


def test_boj_hike_release_window_drives_short_without_actual():
    """BOJ 决议后 10 分钟（release）：无 actual 也应由利率字段驱动，而非封 20 分钟。"""
    row = _row("boj", NOW - timedelta(minutes=10), "boj:2026-12-05")
    view = _source(row, {"boj_policy_rate": 0.5, "boj_policy_rate_prev": 0.1}).evaluate(NOW)
    assert view.phase == "release"
    assert view.direction == "short"
    assert view.reason == "boj_carry_unwind"


def test_ecb_hike_without_consensus_drives_short():
    row = _row("ecb", NOW - timedelta(hours=2), "ecb:2026-12-05")
    view = _source(row, {"ecb_deposit_rate": 4.5, "ecb_deposit_rate_prev": 4.25}).evaluate(NOW)
    assert view.direction == "short"
    assert view.reason == "ecb_policy_spillover"
    assert any("ecb_spillover" in t for t in view.chain_trace)


def test_auction_tail_repricing_without_actual_drives_short():
    """拍卖收盘后：尾差 3.0bp + 投标倍数 2.0 → 流动性通道 short（无需 actual）。"""
    row = _row("auction", NOW - timedelta(hours=2), "auction:2026-12-03")
    view = _source(row, {"auction_tail_bp": 3.0, "auction_bid_to_cover": 2.0}).evaluate(NOW)
    assert view.event_type == "auction"
    assert view.direction == "short"
    assert view.reason == "liquidity_channel"
    assert any("liquidity_channel" in t for t in view.chain_trace)


def test_boj_unchanged_rate_fails_open_not_directional():
    """利率未变（0.5→0.5）：前置通道不命中，回退原流程，绝不定向。"""
    row = _row("boj", NOW - timedelta(hours=2), "boj:2026-12-05")
    view = _source(row, {"boj_policy_rate": 0.5, "boj_policy_rate_prev": 0.5}).evaluate(NOW)
    assert view.direction == "neutral"
    assert view.reason != "boj_carry_unwind"


def test_boj_pre_event_does_not_consume_rate_change():
    """事前阶段（会议前 6h）：利率字段不得驱动方向（加息尚未发生）。"""
    row = _row("boj", NOW + timedelta(hours=6), "boj:2026-12-19")
    view = _source(row, {"boj_policy_rate": 0.5, "boj_policy_rate_prev": 0.1}).evaluate(NOW)
    assert view.phase == "pre_event"
    assert view.direction == "neutral"
    assert view.reason != "boj_carry_unwind"
    assert view.open_block == "both"  # 无 consensus 事前封锁保持


def test_auction_missing_fields_fail_open():
    """拍卖字段全缺：回退原流程（repricing 无 actual → degraded tighten_only）。"""
    row = _row("auction", NOW - timedelta(hours=2), "auction:2026-12-03")
    view = _source(row, {}).evaluate(NOW)
    assert view.direction == "neutral"
    assert view.tighten_only is True
