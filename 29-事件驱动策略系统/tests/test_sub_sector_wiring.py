"""test_sub_sector_wiring.py — P2 RED：子板块层接入裁决与门禁

SPEC: docs/SPEC-29美股子板块细分与事件推演-v0.1.md §4 / §5
PLAN: docs/PLAN-29美股子板块细分与事件推演-v0.1.md P2-1 ~ P2-5

被测:
    event_driven/event_arbiter_adapter.py  build_sub_sector_impacts
    event_driven/veto_reader.py            check_sub_sector_veto
    event_driven/event_gate_runner.py      _apply_arbiter 写入 sub_sector_*

硬约束:
    - `EVENT_SUB_SECTOR_MODE=off` 时 12 桶 asset_impacts 与基线逐字节一致；
    - shadow 只写审计与前端，门禁不消费；
    - live 才消费，且需 view.sub_sector_enforce=True；
    - VetoState schema 升 1.5，只增字段。
"""

from __future__ import annotations  # noqa: I001

import json
from datetime import datetime, timezone

NOW = datetime(2026, 12, 22, 6, 0, tzinfo=timezone.utc)


def _adapter():
    import event_driven.event_arbiter_adapter as a

    return a


def _reader():
    import event_driven.veto_reader as r

    return r


def _macro_payload(*, mode: str = "long", strength: float = 0.9) -> dict:
    """A 类：贸易政策升级（芯片管制）。"""
    return {
        "component": {
            "event_type": "trade_policy",
            "direction": "short",
            "strength": strength,
            "confidence": 0.8,
            "release_at": NOW.isoformat(),
            "phase": "acute",
            "regime": "policy_dominant",
        },
        "open_block": {"mode": mode, "reason": "trade_policy_escalation"},
    }


# ================================================================
# A. build_sub_sector_impacts（A 类宏观事件）
# ================================================================


def test_macro_impacts_hit_ai_chain_not_banks():
    a = _adapter()
    rows = a.build_sub_sector_impacts(_macro_payload(), None, None, NOW)
    by_id = {r["sub_sector_id"]: r for r in rows}
    assert by_id["us_ai_compute"]["value"] == -2
    assert by_id["us_ai_compute"]["block_side"] == "long"
    assert by_id["us_ai_compute"]["blockable"] is True
    assert by_id["us_financials"]["value"] == 0
    assert by_id["us_financials"]["block_side"] == "none"


def test_macro_impacts_cover_all_subsectors():
    a = _adapter()
    rows = a.build_sub_sector_impacts(_macro_payload(), None, None, NOW)
    assert len(rows) == 26
    for row in rows:
        for key in (
            "sub_sector_id",
            "name",
            "parent_bucket",
            "direction",
            "value",
            "sensitivity",
            "block_side",
            "blockable",
            "inherit",
            "tradable",
            "members",
            "reason_code",
        ):
            assert key in row, (row["sub_sector_id"], key)


def test_macro_impacts_empty_without_event_type():
    a = _adapter()
    assert a.build_sub_sector_impacts({"component": {}, "open_block": {}}, None, None, NOW) == []


def test_macro_impacts_reason_carries_event_identity():
    a = _adapter()
    rows = a.build_sub_sector_impacts(_macro_payload(), None, None, NOW)
    ai = next(r for r in rows if r["sub_sector_id"] == "us_ai_compute")
    assert "trade_policy.escalation" in ai["reason"]


# ================================================================
# B. check_sub_sector_veto（门禁消费）
# ================================================================


def _view(*, enforce: bool = True, sub_enforce: bool = True, targets=None) -> dict:
    return {
        "enforce": enforce,
        "sub_sector_enforce": sub_enforce,
        "sub_sector_targets": (
            targets
            if targets is not None
            else [
                {
                    "sub_sector_id": "us_ai_compute",
                    "parent_bucket": "us_stock",
                    "direction": "short",
                    "strength": 0.82,
                    "inherit": False,
                    "symbols": ["NVDA", "AMD"],
                }
            ]
        ),
        "threshold_on": 0.75,
        "audit_id": "EG-TEST",
        "state": "active",
        "degraded": False,
        "age_s": 1.0,
    }


def test_veto_hits_ai_symbol_long():
    r = _reader()
    hit = r.check_sub_sector_veto(_view(), "NVDA", "long")
    assert hit is not None
    assert hit["layer"] == "sub_sector"
    assert hit["reason_code"] == "EVENT_SUB_SECTOR_VETO_29"
    assert hit["sub_sector_id"] == "us_ai_compute"


def test_veto_lets_bank_through():
    r = _reader()
    assert r.check_sub_sector_veto(_view(), "JPM", "long") is None


def test_veto_allows_same_direction():
    r = _reader()
    assert r.check_sub_sector_veto(_view(), "NVDA", "short") is None


def test_veto_respects_sub_sector_enforce_flag():
    r = _reader()
    assert r.check_sub_sector_veto(_view(sub_enforce=False), "NVDA", "long") is None


def test_veto_respects_global_enforce():
    r = _reader()
    assert r.check_sub_sector_veto(_view(enforce=False), "NVDA", "long") is None


def test_veto_respects_strength_threshold():
    r = _reader()
    weak = _view(
        targets=[
            {
                "sub_sector_id": "us_ai_compute",
                "parent_bucket": "us_stock",
                "direction": "short",
                "strength": 0.5,
                "symbols": ["NVDA"],
            }
        ]
    )
    assert r.check_sub_sector_veto(weak, "NVDA", "long") is None


