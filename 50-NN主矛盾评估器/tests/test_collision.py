"""P2-3：同币 43/11 碰撞与单源事件（不预合并）。"""

from __future__ import annotations

from datetime import datetime, timezone

from core.path_synthesis import detect_collisions, synthesize_paths

NOW = datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)


def _ev(source, direction, confidence=0.7, symbol="BTC-USDT-SWAP"):
    return {
        "source": source,
        "symbol": symbol,
        "direction": direction,
        "confidence": confidence,
        "horizon": "days",
        "ts": "2026-12-02T00:00:00Z",
        "expires_at": "2026-12-04T00:00:00Z",
        "provenance": "42-bus",
        "payload": {},
    }


def test_conflict_keeps_both_paths_and_emits_collision():
    paths = synthesize_paths(
        [_ev("43-strategic", "long"), _ev("11-bcrm-tactical", "short")], now=NOW
    )
    assert len(paths) == 2
    events = detect_collisions(paths)
    assert len(events) == 1
    event = events[0]
    assert event["type"] == "collision"
    assert event["symbol"] == "BTC"
    assert event["conflict"] is True
    assert {"43-strategic", "11-bcrm-tactical"} <= set(event["sources"])
    assert len(event["path_ids"]) == 2


def test_same_direction_is_collision_without_conflict():
    paths = synthesize_paths([_ev("43-strategic", "long"), _ev("11-bcrm", "long")], now=NOW)
    event = detect_collisions(paths)[0]
    assert event["type"] == "collision"
    assert event["conflict"] is False


def test_mixed_symbol_formats_still_collide():
    """43 用 BTC/USDT、11 用 BTC，归并后必须识别为同币碰撞。"""
    paths = synthesize_paths(
        [
            _ev("43-strategic", "long", symbol="BTC/USDT"),
            _ev("11-bcrm-tactical", "short", symbol="BTC"),
        ],
        now=NOW,
    )
    event = detect_collisions(paths)[0]
    assert event["type"] == "collision"
    assert event["symbol"] == "BTC"
    assert event["conflict"] is True


def test_single_side_emits_single_source():
    paths = synthesize_paths([_ev("43-strategic", "long")], now=NOW)
    event = detect_collisions(paths)[0]
    assert event["type"] == "single_source"
    assert event["side"] == "macro"
    assert event["sources"] == ["43-strategic"]
