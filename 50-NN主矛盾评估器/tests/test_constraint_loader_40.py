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


def test_strategic_shadow_ignored_falls_back_to_40(tmp_path):
    """方案 A：43 shadow 时其 position_band/caps 不生效，权威回落 40。"""
    sig = tmp_path / "strategic_extension_signal.json"
    sig.write_text(
        json.dumps(
            {
                "shadow": True,
                "payload": {
                    "per_asset_class": {
                        "crypto_usdt": {"position_band": [0, 0], "short_count_cap": 0}
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    macro = _macro(
        tmp_path,
        {"gross_exposure_pct": 0.65, "per_class_pct": {"crypto_usdt": 0.55}},
    )
    c = load_constraints(
        strategy_mapping_path=_strategy(tmp_path, band=(10, 80)),
        strategic_extension_path=str(sig),
        macro_constraint_path=macro,
    )
    assert c["position_band"] == [10, 80]
    assert c["per_asset_class"] == {}
    assert "strategic_shadow_ignored" in c["degraded"]
    assert round(clamp_position(c, 70, "crypto_usdt"), 6) == 55.0
