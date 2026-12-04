"""test_event_gate_runner.py — P0-3 RED：VetoState 生成与滞回状态机

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §4.1 / §5.2 / §6
依赖: event_driven/news_event_source.py（已实现）

被测模块（尚未实现）: event_driven/event_gate_runner.py

契约:
    EventGateRunner(state_path, *, audit_path=None, on=0.75, off=0.55,
                    stale_after_s=1800, mode="shadow")
    .update(track | None, *, now=None) -> dict    # 返回并原子落盘 VetoState
    .load_state() -> dict | None                  # 半截/损坏 JSON 容错

状态机（§5.2）:
    max_strength ≥ on            → active
    此前 active/hold 且 ≥ off    → hold（滞回）
    其余                          → inactive（targets=[]）
    direction=neutral 的 target 不得触发门禁
    上次状态 updated_at 超过 stale_after_s 且本次无新 track → degraded + inactive
"""

from __future__ import annotations  # noqa: I001

import json
import re
from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.event_gate_runner as m

    return m


def _target(bucket="crypto_l1l2", direction="short", strength=0.8, symbols=("BTC",)):
    from event_driven.news_event_source import NewsTarget

    return NewsTarget(
        asset_class=bucket,
        direction=direction,
        strength=strength,
        score=-strength,
        heat=1.0,
        symbols=tuple(symbols),
        event_ids=("EV-1",),
    )


def _track(targets=None, as_of=None):
    from event_driven.news_event_source import NewsTrack

    return NewsTrack(
        targets={t.asset_class: t for t in (targets or [])},
        symbol_hits={},
        sentiment_score=0.3,
        as_of=(as_of or NOW).isoformat(),
    )


def _runner(tmp_path, **kwargs):
    return _mod().EventGateRunner(tmp_path / "event_veto_state.json", **kwargs)


# ================================================================
# A. Schema 与状态机
# ================================================================


def test_active_when_strength_above_on(tmp_path):
    state = _runner(tmp_path).update(_track([_target(strength=0.8)]), now=NOW)
    assert state["schema_version"] == "1.3"
    assert state["state"] == "active"
    assert state["thresholds"] == {"on": 0.75, "off": 0.55, "close": 0.85}
    assert state["updated_at"].startswith("2026-11-30")
    assert len(state["targets"]) == 1
    target = state["targets"][0]
    assert target["asset_class"] == "crypto_l1l2"
    assert target["direction"] == "short"
    assert 0.0 <= target["strength"] <= 1.0
    assert target["pulse"]["phase"] == "acute"
    assert target["pulse"]["handoff_weight"] == 1.0
    assert target["symbols"] == ["BTC"]
    assert re.match(r"^EG-\d{8}-\d{6}-\d{4}$", state["audit_id"])
    assert state["degraded"] is False


def _target_ev(event_ids, strength=0.8):
    from event_driven.news_event_source import NewsTarget

    return NewsTarget(
        asset_class="crypto_l1l2",
        direction="short",
        strength=strength,
        score=-strength,
        heat=1.0,
        symbols=("BTC",),
        event_ids=tuple(event_ids),
    )


def test_target_persists_event_ids(tmp_path):
    state = _runner(tmp_path).update(_track([_target()]), now=NOW)
    assert state["targets"][0]["event_ids"] == ["EV-1"]


def test_new_event_refreshes_pulse_across_ticks(tmp_path):
    """新 event_id 到来 → 脉冲 elapsed_h 重置为 0（SPEC §5.2 t=距最近事件）。"""
    runner = _runner(tmp_path)
    s1 = runner.update(_track([_target_ev(("EV-1",))]), now=NOW)
    assert s1["targets"][0]["pulse"]["elapsed_h"] == 0.0
    # +5h 内（< MAX_HOLD 6h）：同一事件 → 正常累加
    s2 = runner.update(_track([_target_ev(("EV-1",))]), now=NOW + timedelta(hours=5))
    assert abs(s2["targets"][0]["pulse"]["elapsed_h"] - 5.0) < 1e-6
    # 新事件 → 重置为 0
    s3 = runner.update(_track([_target_ev(("EV-1", "EV-2"))]), now=NOW + timedelta(hours=5.5))
    assert s3["targets"][0]["pulse"]["elapsed_h"] == 0.0


def test_hold_hysteresis_between_off_and_on(tmp_path):
    runner = _runner(tmp_path)
    runner.update(_track([_target(strength=0.8)]), now=NOW)
    state = runner.update(_track([_target(strength=0.6)]), now=NOW + timedelta(minutes=5))
    assert state["state"] == "hold"
    assert state["targets"][0]["pulse"]["phase"] == "decay"
    assert 0.0 < state["targets"][0]["pulse"]["handoff_weight"] < 1.0


def test_inactive_below_off(tmp_path):
    runner = _runner(tmp_path)
    runner.update(_track([_target(strength=0.8)]), now=NOW)
    # 超过 MIN_HOLD(30min) 后跌破 off 才退出；窗口内不退出见下一条测试
    state = runner.update(_track([_target(strength=0.4)]), now=NOW + timedelta(minutes=40))
    assert state["state"] == "inactive"
    assert state["targets"] == []


def test_min_hold_prevents_exit_within_30min(tmp_path):
    """SPEC §5.3：active 后 30min 内即使跌破 off 也不退出（防抖）。"""
    runner = _runner(tmp_path)
    runner.update(_track([_target(strength=0.8)]), now=NOW)
    state = runner.update(_track([_target(strength=0.4)]), now=NOW + timedelta(minutes=10))
    assert state["state"] == "active"
    assert state["active_since"] is not None


def test_neutral_target_does_not_trigger(tmp_path):
    state = _runner(tmp_path).update(_track([_target(direction="neutral", strength=0.9)]), now=NOW)
    assert state["state"] == "inactive"
    assert state["targets"] == []


