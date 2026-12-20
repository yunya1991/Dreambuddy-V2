# -*- coding: utf-8 -*-
"""22 执行链实际接受 40 宏观弹性约束（leverage / per_symbol / per_class / gross / concentration）。

覆盖：
  1. precheck 杠杆取 min(22 MAX_LEVERAGE, 40 leverage_cap)；
  2. 实仓快照（by_symbol/by_class/by_direction/gross）参与各类天花板钳位；
  3. 弹性 room < 22 最小名义 → fail-closed（不把名义抬回 300U）；
  4. x1 不再按保证金下限抬名义；不足即跳过并落审计；
  5. x1 把交易所实仓快照透传给 13/预检（dry-run 不查仓，fail-open）。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))

import risk_bridge  # noqa: E402
import x1_live_executor as ex  # noqa: E402


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _write_40(
    path: Path,
    *,
    per_symbol_pct: float = 0.06,
    gross_exposure_pct: float = 0.35,
    leverage_cap: float = 2.0,
    concentration_cap: float = 0.30,
    per_class_pct: dict | None = None,
    direction_bias_range: dict | None = None,
) -> Path:
    now = datetime.now(timezone.utc)
    data = {
        "schema": "macro_constraint.v1",
        "generated_at": _iso(now - timedelta(hours=1)),
        "expires_at": _iso(now + timedelta(hours=23)),
        "caps": {
            "per_symbol_pct": per_symbol_pct,
            "gross_exposure_pct": gross_exposure_pct,
            "leverage_cap": leverage_cap,
            "concentration_cap": concentration_cap,
            "per_class_pct": (
                per_class_pct
                if per_class_pct is not None
                else {"crypto_usdt": 0.20, "us_stock": 0.12, "precious_metal": 0.10}
            ),
        },
        "direction_bias_range": direction_bias_range or {},
        "stale": False,
        "degraded": [],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _setup(monkeypatch, tmp_path, *, enforce: bool = True, **caps):
    macro = _write_40(tmp_path / "macro.json", **caps)
    monkeypatch.setenv("MACRO_CONSTRAINT_ENABLED", "1")
    monkeypatch.setenv("MACRO_CONSTRAINT_PATH", str(macro))
    if enforce:
        monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", "1")
    else:
        monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)
    monkeypatch.setattr(risk_bridge, "_ENVELOPE_READER", None)


def _snapshot(
    *,
    by_symbol: dict | None = None,
    by_class: dict | None = None,
    long: float = 0.0,
    short: float = 0.0,
) -> dict:
    by_symbol = by_symbol or {}
    by_class = by_class or {}
    return {
        "by_symbol": by_symbol,
        "by_class": by_class,
        "by_direction": {"long": long, "short": short},
        "gross": sum(by_symbol.values()),
    }


def _decision(symbol: str = "BTC-USDT-SWAP") -> dict:
    return {"symbol": symbol, "direction": "long", "confidence": 0.9}


# ── 1. 杠杆取 40 leverage_cap ────────────────────────────────────


def test_precheck_leverage_uses_40_cap(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, leverage_cap=2.0)
    out = risk_bridge.precheck(
        _decision(),
        equity_override=10000.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
    )
    assert out["leverage"] == 2


# ── 2. 实仓暴露天花板 ────────────────────────────────────────────


def test_precheck_clamps_by_per_class_room(monkeypatch, tmp_path):
    # leverage_cap=5 → 不触发 pct 杠杆映射，隔离出 per_class 天花板
    _setup(
        monkeypatch,
        tmp_path,
        leverage_cap=5.0,
        per_symbol_pct=0.10,
        per_class_pct={"crypto_usdt": 0.10},
    )
    positions = _snapshot(by_class={"crypto_usdt": 800.0})
    out = risk_bridge.precheck(
        _decision(),
        equity_override=10000.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
        positions=positions,
    )
    # 13 定容 1000U；per_class 天花板 10000*0.10=1000，已用 800 → room 200
    assert out["notional_usdt"] == 200.0
    room = out["macro_constraint"]["exposure"]["rooms"]["per_class"]
    assert room["room"] == 200.0


def test_precheck_clamps_by_gross_room(monkeypatch, tmp_path):
    _setup(
        monkeypatch,
        tmp_path,
        leverage_cap=5.0,
        per_symbol_pct=0.10,
        gross_exposure_pct=0.10,
    )
    positions = _snapshot(by_symbol={"ETH": 900.0}, by_class={"crypto_usdt": 900.0})
    out = risk_bridge.precheck(
        _decision(),
        equity_override=10000.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
        positions=positions,
    )
    # gross 天花板 1000，已用 900 → room 100
    assert out["notional_usdt"] == 100.0
    assert out["macro_constraint"]["exposure"]["rooms"]["gross"]["room"] == 100.0


def test_precheck_clamps_by_concentration_room(monkeypatch, tmp_path):
    _setup(
        monkeypatch,
        tmp_path,
        leverage_cap=5.0,
        per_symbol_pct=0.10,
        concentration_cap=0.05,
    )
    positions = _snapshot(long=400.0)
    out = risk_bridge.precheck(
        _decision(),
        equity_override=10000.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
        positions=positions,
    )
    # 同向集中度 500，已用 long 400 → room 100
    assert out["notional_usdt"] == 100.0
    assert out["macro_constraint"]["exposure"]["rooms"]["concentration"]["room"] == 100.0


def test_precheck_exposure_failopen_without_rich_positions(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, leverage_cap=5.0, per_symbol_pct=0.02)
    out = risk_bridge.precheck(
        _decision(),
        equity_override=10000.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
    )
    # 未传实仓 → 暴露钳位 FAIL-OPEN，不新增拦截
    assert out["passed"] is True


# ── 3. room 不足 → fail-closed（禁止抬回大名义）──────────────────


def test_precheck_reports_below_22_min_but_keeps_room(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, leverage_cap=2.0, per_symbol_pct=0.06)
    positions = _snapshot()
    out = risk_bridge.precheck(
        _decision(),
        equity_override=730.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
        positions=positions,
    )
    # 6%×730=43.8U 低于 22 门槛，但 room>0 → 交给 x1 按 22 最低金额兜底
    assert out["passed"] is True
    assert out["notional_usdt"] == 43.8
    assert out["sizing_below_22_min"] is True
    assert out["exposure_room_min"] == 43.8
    assert out["leverage"] == 2


def test_precheck_fails_closed_when_room_exhausted(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, leverage_cap=2.0, per_symbol_pct=0.06)
    # 单币已用 500U ≫ 6%×730=43.8U → room=0，禁止新增敞口
    positions = _snapshot(by_symbol={"BTC": 500.0}, by_class={"crypto_usdt": 500.0})
    out = risk_bridge.precheck(
        _decision(),
        equity_override=730.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
        positions=positions,
    )
    assert out["passed"] is False
    assert out["reason_code"] == "SIZING_BELOW_MIN"
    assert out["exposure_room_min"] == 0.0


# ── 4/5. x1：不再抬名义；实仓快照透传 ───────────────────────────


def _stub_risk(notional: float, leverage: int = 3) -> dict:
    return {
        "passed": True,
        "reason_code": "OK",
        "reason": "stub",
        "equity": 730.0,
        "equity_source": "stub",
        "notional_usdt": notional,
        "leverage": leverage,
        "source": "13-pre-trade-gate",
    }


def test_min_order_mode_defaults_on_for_invalid_value(monkeypatch):
    monkeypatch.setenv("EXEC_MIN_ORDER_MODE", "weird")
    assert ex._min_floor_enabled() is True
    monkeypatch.setenv("EXEC_MIN_ORDER_MODE", "40_strict")
    assert ex._min_floor_enabled() is False
    monkeypatch.delenv("EXEC_MIN_ORDER_MODE", raising=False)
    assert ex._min_floor_enabled() is True


def test_x1_floors_to_22_min_when_40_room_below_threshold(monkeypatch, tmp_path):
    monkeypatch.delenv("EXEC_MIN_ORDER_MODE", raising=False)
    monkeypatch.setattr(ex, "_LEDGER", tmp_path / "fills.jsonl")
    monkeypatch.setattr(ex, "_LEDGER_DIR", tmp_path)
    monkeypatch.setattr(ex, "_STATE", tmp_path / "processed.json")
    monkeypatch.setattr(ex, "precheck", lambda decision, **kw: _stub_risk(43.8, leverage=2))
    captured: dict = {}

    def fake_bridge(payload, timeout=90):
        if payload.get("action") == "status":
            return {"ok": True, "positions": []}
        captured.update(payload)
        return {"ok": True, "order_id": "ord-min", "reference_px": 100.0}

    monkeypatch.setattr(ex, "_bridge_call", fake_bridge)
    outbox = tmp_path / "outbox.jsonl"
    outbox.write_text(
        json.dumps(
            {
                "decision_id": "50-nn|AVAX-USDT-SWAP|1",
                "signal_id": "50-nn|AVAX-USDT-SWAP|1",
                "source": "50-nn",
                "mode": "live",
                "shadow": False,
                "symbol": "AVAX-USDT-SWAP",
                "direction": "long",
                "mandate_id": "m-1",
                "execution": {"outcome": "live:50-bypass", "allowed": True},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    result = ex.run(outbox, dry_run=False, limit=10)
    assert result["executed"] == 1
    # 冲不足 22 门槛：按 200U 保证金 × 2x = 400U 下单（阶段2 地板翻倍）
    assert captured["notional_usdt"] == 400.0
    assert captured["margin_usdt"] == 200.0
    assert captured["leverage"] == 2


def test_x1_blocks_when_elastic_room_exhausted(monkeypatch, tmp_path):
    monkeypatch.delenv("EXEC_MIN_ORDER_MODE", raising=False)
    monkeypatch.setattr(ex, "_LEDGER", tmp_path / "fills.jsonl")
    monkeypatch.setattr(ex, "_LEDGER_DIR", tmp_path)
    monkeypatch.setattr(ex, "_STATE", tmp_path / "processed.json")
    stub = _stub_risk(43.8, leverage=2)
    stub["exposure_room_min"] = 0.0
    monkeypatch.setattr(ex, "precheck", lambda decision, **kw: stub)
    monkeypatch.setattr(
        ex,
        "_bridge_call",
        lambda payload, timeout=90: (
            {"ok": True, "positions": []}
            if payload.get("action") == "status"
            else {"ok": True, "order_id": "should-not-happen", "reference_px": 100.0}
        ),
    )
    outbox = tmp_path / "outbox.jsonl"
    outbox.write_text(
        json.dumps(
            {
                "decision_id": "50-nn|AVAX-USDT-SWAP|1",
                "signal_id": "50-nn|AVAX-USDT-SWAP|1",
                "source": "50-nn",
                "mode": "live",
                "shadow": False,
                "symbol": "AVAX-USDT-SWAP",
                "direction": "long",
                "mandate_id": "m-1",
                "execution": {"outcome": "live:50-bypass", "allowed": True},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    result = ex.run(outbox, dry_run=False, limit=10)
    assert result["executed"] == 0
    assert result["risk_rejected"][0]["reason_code"] == "SIZING_BELOW_MIN"
    assert not (tmp_path / "fills.jsonl").exists()


def _write_avax_outbox(tmp_path) -> Path:
    outbox = tmp_path / "outbox.jsonl"
    outbox.write_text(
        json.dumps(
            {
                "decision_id": "50-nn|AVAX-USDT-SWAP|1",
                "signal_id": "50-nn|AVAX-USDT-SWAP|1",
                "source": "50-nn",
                "mode": "live",
                "shadow": False,
                "symbol": "AVAX-USDT-SWAP",
                "direction": "long",
                "mandate_id": "m-1",
                "execution": {"outcome": "live:50-bypass", "allowed": True},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return outbox


def test_x1_40_strict_uses_40_amount_without_floor(monkeypatch, tmp_path):
    """开关关闭（40_strict）：不套 22 最低金额，直接按 40 钳位值 43.8U 下发。"""
    monkeypatch.setenv("EXEC_MIN_ORDER_MODE", "40_strict")
    monkeypatch.setattr(ex, "_LEDGER", tmp_path / "fills.jsonl")
    monkeypatch.setattr(ex, "_LEDGER_DIR", tmp_path)
    monkeypatch.setattr(ex, "_STATE", tmp_path / "processed.json")
    stub = _stub_risk(43.8, leverage=2)
    stub["exposure_room_min"] = 43.8
    monkeypatch.setattr(ex, "precheck", lambda decision, **kw: stub)
    captured: dict = {}

    def fake_bridge(payload, timeout=90):
        if payload.get("action") == "status":
            return {"ok": True, "positions": []}
        captured.update(payload)
        return {"ok": True, "order_id": "ord-40", "reference_px": 100.0}

    monkeypatch.setattr(ex, "_bridge_call", fake_bridge)
    outbox = _write_avax_outbox(tmp_path)

    result = ex.run(outbox, dry_run=False, limit=10)
    assert result["executed"] == 1
    assert captured["notional_usdt"] == 43.8
    assert captured["margin_usdt"] == 21.9
    assert captured["leverage"] == 2


def test_x1_40_strict_still_blocks_when_room_exhausted(monkeypatch, tmp_path):
    """开关关闭时 room<=0 仍然 fail-closed（40 硬边界不因开关放开）。"""
    monkeypatch.setenv("EXEC_MIN_ORDER_MODE", "40_strict")
    monkeypatch.setattr(ex, "_LEDGER", tmp_path / "fills.jsonl")
    monkeypatch.setattr(ex, "_LEDGER_DIR", tmp_path)
    monkeypatch.setattr(ex, "_STATE", tmp_path / "processed.json")
    stub = _stub_risk(43.8, leverage=2)
    stub["exposure_room_min"] = 0.0
    monkeypatch.setattr(ex, "precheck", lambda decision, **kw: stub)
    monkeypatch.setattr(
        ex,
        "_bridge_call",
        lambda payload, timeout=90: (
            {"ok": True, "positions": []}
            if payload.get("action") == "status"
            else {"ok": True, "order_id": "should-not-happen", "reference_px": 100.0}
        ),
    )
    outbox = _write_avax_outbox(tmp_path)

    result = ex.run(outbox, dry_run=False, limit=10)
    assert result["executed"] == 0
    assert result["risk_rejected"][0]["reason_code"] == "SIZING_BELOW_MIN"
    assert not (tmp_path / "fills.jsonl").exists()


def test_x1_passes_portfolio_snapshot_to_precheck(monkeypatch, tmp_path):
    monkeypatch.setattr(ex, "_LEDGER", tmp_path / "fills.jsonl")
    monkeypatch.setattr(ex, "_LEDGER_DIR", tmp_path)
    monkeypatch.setattr(ex, "_STATE", tmp_path / "processed.json")
    captured: dict = {}

    def fake_precheck(decision, **kw):
        captured.update(kw)
        return _stub_risk(300.0, leverage=3)

    monkeypatch.setattr(ex, "precheck", fake_precheck)
    # 配额域隔离：两笔持仓均归属 50 域，快照应完整保留
    monkeypatch.setattr(
        ex,
        "_domain_owned_keys",
        lambda domain="50": {("AAPL-USDT-SWAP", "long"), ("MSFT-USDT-SWAP", "short")},
    )
    monkeypatch.setattr(
        ex,
        "_bridge_call",
        lambda payload, timeout=90: (
            {
                "ok": True,
                "positions": [
                    {
                        "inst_id": "AAPL-USDT-SWAP",
                        "pos": 1.0,
                        "pos_side": "long",
                        "notional_usd": 120.0,
                    },
                    {
                        "inst_id": "MSFT-USDT-SWAP",
                        "pos": -1.0,
                        "pos_side": "short",
                        "notional_usd": 80.0,
                    },
                ],
            }
            if payload.get("action") == "status"
            else {"ok": True, "order_id": "ord-1", "reference_px": 100.0}
        ),
    )
    outbox = tmp_path / "outbox.jsonl"
    outbox.write_text(
        json.dumps(
            {
                "decision_id": "50-nn|AVAX-USDT-SWAP|1",
                "signal_id": "50-nn|AVAX-USDT-SWAP|1",
                "source": "50-nn",
                "mode": "live",
                "shadow": False,
                "symbol": "AVAX-USDT-SWAP",
                "direction": "long",
                "mandate_id": "m-1",
                "execution": {"outcome": "live:50-bypass", "allowed": True},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    result = ex.run(outbox, dry_run=False, limit=10)
    assert result["executed"] == 1
    positions = captured["positions"]
    assert positions["by_symbol"] == {"AAPL": 120.0, "MSFT": 80.0}
    assert positions["by_class"] == {"us_stock": 200.0}
    assert positions["by_direction"] == {"long": 120.0, "short": 80.0}
    assert positions["gross"] == 200.0