def test_veto_strips_symbol_suffix():
    r = _reader()
    assert r.check_sub_sector_veto(_view(), "NVDA-USDT-SWAP", "long") is not None


# ================================================================
# C. VetoState schema 与 view 读取
# ================================================================


def test_runner_schema_version_is_1_5():
    import event_driven.event_gate_runner as g

    assert g.SCHEMA_VERSION == "1.5"


def test_view_reads_sub_sector_targets(tmp_path):
    r = _reader()
    state = {
        "schema_version": "1.5",
        "updated_at": NOW.isoformat(),
        "mode": "shadow",
        "state": "active",
        "sub_sector_targets": [
            {
                "sub_sector_id": "us_ai_compute",
                "parent_bucket": "us_stock",
                "direction": "short",
                "strength": 0.82,
                "symbols": ["NVDA"],
                "expires_at": "2026-12-23T06:00:00+00:00",
            }
        ],
        "components": {"sub_sector": {"mode": "shadow"}},
    }
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    view = r.load_veto_state(path=path, now=NOW)
    assert len(view["sub_sector_targets"]) == 1
    assert view["sub_sector_enforce"] is False  # shadow 不消费


def test_view_sub_sector_live_enforces(tmp_path):
    r = _reader()
    state = {
        "schema_version": "1.5",
        "updated_at": NOW.isoformat(),
        "mode": "live",
        "state": "active",
        "sub_sector_targets": [
            {
                "sub_sector_id": "us_ai_compute",
                "parent_bucket": "us_stock",
                "direction": "short",
                "strength": 0.82,
                "symbols": ["NVDA"],
            }
        ],
        "components": {"sub_sector": {"mode": "live"}},
    }
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    view = r.load_veto_state(path=path, now=NOW)
    assert view["sub_sector_enforce"] is True
    assert r.check_sub_sector_veto(view, "NVDA", "long") is not None


# ================================================================
# D. 开关：off 不产出
# ================================================================


def test_mode_off_yields_no_impacts(monkeypatch):
    monkeypatch.setenv("EVENT_SUB_SECTOR_MODE", "off")
    import event_driven.sub_sector_wiring as w

    assert w.sub_sector_mode() == "off"
    assert w.sub_sector_impacts_if_enabled(_macro_payload(), None, None, NOW) == []


def test_attach_sub_sector_off_writes_no_keys(monkeypatch):
    """off 模式 component 必须逐字节不变（不新增任何 sub_sector 键）。"""
    monkeypatch.setenv("EVENT_SUB_SECTOR_MODE", "off")
    import event_driven.event_gate_runner as g

    runner = object.__new__(g.EventGateRunner)
    component: dict = {"asset_impacts": [{"bucket": "us_stock"}]}
    runner._attach_sub_sector(component, _macro_payload(), None, {}, NOW)
    assert component == {"asset_impacts": [{"bucket": "us_stock"}]}


def test_attach_sub_sector_shadow_writes_targets(monkeypatch):
    monkeypatch.setenv("EVENT_SUB_SECTOR_MODE", "shadow")
    import event_driven.event_gate_runner as g

    runner = object.__new__(g.EventGateRunner)
    component: dict = {}
    runner._attach_sub_sector(component, _macro_payload(), None, {}, NOW)
    assert component["sub_sector"]["mode"] == "shadow"
    assert component["sub_sector_targets"]
    ids = {t["sub_sector_id"] for t in component["sub_sector_targets"]}
    assert "us_ai_compute" in ids
    assert "us_financials" not in ids


def test_kill_switch_forces_off(monkeypatch):
    monkeypatch.setenv("EVENT_SUB_SECTOR_MODE", "live")
    monkeypatch.setenv("EVENT_SUB_SECTOR_KILL", "1")
    import event_driven.sub_sector_wiring as w

    assert w.sub_sector_mode() == "off"


# ================================================================
# E. 端到端：evaluate_symbol_veto 走子板块层（22 唯一入口）
# ================================================================


def _write_state(tmp_path, *, sub_mode: str, global_mode: str = "live"):
    state = {
        "schema_version": "1.5",
        "updated_at": NOW.isoformat(),
        "mode": global_mode,
        "state": "active",
        "components": {"sub_sector": {"mode": sub_mode}},
        "sub_sector_targets": [
            {
                "sub_sector_id": "us_ai_compute",
                "parent_bucket": "us_stock",
                "direction": "short",
                "strength": 0.82,
                "symbols": ["NVDA", "AMD"],
            }
        ],
    }
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


def test_evaluate_symbol_veto_blocks_ai_long_in_live(tmp_path):
    r = _reader()
    path = _write_state(tmp_path, sub_mode="live")
    out = r.evaluate_symbol_veto("NVDA-USDT-SWAP", "long", path=path, now=NOW)
    assert out["vetoed"] is True
    assert out["match"]["layer"] == "sub_sector"
    assert out["match"]["reason_code"] == "EVENT_SUB_SECTOR_VETO_29"


def test_evaluate_symbol_veto_lets_bank_in_live(tmp_path):
    r = _reader()
    path = _write_state(tmp_path, sub_mode="live")
    out = r.evaluate_symbol_veto("JPM", "long", path=path, now=NOW)
    assert out["vetoed"] is False


def test_evaluate_symbol_veto_ignores_sub_sector_in_shadow(tmp_path):
    r = _reader()
    path = _write_state(tmp_path, sub_mode="shadow")
    out = r.evaluate_symbol_veto("NVDA", "long", path=path, now=NOW)
    assert out["vetoed"] is False