def test_elapsed_hours_accumulate_for_same_direction(tmp_path):
    runner = _runner(tmp_path)
    runner.update(_track([_target(strength=0.8)]), now=NOW)
    state = runner.update(_track([_target(strength=0.8)]), now=NOW + timedelta(hours=2))
    assert state["targets"][0]["pulse"]["elapsed_h"] >= 2.0


# ================================================================
# B. 落盘健壮性
# ================================================================


def test_atomic_write_and_no_tmp_left(tmp_path):
    path = tmp_path / "event_veto_state.json"
    _mod().EventGateRunner(path).update(_track([_target()]), now=NOW)
    assert path.exists()
    assert not path.with_suffix(".json.tmp").exists()
    json.loads(path.read_text(encoding="utf-8"))  # 必须是完整 JSON


def test_corrupted_state_recovers(tmp_path):
    path = tmp_path / "event_veto_state.json"
    path.write_text('{"schema_version": "1.1", "targets": [', encoding="utf-8")
    runner = _mod().EventGateRunner(path)
    state = runner.update(_track([_target()]), now=NOW)
    assert state["degraded"] is True
    assert state["state"] == "active"
    json.loads(path.read_text(encoding="utf-8"))


def test_stale_state_without_track_degrades(tmp_path):
    path = tmp_path / "event_veto_state.json"
    runner = _mod().EventGateRunner(path, stale_after_s=1800)
    runner.update(_track([_target()]), now=NOW)
    state = runner.update(None, now=NOW + timedelta(hours=2))
    assert state["state"] == "inactive"
    assert state["degraded"] is True
    assert "stale" in state["reason"].lower()


def test_audit_appended(tmp_path):
    audit = tmp_path / "event_gate_audit.jsonl"
    runner = _mod().EventGateRunner(tmp_path / "event_veto_state.json", audit_path=audit)
    runner.update(_track([_target()]), now=NOW)
    runner.update(_track([_target(strength=0.3)]), now=NOW + timedelta(minutes=40))
    lines = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 2
    assert lines[0]["state"] == "active"
    assert lines[1]["state"] == "inactive"
    for record in lines:
        assert "audit_id" in record
        assert "updated_at" in record


def test_components_news_present(tmp_path):
    state = _runner(tmp_path).update(_track([_target()]), now=NOW)
    news = state["components"]["news"]
    assert news["window_h"] == 24
    assert isinstance(news["events"], list)
    assert "macro" in state["components"]


def test_components_news_carries_real_headline_metadata(tmp_path):
    from event_driven.news_event_source import NewsEventSource

    source = NewsEventSource(min_importance=50, min_corroboration=0.5, window_h=48)
    track = source.aggregate(
        [
            {
                "id": "N-HEADLINE-1",
                "title": "美国11月CPI同比超预期上行，通胀担忧升温",
                "event_type": "macro_data",
                "scope": "macro",
                "symbols": ["MACRO"],
                "importance": 100.0,
                "source_count": 3,
                "published_at": NOW.isoformat(),
                "actor": "fed",
                "surprise": 0.9,
                "credibility": 0.9,
                "capacity": 0.8,
                "institutional": 0.9,
                "follow_through": 0.8,
            }
        ],
        now=NOW,
    )
    assert track.targets
    state = _runner(tmp_path, on=0.05, off=0.05).update(track, now=NOW)
    events = state["components"]["news"]["events"]
    assert events
    assert events[0]["title"].startswith("美国11月CPI")
    assert events[0]["event_type"] == "macro_data"
    assert events[0]["importance"] == 100.0
    assert events[0]["published_at"] == NOW.isoformat()


def test_notifier_fires_only_on_transition_to_active(tmp_path):
    events = []
    runner = _runner(tmp_path, notifier=events.append)
    runner.update(_track([_target()]), now=NOW)
    assert len(events) == 1
    assert events[0]["state"] == "active"
    runner.update(_track([_target()]), now=NOW + timedelta(seconds=60))
    assert len(events) == 1


def test_notifier_fires_once_when_escalating_into_close_tier(tmp_path):
    """已在 active 时，首次跨入 close_on（0.85）补发一次风险升级预警，不重复。"""
    events = []
    runner = _runner(tmp_path, notifier=events.append)
    runner.update(_track([_target(strength=0.80)]), now=NOW)
    assert len(events) == 1
    runner.update(_track([_target(strength=0.88)]), now=NOW + timedelta(seconds=60))
    assert len(events) == 2
    assert events[1]["targets"][0]["strength"] >= 0.85
    runner.update(_track([_target(strength=0.88)]), now=NOW + timedelta(seconds=120))
    assert len(events) == 2


def test_regime_multiplier_scales_target_strength(tmp_path):
    def provider(_moment):
        return {
            "available": True,
            "label": "risk_off",
            "confirmed": True,
            "strength_multiplier": 0.85,
        }

    state = _runner(tmp_path, regime_provider=provider).update(
        _track([_target(strength=0.8)]), now=NOW
    )
    assert state["targets"][0]["strength"] == round(state["targets"][0]["strength"], 6)
    assert state["targets"][0]["strength"] < 0.8
    assert state["components"]["regime"]["label"] == "risk_off"


def test_regime_provider_error_fails_open(tmp_path):
    def provider(_moment):
        raise RuntimeError("regime down")

    state = _runner(tmp_path, regime_provider=provider).update(
        _track([_target(strength=0.8)]), now=NOW
    )
    assert state["targets"][0]["strength"] > 0
    assert state["components"]["regime"]["reason"] == "provider_error"
    assert state["components"]["regime"]["strength_multiplier"] == 1.0
