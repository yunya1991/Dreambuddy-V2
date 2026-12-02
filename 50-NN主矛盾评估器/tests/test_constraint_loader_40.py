"""P2-4：40 macro_constraint.json 只收紧钳位；默认 shadow 不落实盘。

口径与 13/23 一致：MACRO_CONSTRAINT_ENFORCE 是唯一 live/shadow 总开关，
默认 false（未设置）= shadow，40 caps 只记录 would_be、不压缩实盘 position_pct。
"""

from __future__ import annotations

import json

from adapters.constraint_loader import clamp_position, load_constraints


def _strategy(tmp_path, band=(0, 100)):
    p = tmp_path / "strategy_mapping.json"
    p.write_text(
        json.dumps({"strategy_suggestion": {"position_band_pct": list(band)}}),
        encoding="utf-8",
    )
    return str(p)


def _macro(tmp_path, caps):
    p = tmp_path / "macro_constraint.json"
    p.write_text(
        json.dumps({"generated_at": "2026-12-02T00:00:00Z", "state": "neutral", "caps": caps}),
        encoding="utf-8",
    )
    return str(p)


def _load(tmp_path, monkeypatch, caps, enforce=None):
    if enforce is None:
        monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)
    else:
        monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", enforce)
    return load_constraints(
        strategy_mapping_path=_strategy(tmp_path),
        strategic_extension_path=str(tmp_path / "missing.json"),
        macro_constraint_path=_macro(tmp_path, caps),
    )


_CAPS = {
    "gross_exposure_pct": 0.65,
    "per_class_pct": {"crypto_usdt": 0.35},
    "per_symbol_pct": 0.10,
}


def test_macro_cap_shadow_by_default_does_not_tighten(tmp_path, monkeypatch):
    """默认无 ENFORCE → shadow：40 caps 不钳位实盘，只记录 would_be。"""
    c = _load(tmp_path, monkeypatch, _CAPS)
    assert c["macro_constraint"]["enforced"] is False
    # band [0,100]，shadow 不应用 40 caps → 80 不变
    assert clamp_position(c, 80, "crypto_usdt") == 80.0
    # 反事实审计：若生效会收紧到 35
    audit = c["macro_constraint"]["clamp_audit"]["crypto_usdt"]
    assert audit["enforced"] is False
    assert audit["cap_after_would_be"] == 35.0
    assert audit["cap_after"] == 80.0  # 实盘未压缩


def test_macro_cap_enforce_tightens(tmp_path, monkeypatch):
    """ENFORCE=1 → live：40 caps 只收紧。"""
    c = _load(tmp_path, monkeypatch, _CAPS, enforce="1")
    assert c["macro_constraint"]["enforced"] is True
    assert clamp_position(c, 80, "crypto_usdt") == 35.0
    assert clamp_position(c, 20, "crypto_usdt") == 20.0
    assert clamp_position(c, 50, "us_stock") == 50.0  # 无该类 cap 不收紧


def test_macro_cap_enforce_truthy_values(tmp_path, monkeypatch):
    """ENFORCE 接受 1/true/yes/on/live 真值集合（与 13/23 口径一致）。"""
    for truthy in ("1", "true", "yes", "on", "live"):
        c = _load(tmp_path, monkeypatch, _CAPS, enforce=truthy)
        assert c["macro_constraint"]["enforced"] is True
        assert clamp_position(c, 80, "crypto_usdt") == 35.0


def test_macro_cap_shadow_falsy_values(tmp_path, monkeypatch):
    """ENFORCE=0/false/off → shadow。"""
    for falsy in ("0", "false", "off", "no"):
        c = _load(tmp_path, monkeypatch, _CAPS, enforce=falsy)
        assert c["macro_constraint"]["enforced"] is False
        assert clamp_position(c, 80, "crypto_usdt") == 80.0


def test_missing_macro_constraint_fails_open(tmp_path, monkeypatch):
    monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)
    c = load_constraints(
        strategy_mapping_path=_strategy(tmp_path),
        strategic_extension_path=str(tmp_path / "missing.json"),
        macro_constraint_path=str(tmp_path / "absent.json"),
    )
    assert clamp_position(c, 80, "crypto_usdt") == 80.0
    assert "macro_constraint_missing" in c["degraded"]
