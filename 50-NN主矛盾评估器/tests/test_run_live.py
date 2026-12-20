"""50 run_live 调度入口测试（过滤过期证据 + live 决策落盘）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_50_ROOT = Path(__file__).resolve().parents[1]
for p in (str(_50_ROOT), str(_50_ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import run_live  # noqa: E402


@pytest.fixture(autouse=True)
def _no_network_atr(monkeypatch):
    """单测禁止真实访问 OKX：默认 ATR 取数返回 0（退回类别下限），个别用例自行覆盖。"""
    monkeypatch.setattr(run_live, "atr_pct_for", lambda *_a, **_k: 0.0)


@pytest.fixture(autouse=True)
def _no_veto_by_default(monkeypatch):
    """默认无 29 事件门禁（避免单测依赖真实 VetoState 文件）；门禁用例自行覆盖。"""
    monkeypatch.setattr(run_live, "match_veto", lambda *_a, **_k: None)


def _evidence(symbol: str, expires_at: datetime) -> dict:
    return {
        "signal_id": f"sig-{symbol}",
        "symbol": symbol,
        "expires_at": expires_at.isoformat(),
    }


def test_run_skips_when_all_evidences_expired(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live, "load_evidences", lambda _, **__: [_evidence("BTC", now - timedelta(hours=1))]
    )
    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")
    assert result["status"] == "skipped"
    assert result["fresh_evidence_count"] == 0
    assert not (tmp_path / "out" / "outbox.jsonl").exists()


def test_run_emits_live_decision_for_fresh_evidence(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live, "load_evidences", lambda _, **__: [_evidence("BTC", now + timedelta(hours=1))]
    )
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)

    def fake_decision(evidences, **kwargs):
        assert kwargs["mode"] == "live"
        assert kwargs["symbol"] == "BTC-USDT-SWAP"
        return {
            "signal_id": "50-nn|BTC-USDT-SWAP|1",
            "symbol": "BTC-USDT-SWAP",
            "direction": "long",
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        }

    monkeypatch.setattr(run_live, "make_decision", fake_decision)
    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")
    assert result["status"] == "ok"
    assert len(result["decisions"]) == 1
    rows = (tmp_path / "out" / "outbox.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(rows[0])["decision_id"].startswith("50-nn|")


def test_decision_id_stable_across_runs_for_same_evidence(monkeypatch, tmp_path):
    """同一批证据重复调度必须得到同一 decision_id（22 幂等依赖）。"""
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live, "load_evidences", lambda _, **__: [_evidence("BTC", now + timedelta(hours=1))]
    )
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)
    monkeypatch.setattr(
        run_live,
        "make_decision",
        lambda evidences, **kwargs: {
            "signal_id": "50-nn|ephemeral",
            "symbol": "BTC-USDT-SWAP",
            "direction": "long",
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        },
    )

    first = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")
    second = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")
    assert first["decisions"][0]["decision_id"] == second["decisions"][0]["decision_id"]


def test_decision_id_changes_when_evidence_changes(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc)
    evidences = [_evidence("BTC", now + timedelta(hours=1))]
    monkeypatch.setattr(run_live, "load_evidences", lambda _, **__: list(evidences))
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)
    monkeypatch.setattr(
        run_live,
        "make_decision",
        lambda evidences, **kwargs: {
            "signal_id": "50-nn|ephemeral",
            "symbol": "BTC-USDT-SWAP",
            "direction": "long",
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        },
    )

    first = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")
    evidences.append(
        {
            "signal_id": "sig-BTC-extra",
            "symbol": "BTC",
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        }
    )
    second = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")
    assert first["decisions"][0]["decision_id"] != second["decisions"][0]["decision_id"]


def test_dynamic_allowlist_uses_bus_confidence_and_registry():
    """置信度 ≥0.8 的 long/short 且注册表内可交易的标的才进 allowlist。"""
    now = datetime.now(timezone.utc)
    fresh = [
        {
            "symbol": "ARB",
            "direction": "long",
            "confidence": 0.9,
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        },
        {
            "symbol": "ETH",
            "direction": "long",
            "confidence": 0.7,
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        },
        {
            "symbol": "SNDK",
            "direction": "long",
            "confidence": 0.99,
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        },
        {
            "symbol": "MACRO",
            "direction": "short",
            "confidence": 0.8,
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        },
        {
            "symbol": "XAG",
            "direction": "short",
            "confidence": 0.85,
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        },
    ]
    assert run_live._dynamic_allowlist(fresh) == {"ARB-USDT-SWAP", "XAG-USDT-SWAP"}


def test_live_chain_shares_trace_across_m6_m11_m12(monkeypatch, tmp_path):
    """M6/M11/M12 必须共用同一 trace_id+decision_id，否则链路完整率恒为 0。"""
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live, "load_evidences", lambda _, **__: [_evidence("BTC", now + timedelta(hours=1))]
    )
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)
    monkeypatch.setattr(run_live, "propagate_resonance", lambda d, e, c: d)

    captured: list[tuple] = []
    monkeypatch.setattr(
        run_live,
        "emit_stage",
        lambda stage, node, symbol, status="pass", **kw: captured.append(
            (stage, status, symbol, kw)
        ),
    )
    seen: dict = {}

    def fake_decision(evidences, **kwargs):
        seen.update(kwargs)
        return {
            "signal_id": "50-nn|x",
            "symbol": kwargs["symbol"],
            "direction": "long",
            "confidence": 0.9,
            "payload": {},
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        }

    monkeypatch.setattr(run_live, "make_decision", fake_decision)
    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")

    did = result["decisions"][0]["decision_id"]
    by_stage = {
        stage: next(c for c in captured if c[0] == stage and c[3].get("decision_id") == did)
        for stage in ("M6", "M11", "M12")
    }
    trace = by_stage["M6"][3]["trace_id"]
    assert trace
    assert by_stage["M11"][3]["trace_id"] == trace
    assert by_stage["M12"][3]["trace_id"] == trace
    assert seen.get("trace_id") == trace
    assert result["decisions"][0]["payload"]["trace_id"] == trace


def test_run_uses_dynamic_allowlist_when_symbols_empty(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live,
        "load_evidences",
        lambda _, **__: [
            {
                "signal_id": "s1",
                "symbol": "ARB",
                "direction": "long",
                "confidence": 0.9,
                "expires_at": (now + timedelta(hours=1)).isoformat(),
            },
            {
                "signal_id": "s2",
                "symbol": "ETH",
                "direction": "long",
                "confidence": 0.6,
                "expires_at": (now + timedelta(hours=1)).isoformat(),
            },
        ],
    )
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)
    monkeypatch.setattr(run_live, "propagate_resonance", lambda d, e, c: d)
    seen = []

    def fake_decision(evidences, **kwargs):
        seen.append((kwargs["symbol"], kwargs["asset_class"]))
        return {
            "signal_id": "50-nn|x",
            "symbol": kwargs["symbol"],
            "direction": "long",
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        }

    monkeypatch.setattr(run_live, "make_decision", fake_decision)
    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", (), "m-1")
    assert result["allowlist"] == ["ARB-USDT-SWAP"]
    assert seen == [("ARB-USDT-SWAP", "crypto")]


def test_run_respects_kill_switch(monkeypatch, tmp_path):
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: True)
    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")
    assert result["status"] == "skipped"
    assert "kill" in result["reason"].lower()


def test_run_declares_small_notional_and_records_overlay_meta(monkeypatch, tmp_path):
    """M4-4：小额名义上限与灰度参数随决策落盘，供 22 执行与事后归因。"""
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live, "load_evidences", lambda _, **__: [_evidence("BTC", now + timedelta(hours=1))]
    )
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)
    monkeypatch.setattr(
        run_live,
        "make_decision",
        lambda evidences, **kwargs: {
            "signal_id": "50-nn|BTC-USDT-SWAP|1",
            "symbol": "BTC-USDT-SWAP",
            "direction": "long",
            "payload": {},
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        },
    )

    result = run_live.run(
        tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1", notional_usdt=20.0
    )
    assert result["notional_usdt"] == 20.0
    assert set(result["overlay"]) == {"enabled", "coef", "coef_source"}

    row = json.loads(
        (tmp_path / "out" / "outbox.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert row["notional_usdt"] == 20.0
    assert row["payload"]["notional_usdt"] == 20.0


def test_decision_declares_volatility_sltp(monkeypatch, tmp_path):
    """50 按自身波动率出 sl_pct/tp_pct（22 执行器最高优先级覆盖）。"""
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live, "load_evidences", lambda _, **__: [_evidence("ARB", now + timedelta(hours=1))]
    )
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)
    monkeypatch.setattr(run_live, "propagate_resonance", lambda d, e, c: d)
    monkeypatch.setattr(run_live, "atr_pct_for", lambda inst_id, **_k: 2.5)
    monkeypatch.setattr(
        run_live,
        "make_decision",
        lambda evidences, **kwargs: {
            "signal_id": "50-nn|ARB",
            "symbol": kwargs["symbol"],
            "direction": "long",
            "payload": {},
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        },
    )

    run_live.run(tmp_path / "bus.json", tmp_path / "out", ("ARB-USDT-SWAP",), "m-1")
    row = json.loads(
        (tmp_path / "out" / "outbox.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    # crypto：sl=max(3, 2×2.5)=5.0，tp=2×5=10.0
    assert row["sl_pct"] == 6.25
    assert row["tp_pct"] == 12.5
    assert row["payload"]["sl_tp"]["source"] == "atr"
    assert row["payload"]["sl_tp"]["atr_pct"] == 2.5


def test_decision_sltp_falls_back_to_class_floor(monkeypatch, tmp_path):
    """ATR 取数失败（0）时仍输出合法 SL/TP，不出现 0 值被 22 拒单。"""
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live, "load_evidences", lambda _, **__: [_evidence("ARB", now + timedelta(hours=1))]
    )
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)
    monkeypatch.setattr(run_live, "propagate_resonance", lambda d, e, c: d)
    monkeypatch.setattr(
        run_live,
        "make_decision",
        lambda evidences, **kwargs: {
            "signal_id": "50-nn|ARB",
            "symbol": kwargs["symbol"],
            "direction": "short",
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        },
    )

    run_live.run(tmp_path / "bus.json", tmp_path / "out", ("ARB-USDT-SWAP",), "m-1")
    row = json.loads(
        (tmp_path / "out" / "outbox.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert row["sl_pct"] == 3.0
    assert row["tp_pct"] == 6.0
    assert 0 < row["sl_pct"] < 10 and 0 < row["tp_pct"] < 20


def _stub_live_inputs(monkeypatch, tmp_path, direction="long"):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        run_live, "load_evidences", lambda _, **__: [_evidence("ARB", now + timedelta(hours=1))]
    )
    monkeypatch.setattr(run_live, "load_rights", lambda: {"symbols": {}})
    monkeypatch.setattr(run_live, "load_constraints", lambda: {})
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)
    monkeypatch.setattr(run_live, "propagate_resonance", lambda d, e, c: d)
    monkeypatch.setattr(
        run_live,
        "make_decision",
        lambda evidences, **kwargs: {
            "signal_id": "50-nn|ARB",
            "symbol": kwargs["symbol"],
            "direction": direction,
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        },
    )


def test_veto_suppresses_live_decision(monkeypatch, tmp_path):
    """29 反向 veto 生效时，50 不产 live 单（保留观察，不落 outbox）。"""
    _stub_live_inputs(monkeypatch, tmp_path, direction="long")
    monkeypatch.setattr(
        run_live,
        "match_veto",
        lambda symbol, direction: {
            "asset_class": "crypto_l3l4",
            "direction": "short",
            "strength": 0.83,
            "event_ids": ["EV-1"],
            "audit_id": "EG-1",
        },
    )

    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("ARB-USDT-SWAP",), "m-1")
    assert result["status"] == "skipped"
    assert result["decisions"] == []
    assert result["vetoed"][0]["veto_direction"] == "short"
    assert result["skipped"][0]["reason"] == "EVENT_VETO_29"
    assert not (tmp_path / "out" / "outbox.jsonl").exists()


def test_no_veto_still_emits_live_decision(monkeypatch, tmp_path):
    _stub_live_inputs(monkeypatch, tmp_path, direction="long")
    monkeypatch.setattr(run_live, "match_veto", lambda symbol, direction: None)

    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("ARB-USDT-SWAP",), "m-1")
    assert result["status"] == "ok"
    assert len(result["decisions"]) == 1
    assert result["vetoed"] == []


def test_direction_gate_blocks_over_cap_short(monkeypatch, tmp_path):
    """43 只允许 1 个空，已有 5 个空时再出空单必须被闸门拦下、不落 outbox。"""
    _stub_live_inputs(monkeypatch, tmp_path, direction="short")
    monkeypatch.setattr(run_live, "match_veto", lambda symbol, direction: None)
    monkeypatch.setattr(
        run_live,
        "load_open_positions",
        lambda *_a, **_k: [
            {"inst_id": f"{s}-USDT-SWAP", "pos_side": "short"}
            for s in ("BNB", "UNI", "COIN", "LINK", "HYPE")
        ],
    )
    monkeypatch.setattr(
        run_live,
        "load_envelope",
        lambda *_a, **_k: (
            {
                "direction": "long",
                "short_count_cap": 1,
                "long_count_cap": 2,
                "asset_count_cap": 3,
                "net_bias": -0.2,
                "tier": "light_defense",
            },
            "",
        ),
    )

    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("ARB-USDT-SWAP",), "m-1")
    assert result["status"] == "skipped"
    assert result["decisions"] == []
    assert any(s["reason"].startswith("direction_gate:") for s in result["skipped"])
    assert not (tmp_path / "out" / "outbox.jsonl").exists()


def test_direction_gate_allows_and_records_audit(monkeypatch, tmp_path):
    """未超限时放行，并把闸门审计写入 decision.payload。"""
    _stub_live_inputs(monkeypatch, tmp_path, direction="long")
    monkeypatch.setattr(
        run_live,
        "make_decision",
        lambda evidences, **kwargs: {
            "signal_id": "50-nn|ARB",
            "symbol": kwargs["symbol"],
            "direction": "long",
            "payload": {},
            "execution": {"outcome": "live:50-bypass", "allowed": True},
        },
    )
    monkeypatch.setattr(run_live, "match_veto", lambda symbol, direction: None)
    monkeypatch.setattr(run_live, "load_open_positions", lambda *_a, **_k: [])
    monkeypatch.setattr(
        run_live,
        "load_envelope",
        lambda *_a, **_k: (
            {
                "direction": "long",
                "short_count_cap": 1,
                "long_count_cap": 2,
                "asset_count_cap": 3,
                "net_bias": -0.2,
                "tier": "light_defense",
            },
            "",
        ),
    )

    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("ARB-USDT-SWAP",), "m-1")
    assert result["status"] == "ok"
    assert len(result["decisions"]) == 1
    gate = result["decisions"][0]["payload"]["direction_gate"]
    assert gate["allowed"] is True
    assert gate["reason"] == "within_limits"


def test_run_requests_live_evidence_filter(monkeypatch, tmp_path):
    captured = {}

    def fake_load(path, **kwargs):
        captured["path"] = path
        captured["live"] = kwargs.get("live")
        return []

    monkeypatch.setattr(run_live, "load_evidences", fake_load)
    monkeypatch.setattr(run_live, "is_kill_switch_on", lambda: False)

    result = run_live.run(tmp_path / "bus.json", tmp_path / "out", ("BTC-USDT-SWAP",), "m-1")

    assert captured["live"] is True
    assert result["status"] == "skipped"
    assert result["evidence_count"] == 0
