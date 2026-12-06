# -*- coding: utf-8 -*-
"""22 risk_bridge 注入 40 direction_bias 约束（方案 A：单笔方向幅度 clamp）。

覆盖：
  1. ENFORCE=true：方向超偏 → notional 按 clipped/confidence 缩放，审计完整；
  2. ENFORCE=false（shadow）：不缩放，只记 would_be_after；
  3. 未传 asset_class / 未映射类 → noop，bias_source=None；
  4. asset_class 命名归一化（22 crypto → 40 crypto_usdt）。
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


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _write_40(
    path: Path,
    direction_bias_range: dict,
    *,
    per_symbol_pct: float = 0.10,
    leverage_cap: float = 2,
) -> Path:
    now = _now()
    data = {
        "schema": "macro_constraint.v1",
        "generated_at": _iso(now - timedelta(hours=1)),
        "expires_at": _iso(now + timedelta(hours=23)),
        "caps": {
            "per_symbol_pct": per_symbol_pct,
            "gross_exposure_pct": 0.50,
            "leverage_cap": leverage_cap,
            "concentration_cap": 0.40,
            "per_class_pct": {"crypto_usdt": 0.35},
        },
        "direction_bias_range": direction_bias_range,
        "stale": False,
        "degraded": [],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _setup(
    monkeypatch,
    tmp_path,
    direction_bias_range: dict,
    *,
    enforce: bool,
    per_symbol_pct: float = 0.10,
    leverage_cap: float = 2,
):
    macro = _write_40(
        tmp_path / "macro.json",
        direction_bias_range,
        per_symbol_pct=per_symbol_pct,
        leverage_cap=leverage_cap,
    )
    monkeypatch.setenv("MACRO_CONSTRAINT_ENABLED", "1")
    monkeypatch.setenv("MACRO_CONSTRAINT_PATH", str(macro))
    if enforce:
        monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", "1")
    else:
        monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)
    # 重置模块级 envelope reader 单例，强制按新 env 重建
    monkeypatch.setattr(risk_bridge, "_ENVELOPE_READER", None)


def test_direction_bias_scales_notional_when_enforced(monkeypatch, tmp_path):
    """long 0.9 超 hi=0.4 → 截到 0.4，notional 按 0.4/0.9 缩放。"""
    _setup(monkeypatch, tmp_path, {"crypto_usdt": [-0.2, 0.4]}, enforce=True)
    out = risk_bridge.precheck(
        {"symbol": "BTC-USDT-SWAP", "direction": "long", "confidence": 0.9},
        equity_override=10000.0,
        asset_class="crypto",
    )
    bias = out["macro_constraint"]["direction_bias"]
    assert bias["bias_source"] == "40-macro-constraint"
    assert bias["bias_before"] == 0.9
    assert abs(bias["bias_after"] - 0.4) < 1e-9
    assert bias["enforced"] is True
    assert bias["asset_class"] == "crypto_usdt"  # 归一化后
    # notional 被 factor 缩放
    assert "notional_before" in bias and "notional_after" in bias
    expected = bias["notional_before"] * 0.4 / 0.9
    assert abs(bias["notional_after"] - expected) < 1e-6


def test_direction_bias_shadow_does_not_scale(monkeypatch, tmp_path):
    """ENFORCE=false：不缩放 notional，只记 would_be_after。"""
    _setup(monkeypatch, tmp_path, {"crypto_usdt": [-0.2, 0.4]}, enforce=False)
    out = risk_bridge.precheck(
        {"symbol": "BTC-USDT-SWAP", "direction": "long", "confidence": 0.9},
        equity_override=10000.0,
        asset_class="crypto",
    )
    bias = out["macro_constraint"]["direction_bias"]
    assert bias["enforced"] is False
    assert bias.get("would_be_after") == 0.4
    assert "notional_after" not in bias  # 未触发缩放


def test_direction_bias_missing_asset_class_is_noop(monkeypatch, tmp_path):
    """未传 asset_class → 不约束，bias_source=None（FAIL-OPEN）。"""
    _setup(monkeypatch, tmp_path, {"crypto_usdt": [-0.2, 0.4]}, enforce=True)
    out = risk_bridge.precheck(
        {"symbol": "BTC-USDT-SWAP", "direction": "long", "confidence": 0.9},
        equity_override=10000.0,
    )
    bias = out["macro_constraint"].get("direction_bias", {})
    assert bias.get("bias_source") is None


def test_direction_bias_unmapped_class_passes_through(monkeypatch, tmp_path):
    """22 us_stock 与 40 同名 → 直接透传；该类 40 未配 range → noop。"""
    _setup(monkeypatch, tmp_path, {"crypto_usdt": [-0.2, 0.4]}, enforce=True)
    out = risk_bridge.precheck(
        {"symbol": "AAPL-USDT-SWAP", "direction": "long", "confidence": 0.9},
        equity_override=10000.0,
        asset_class="us_stock",
    )
    bias = out["macro_constraint"]["direction_bias"]
    assert bias["bias_source"] is None  # 40 未配 us_stock range


# ── 40 仓位钳位（apply_position_cap）同步作用到 notional ──


def test_macro_position_cap_uses_per_symbol_when_enforced(monkeypatch, tmp_path):
    """ENFORCE=true：22 自行按 40 leverage_cap 设实际杠杆，仓位只受 per_symbol 0.06
    约束，pct 0.1 → 0.06、notional 1000 → 600（不再叠加 lev/5 折算）。"""
    _setup(
        monkeypatch,
        tmp_path,
        {},
        enforce=True,
        per_symbol_pct=0.06,
        leverage_cap=2,
    )
    out = risk_bridge.precheck(
        {"symbol": "BTC-USDT-SWAP", "direction": "long", "confidence": 0.90},
        equity_override=10000.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
    )
    assert abs(out["position_pct"] - 0.06) < 1e-9
    assert abs(out["notional_usdt"] - 600.0) < 0.5  # 1000 * 0.6
    assert out["leverage"] == 2
    cap = out["macro_constraint"]
    assert cap["cap_source"] == "40-macro-constraint"
    assert abs(cap["notional_before"] - 1000.0) < 0.5
    assert abs(cap["notional_after"] - 600.0) < 0.5


def test_macro_position_cap_shadow_does_not_scale_notional(monkeypatch, tmp_path):
    """ENFORCE=false（shadow）：pct/notional 均不收紧。"""
    _setup(
        monkeypatch,
        tmp_path,
        {},
        enforce=False,
        per_symbol_pct=0.06,
        leverage_cap=2,
    )
    out = risk_bridge.precheck(
        {"symbol": "BTC-USDT-SWAP", "direction": "long", "confidence": 0.90},
        equity_override=10000.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
    )
    assert abs(out["position_pct"] - 0.10) < 1e-9
    assert abs(out["notional_usdt"] - 1000.0) < 0.5


def test_position_cap_and_direction_bias_compound(monkeypatch, tmp_path):
    """两重约束串联：pct 0.1→0.06（per_symbol）→×0.2222（bias）→notional 1000→133.33，
    仍高于类别下限 100 → 按 allocator 口径放行。"""
    _setup(
        monkeypatch,
        tmp_path,
        {"crypto_usdt": [-0.3, 0.2]},
        enforce=True,
        per_symbol_pct=0.06,
        leverage_cap=2,
    )
    out = risk_bridge.precheck(
        {"symbol": "BTC-USDT-SWAP", "direction": "long", "confidence": 0.90},
        equity_override=10000.0,
        notional_cap=5000.0,
        notional_floor=100.0,
        asset_class="crypto",
    )
    # 1000 * 0.6 = 600（per_symbol）；600 * (0.2/0.9) = 133.33（bias）
    assert out["passed"] is True
    assert out["notional_policy"] == "allocator"
    assert abs(out["notional_usdt"] - 133.333333) < 0.01
    # cap 段 1000→600；bias 段 600→133.33
    assert abs(out["macro_constraint"]["notional_after"] - 600.0) < 0.5
    assert abs(out["macro_constraint"]["direction_bias"]["notional_after"] - 133.333333) < 0.01
