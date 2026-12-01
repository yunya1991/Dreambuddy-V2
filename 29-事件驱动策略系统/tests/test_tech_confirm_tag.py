"""tech_confirm 审计标签测试：只加字段，不改方向/强度/执行。"""

from __future__ import annotations

from datetime import datetime, timezone

import event_driven.event_gate_runner as gate
from event_driven.news_event_source import NewsTarget, NewsTrack

NOW = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc)


def _target() -> NewsTarget:
    return NewsTarget(
        asset_class="crypto_l1l2",
        direction="short",
        strength=0.8,
        score=-0.8,
        heat=1.0,
        symbols=("BTC",),
        event_ids=("EV-1",),
    )


def _track(with_meta: bool = True) -> NewsTrack:
    meta = {"EV-1": {"published_at": NOW.isoformat(), "importance": 100}} if with_meta else {}
    return NewsTrack(
        targets={"crypto_l1l2": _target()},
        symbol_hits={},
        sentiment_score=0.3,
        as_of=NOW.isoformat(),
        event_meta=meta,
    )


def _runner(tmp_path):
    return gate.EventGateRunner(tmp_path / "state.json")


def test_tech_confirm_tag_is_audit_only(tmp_path, monkeypatch):
    monkeypatch.setattr(
        gate,
        "confirm_event",
        lambda bucket, moment, direction: {
            "available": True,
            "confirmed": True,
            "reason": "ok",
            "vol_ratio": 2.0,
            "above_ma": False,
            "entry_ts": moment.isoformat(),
        },
    )
    state = _runner(tmp_path).update(_track(), now=NOW)
    target = state["targets"][0]
    assert target["direction"] == "short"
    assert target["strength"] == 0.8
    assert target["tech_confirm"] == {
        "available": True,
        "confirmed": True,
        "reason": "ok",
        "vol_ratio": 2.0,
        "above_ma": False,
        "entry_ts": NOW.isoformat(),
    }
    assert state["state"] == "active"


def test_tech_confirm_unavailable_is_null(tmp_path, monkeypatch):
    monkeypatch.setattr(
        gate,
        "confirm_event",
        lambda bucket, moment, direction: {
            "available": False,
            "confirmed": False,
            "reason": "no_hourly_series",
        },
    )
    target = _runner(tmp_path).update(_track(), now=NOW)["targets"][0]
    assert target["tech_confirm"]["available"] is False
    assert target["tech_confirm"]["confirmed"] is None
    assert target["tech_confirm"]["reason"] == "no_hourly_series"


def test_tech_confirm_without_event_time_is_null(tmp_path):
    target = _runner(tmp_path).update(_track(with_meta=False), now=NOW)["targets"][0]
    assert target["tech_confirm"]["available"] is False
    assert target["tech_confirm"]["reason"] == "no_event_time"
