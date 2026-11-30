"""test_veto_reader.py — VetoState 消费契约（SPEC-29 §4.1 / §4.3 / §7.3）。

覆盖：缺失/损坏容错、TTL、30min 保持、shadow 不拦、方向冲突、强度边界、类别定向。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from event_driven.veto_reader import (
    bucket_of,
    check_veto,
    evaluate_symbol_veto,
    load_veto_state,
)

NOW = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)


def _write_state(
    tmp_path,
    *,
    mode="live",
    state="active",
    age_s=10.0,
    targets=None,
    degraded=False,
    updated_at=None,
):
    moment = updated_at or (NOW - timedelta(seconds=age_s))
    payload = {
        "schema_version": "1.1",
        "updated_at": moment.isoformat(),
        "mode": mode,
        "state": state,
        "thresholds": {"on": 0.75, "off": 0.55},
        "targets": (
            targets
            if targets is not None
            else [
                {
                    "asset_class": "crypto_l1l2",
                    "direction": "short",
                    "strength": 0.83,
                    "event_ids": ["EV-1"],
                }
            ]
        ),
        "audit_id": "EG-TEST-0001",
        "degraded": degraded,
    }
    path = tmp_path / "event_veto_state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _match(path, symbol="BTC-USDT-SWAP", direction="long", **kwargs):
    return evaluate_symbol_veto(symbol, direction, path=str(path), now=NOW, **kwargs)


def test_bucket_of_normalizes_inst_id():
    assert bucket_of("BTC-USDT-SWAP") == "crypto_l1l2"
    assert bucket_of("DOGE-USDT-SWAP") == "crypto_l3l4"
    assert bucket_of("XAU-USDT-SWAP") == "precious_metal"
    assert bucket_of("") is None


def test_missing_file_fail_open(tmp_path):
    view = load_veto_state(tmp_path / "nope.json", now=NOW)
    assert view["available"] is False and view["enforce"] is False
    assert _match(tmp_path / "nope.json")["vetoed"] is False


def test_corrupt_json_fail_open(tmp_path):
    path = tmp_path / "event_veto_state.json"
    path.write_text('{"state": "active"', encoding="utf-8")
    view = load_veto_state(path, now=NOW)
    assert view["available"] is False and view["reason"] == "state_corrupt"
    assert _match(path)["vetoed"] is False


def test_fresh_active_opposite_vetoes(tmp_path):
    path = _write_state(tmp_path)
    verdict = _match(path)
    assert verdict["vetoed"] is True
    assert verdict["match"]["asset_class"] == "crypto_l1l2"
    assert verdict["match"]["direction"] == "short"
    assert verdict["match"]["event_ids"] == ["EV-1"]


def test_same_direction_not_vetoed(tmp_path):
    path = _write_state(tmp_path)
    assert _match(path, direction="short")["vetoed"] is False


def test_strength_boundary(tmp_path):
    below = _write_state(
        tmp_path, targets=[{"asset_class": "crypto_l1l2", "direction": "short", "strength": 0.749}]
    )
    assert _match(below)["vetoed"] is False
    at = _write_state(
        tmp_path, targets=[{"asset_class": "crypto_l1l2", "direction": "short", "strength": 0.75}]
    )
    assert _match(at)["vetoed"] is True


def test_asset_class_is_directional(tmp_path):
    """黄金 target 不得拦加密单（禁止"利空就平所有多单"的外溢）。"""
    path = _write_state(
        tmp_path, targets=[{"asset_class": "precious_metal", "direction": "short", "strength": 0.9}]
    )
    assert _match(path)["vetoed"] is False
    assert _match(path, symbol="XAU-USDT-SWAP")["vetoed"] is True


def test_shadow_mode_never_enforces(tmp_path):
    path = _write_state(tmp_path, mode="shadow")
    view = load_veto_state(path, now=NOW)
    assert view["state"] == "active" and view["enforce"] is False
    assert _match(path)["vetoed"] is False


def test_stale_within_hold_window_still_enforces(tmp_path):
    """SPEC §7.3：超过 300s 但在 30min 保持窗内且曾 active → 继续拦，标记 degraded。"""
    path = _write_state(tmp_path, age_s=600)
    view = load_veto_state(path, now=NOW)
    assert view["fresh"] is False and view["available"] is True and view["degraded"] is True
    verdict = _match(path)
    assert verdict["vetoed"] is True and verdict["match"]["degraded"] is True


def test_stale_beyond_hold_window_fail_open(tmp_path):
    path = _write_state(tmp_path, age_s=1900)
    assert load_veto_state(path, now=NOW)["enforce"] is False
    assert _match(path)["vetoed"] is False


def test_naive_updated_at_treated_as_utc(tmp_path):
    naive = (NOW - timedelta(seconds=10)).replace(tzinfo=None)
    path = _write_state(tmp_path, updated_at=naive)
    assert load_veto_state(path, now=NOW)["fresh"] is True


def test_inactive_state_not_enforced(tmp_path):
    path = _write_state(tmp_path, state="inactive", targets=[])
    assert load_veto_state(path, now=NOW)["enforce"] is False
    assert _match(path)["vetoed"] is False


def test_check_veto_no_enforce_returns_none(tmp_path):
    view = load_veto_state(_write_state(tmp_path, mode="shadow"), now=NOW)
    assert check_veto(view, "crypto_l1l2", "long") is None
