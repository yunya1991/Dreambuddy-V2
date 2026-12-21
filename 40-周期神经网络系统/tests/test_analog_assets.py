"""A3b/A3b2 产物字段：analog_assets[].analogs 与顶层 layer_effect（SPEC-64 §4.3/§5.1）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_MOD_PATH = Path(__file__).resolve().parents[1] / "scripts" / "cycle_predict.py"
_spec = importlib.util.spec_from_file_location("cycle_predict", _MOD_PATH)
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)


def _case(
    *,
    asset: str = "US_EQ",
    month: str = "2004-01",
    sim: float = 0.8,
    ret: float = 0.05,
    fund: float = 0.2,
    tech: float = 0.3,
    macro: float = 0.1,
) -> dict:
    return {
        "asset": asset,
        "month": month,
        "year": month[:4],
        "phase": "active_restock",
        "sim": sim,
        "sim_detail": {"dims": 0.8, "phase_ring": 0.4, "dir_strength": 0.9, "cycle_gap": 0.9},
        "dims": {"fund": fund, "tech": tech, "macro": macro, "senti": None},
        "return": ret,
        "sigma_h": 0.09,
        "fwd_h6": {"US_EQ": ret},
    }


def _strength_cases(values: list[float]) -> list[dict]:
    return [
        _case(month=f"20{10 + i:02d}-01", sim=0.8, ret=v / 10, fund=v, tech=v)
        for i, v in enumerate(values)
    ]


def test_analogs_top8_sorted_with_detail() -> None:
    cases = [_case(month=f"2004-{m:02d}", sim=0.9 - m / 100, ret=m / 100) for m in range(1, 11)]
    out = cp.build_analog_assets(cases, 0.5)
    analogs = out["US_EQ"]["analogs"]
    assert len(analogs) == cp.ANALOG_TOP_M == 8
    sims = [a["sim"] for a in analogs]
    assert sims == sorted(sims, reverse=True)
    first = analogs[0]
    assert first["t"] == "2004-01"
    assert first["phase"] == "active_restock"
    assert set(first["sim_detail"]) >= {"dims", "phase_ring", "dir_strength", "cycle_gap"}
    assert list(first["dims"]) == list(cp.DIM_ORDER)
    assert first["dims"]["cycle"] is None  # 历史月无相位角，不补造
    assert first["fwd_h6"] == {"US_EQ": first["ret_h6"]}
    assert all(a["selected"] is True for a in analogs)


def test_asset_without_case_has_empty_analogs() -> None:
    out = cp.build_analog_assets([_case()], 0.5)
    assert out["CRYPTO"]["analogs"] == []
    assert out["CASH"]["analogs"] == []
    assert out["GOLD"]["analogs"] == []


def test_layer_effect_tercile_and_ratio_are_measured() -> None:
    values = [-0.8, -0.7, -0.5, -0.3, -0.1, 0.05, 0.1, 0.2, 0.4, 0.6, 0.7, 0.9]
    cases = _strength_cases(values)
    factors_now = {"weights_used": {"fund": 0.5, "tech": 0.5}, "composite": 0.5}
    eff = cp.build_layer_effect(cases, factors_now)[0]
    assert eff["layer"] == "structure"
    assert eff["strength_source"] == "五维综合分（dims 加权 composite）"
    assert eff["current_strength"] == 0.5
    assert eff["tercile"] == "high"
    assert eff["subset_A"]["n"] == 5
    assert eff["subset_B"]["n"] == 12
    assert eff["subset_A"]["label"] == "同档（high）"
    assert eff["subset_B"]["label"] == "全部候选"
    assert eff["authored_coefficient"] is False
    assert eff["subset_A"]["pred"] == round(0.056, 6)
    assert eff["constraint_ratio"] == round(eff["subset_A"]["pred"] / eff["subset_B"]["pred"], 4)
    assert eff["band_width_ratio"] == round(
        eff["subset_A"]["band_width"] / eff["subset_B"]["band_width"], 4
    )


def test_layer_effect_thin_subset_outputs_null_not_default() -> None:
    cases = _strength_cases([-0.8, -0.6, -0.4, -0.2, 0.0, 0.2, 0.4, 0.6, 0.8])
    factors_now = {"weights_used": {"fund": 0.5, "tech": 0.5}, "composite": 0.5}
    eff = cp.build_layer_effect(cases, factors_now)[0]
    assert eff["subset_A"]["n"] == 4
    assert eff["subset_A"]["n_eff"] < 5.0
    assert eff["subset_A"]["pred"] is None
    assert eff["constraint_ratio"] is None
    assert "n_eff<5" in eff["note"]


def test_layer_effect_without_current_composite_has_no_subset_a() -> None:
    cases = _strength_cases([-0.4, 0.0, 0.4])
    eff = cp.build_layer_effect(cases, {"weights_used": {"fund": 1.0}, "composite": None})[0]
    assert eff["current_strength"] is None
    assert eff["tercile"] is None
    assert eff["subset_A"]["n"] == 0
    assert eff["subset_A"]["pred"] is None
    assert eff["constraint_ratio"] is None
