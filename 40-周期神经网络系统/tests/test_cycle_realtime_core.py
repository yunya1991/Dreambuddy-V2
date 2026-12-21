"""周期实时引擎 · 核心纯函数单测（参考行 / ppy / level / MODWT / Hilbert）。"""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / "scripts" / "cycle_realtime_core.py"

_spec = importlib.util.spec_from_file_location("cycle_realtime_core", SCRIPT)
core = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(core)  # type: ignore[union-attr]


def _sine(n: int, period: float, amp: float = 1.0) -> list[float]:
    return [amp * math.sin(2 * math.pi * t / period) for t in range(n)]


def test_reference_row_is_month_start_midnight():
    assert core.is_reference_row("2026-10-01T00:00") is True
    assert core.is_reference_row("2026-12-20T04:00") is False
    assert core.is_reference_row("2026-12-01T01:00") is False


def test_split_rows_counts_snapshots():
    rows = [
        ("2026-09-01T00:00", 1.0),
        ("2026-10-01T00:00", 2.0),
        ("2026-12-04T18:00", 2.0),
        ("2026-12-20T15:00", 3.0),
    ]
    ref, dropped = core.split_rows(rows)
    assert [r[1] for r in ref] == [1.0, 2.0]
    assert dropped == 2


def test_infer_ppy_month_quarter():
    months = [f"{1992 + i // 12:04d}-{i % 12 + 1:02d}-01T00:00" for i in range(36)]
    assert core.infer_ppy(months) == ("M", 12)
    quarters = [f"{1992 + i // 4:04d}-{i % 4 * 3 + 1:02d}-01T00:00" for i in range(20)]
    assert core.infer_ppy(quarters) == ("Q", 4)


def test_to_grid_marks_gap_and_carries_forward():
    rows = [
        ("2024-01-01T00:00", 10.0),
        ("2024-02-01T00:00", 11.0),
        ("2024-04-01T00:00", 13.0),
    ]
    grid, values, gaps, ppy = core.to_grid(rows)
    assert ppy == 12
    assert grid == ["2024-01", "2024-02", "2024-03", "2024-04"]
    assert values == [10.0, 11.0, 11.0, 13.0]
    assert gaps == [False, False, True, False]


def test_choose_level_kitchin():
    out = core.choose_level((3, 5), 12, 418)
    assert out["j"] == 5 and out["j_used"] == 5
    assert out["overlap"] == 1.0 and out["exact"] is True
    assert out["analyzed_band_obs"] == [32, 64]
    assert out["weak_band"] is False and out["insufficient_n"] is False


def test_choose_level_juglar():
    out = core.choose_level((7, 11), 4, 319)
    assert out["j"] == 5 and out["j_used"] == 5
    assert out["overlap"] == 0.75 and out["exact"] is False
    assert out["analyzed_band_obs"] == [32, 64]
    assert out["weak_band"] is False


def test_choose_level_kuznets_overlap_0_633():
    """REVIEW3 N3：带 180–300 月、j=7 交集 76 → 76/120=0.633（合规）。"""
    out = core.choose_level((15, 25), 12, 815)
    assert out["j"] == 7 and out["j_used"] == 7
    assert out["overlap"] == 0.633
    assert out["weak_band"] is False
    assert out["analyzed_band_obs"] == [128, 256]


def test_choose_level_insufficient_n():
    out = core.choose_level((3, 5), 12, 6)
    assert out["insufficient_n"] is True


def test_modwt_detail_length_preserved():
    arr = _sine(418, 60)
    for j in (3, 5, 7):
        d = core.modwt_detail(arr, j)
        assert d.shape == (418,)


def test_hilbert_period_on_synthetic_sine():
    arr = _sine(600, 60)
    d = core.modwt_detail(arr, 5)
    st = core.hilbert_state(d, ppy=12, band_obs=(32, 64))
    assert st["period_valid"] is True
    assert 55 <= st["period_obs"] <= 65
    assert 55 <= st["period_months"] <= 65
    assert 0 <= st["phase_deg"] < 360


def test_amplitude_z_positive_on_sine():
    d = core.modwt_detail(_sine(418, 60), 5)
    st = core.hilbert_state(d, ppy=12, band_obs=(32, 64))
    z = core.amplitude_z(d, st["amplitude"])
    assert z > 0.5


def test_iaaft_preserves_distribution_roughly():
    rng = np.random.default_rng(0)
    arr = np.sin(np.linspace(0, 20, 300)) + 0.1 * rng.standard_normal(300)
    sur = core.iaaft_surrogate(arr, n_iter=30, rng=rng)
    assert sur.shape == arr.shape
    assert np.allclose(np.sort(sur), np.sort(arr), atol=1e-6)

    def spectrum(x):
        return np.abs(np.fft.rfft(x))

    rel = np.linalg.norm(spectrum(sur) - spectrum(arr)) / np.linalg.norm(spectrum(arr))
    assert rel < 0.35
