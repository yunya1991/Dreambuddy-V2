"""P2-4：40 macro_constraint.json 只收紧钳位。"""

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


def test_per_class_cap_only_tightens(tmp_path):
    macro = _macro(
        tmp_path,
        {
            "gross_exposure_pct": 0.65,
            "per_class_pct": {"crypto_usdt": 0.35},
            "per_symbol_pct": 0.10,
        },
    )
    c = load_constraints(
        strategy_mapping_path=_strategy(tmp_path),
        strategic_extension_path=str(tmp_path / "missing.json"),
        macro_constraint_path=macro,
    )
    assert clamp_position(c, 80, "crypto_usdt") == 35.0
    assert clamp_position(c, 20, "crypto_usdt") == 20.0
    assert clamp_position(c, 50, "us_stock") == 50.0  # 无该类 cap 不收紧


def test_missing_macro_constraint_fails_open(tmp_path):
    c = load_constraints(
        strategy_mapping_path=_strategy(tmp_path),
        strategic_extension_path=str(tmp_path / "missing.json"),
        macro_constraint_path=str(tmp_path / "absent.json"),
    )
    assert clamp_position(c, 80, "crypto_usdt") == 80.0
    assert "macro_constraint_missing" in c["degraded"]
