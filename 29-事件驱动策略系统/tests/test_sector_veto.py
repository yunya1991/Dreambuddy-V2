"""test_sector_veto.py — 赛道层门禁消费与契约（SPEC-29 赛道层 §4.6 / §5 / §8）。

覆盖：赛道拦截、同向放行、阈值边界、标的层优先、冲突放行、shadow、过期、类别层回退、
schema 1.1 兼容、runner 落盘。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from event_driven.event_gate_runner import EventGateRunner
from event_driven.news_event_source import NewsTrack
from event_driven.veto_reader import evaluate_symbol_veto

NOW = datetime(2026, 11, 30, 10, 32, tzinfo=timezone.utc)
MU = "MU-USDT-SWAP"


def _sector_target(
    *,
    strength=0.71,
    direction="long",
    symbols=("MU",),
    sector_id="semiconductor.ai_memory",
    expires_in_h=2.0,
):
    return {
        "sector_id": sector_id,
        "direction": direction,
        "strength": strength,
        "polarity": "positive" if direction == "long" else "negative",
        "symbols": list(symbols),
        "peer_evidence": ["SKHY"],
        "event_ids": ["e1"],
        "evidence": {"matched": ["SKHY"], "dimensions": 3, "breadth": 1, "leader_move": 0.062},
        "thresholds": {"on": 0.65, "off": 0.50},
        "expires_at": (NOW + timedelta(hours=expires_in_h)).isoformat(),
    }


def _write_state(
    path,
    *,
    mode="live",
    state="active",
    age_s=10.0,
    targets=None,
    sectors=None,
    symbols=None,
    conflict=False,
    include_sector=True,
):
    payload = {
        "schema_version": "1.2",
        "updated_at": (NOW - timedelta(seconds=age_s)).isoformat(),
        "mode": mode,
        "state": state,
        "thresholds": {"on": 0.75, "off": 0.55},
        "targets": targets or [],
    }
    if include_sector:
        payload["sector_targets"] = sectors or []
        payload["symbol_targets"] = symbols or []
        payload["components"] = {
            "sector": {
                "available": True,
                "conflict": conflict,
                "thresholds": {"on": 0.65, "off": 0.50},
            }
        }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_sector_layer_blocks_opposite_short(tmp_path):
    path = _write_state(tmp_path / "state.json", sectors=[_sector_target()])
    verdict = evaluate_symbol_veto(MU, "short", path=path, now=NOW)
    assert verdict["vetoed"] is True
    assert verdict["match"]["layer"] == "sector"
    assert verdict["match"]["reason_code"] == "EVENT_SECTOR_VETO_29"
    assert verdict["match"]["sector_id"] == "semiconductor.ai_memory"


def test_same_direction_is_allowed(tmp_path):
    path = _write_state(tmp_path / "state.json", sectors=[_sector_target()])
    assert evaluate_symbol_veto(MU, "long", path=path, now=NOW)["vetoed"] is False


def test_below_threshold_is_allowed(tmp_path):
    path = _write_state(tmp_path / "state.json", sectors=[_sector_target(strength=0.60)])
    assert evaluate_symbol_veto(MU, "short", path=path, now=NOW)["vetoed"] is False


def test_symbol_layer_takes_priority(tmp_path):
    path = _write_state(
        tmp_path / "state.json",
        sectors=[_sector_target(strength=0.70)],
        symbols=[
            {
                "symbol": "MU",
                "direction": "long",
                "strength": 0.80,
                "event_ids": ["e2"],
                "expires_at": (NOW + timedelta(hours=2)).isoformat(),
            }
        ],
    )
    verdict = evaluate_symbol_veto(MU, "short", path=path, now=NOW)
    assert verdict["vetoed"] is True
    assert verdict["match"]["layer"] == "symbol"
    assert verdict["match"]["reason_code"] == "EVENT_SYMBOL_VETO_29"


def test_conflict_releases_sector_layer(tmp_path):
    path = _write_state(tmp_path / "state.json", sectors=[_sector_target()], conflict=True)
    assert evaluate_symbol_veto(MU, "short", path=path, now=NOW)["vetoed"] is False


def test_shadow_mode_never_vetoes(tmp_path):
    path = _write_state(tmp_path / "state.json", mode="shadow", sectors=[_sector_target()])
    assert evaluate_symbol_veto(MU, "short", path=path, now=NOW)["vetoed"] is False


def test_expired_sector_target_is_ignored(tmp_path):
    path = _write_state(tmp_path / "state.json", sectors=[_sector_target(expires_in_h=-1.0)])
    assert evaluate_symbol_veto(MU, "short", path=path, now=NOW)["vetoed"] is False


def test_class_layer_fallback_keeps_working(tmp_path):
    path = _write_state(
        tmp_path / "state.json",
        targets=[
            {
                "asset_class": "us_index",
                "direction": "long",
                "strength": 0.90,
                "event_ids": ["e3"],
            }
        ],
    )
    verdict = evaluate_symbol_veto("US500-USDT-SWAP", "short", path=path, now=NOW)
    assert verdict["vetoed"] is True
    assert verdict["match"]["layer"] == "class"
    assert verdict["match"]["reason_code"] == "EVENT_VETO_29"


def test_schema_11_state_is_compatible(tmp_path):
    path = _write_state(tmp_path / "state.json", include_sector=False)
    verdict = evaluate_symbol_veto(MU, "short", path=path, now=NOW)
    assert verdict["vetoed"] is False
    assert verdict["view"]["available"] is True


def test_runner_writes_sector_targets(tmp_path):
    runner = EventGateRunner(tmp_path / "state.json", mode="shadow")
    track = NewsTrack(sector_targets=(_sector_target(),))
    state = runner.update(track, now=NOW)
    assert state["schema_version"] == "1.3"
    assert len(state["sector_targets"]) == 1
    assert state["components"]["sector"]["available"] is True
    assert state["components"]["sector"]["conflict"] is False
    # 类别层 inactive 时，赛道层必须能独立把状态置为 active
    assert state["state"] == "active"


def test_runner_sector_can_be_disabled(tmp_path):
    runner = EventGateRunner(tmp_path / "state.json", mode="shadow", sector_enabled=False)
    track = NewsTrack(sector_targets=(_sector_target(),))
    state = runner.update(track, now=NOW)
    assert state["sector_targets"] == []
    assert state["components"]["sector"]["available"] is False


def test_runner_flags_conflict_and_releases(tmp_path):
    runner = EventGateRunner(tmp_path / "state.json", mode="live")
    track = NewsTrack(
        sector_targets=(
            _sector_target(direction="long", strength=0.8),
            _sector_target(direction="short", strength=0.8, sector_id="semiconductor.eda_ip"),
        )
    )
    state = runner.update(track, now=NOW)
    assert state["components"]["sector"]["conflict"] is True
    assert state["sector_targets"] == []
