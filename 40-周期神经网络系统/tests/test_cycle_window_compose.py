"""S-AC16：compose_window.v1 单测（唯一实现、量纲、单调、退化）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / "scripts" / "cycle_window_compose.py"

_spec = importlib.util.spec_from_file_location("cycle_window_compose", SCRIPT)
mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(mod)  # type: ignore[union-attr]

compose_window = mod.compose_window
add_months = mod.add_months


def test_formula_version_matches_spec():
    assert mod.FORMULA_VERSION == "compose_window.v1"


def test_spec_example_recompute():
    """SPEC §3.4 示例：25/28/34 + elapsed 27 + 残余 16/21/26 → 43/43/53。"""
    out = compose_window(
        anchor="2024-09",
        elapsed_months=27,
        dist_raw={"p25": 25, "p50": 28, "p75": 34},
        residual={"lo": 16, "point": 21, "hi": 26},
    )
    assert out["guard_ok"] is True
    assert out["composed"] == {"w25": 43, "w50": 43, "w75": 53}
    assert all(out["elapsed_months"] <= out["composed"][k] for k in ("w25", "w50", "w75"))
    assert out["formula_version"] == "compose_window.v1"
    assert add_months(out["anchor"], out["composed"]["w25"]) == "2028-04"
    assert add_months(out["anchor"], out["composed"]["w75"]) == "2029-02"


def test_data_diagram_example_recompute():
    """数据图示例：44/50/58 + elapsed 27 + 残余 12/18/24 → 44/47.5/58。"""
    out = compose_window(
        anchor="2024-09",
        elapsed_months=27,
        dist_raw={"p25": 44, "p50": 50, "p75": 58},
        residual={"lo": 12, "point": 18, "hi": 24},
    )
    assert out["guard_ok"] is True
    assert out["composed"] == {"w25": 44, "w50": 47.5, "w75": 58}


def test_juglar_diagram_example_recompute():
    """朱格拉示例：30/34/40 + elapsed 26 + 残余 11/16/22 → 37/38/48。"""
    out = compose_window(
        anchor="2024-10",
        elapsed_months=26,
        dist_raw={"p25": 30, "p50": 34, "p75": 40},
        residual={"lo": 11, "point": 16, "hi": 22},
    )
    assert out["guard_ok"] is True
    assert out["composed"] == {"w25": 37, "w50": 38, "w75": 48}
    assert add_months(out["anchor"], out["composed"]["w25"]) == "2027-11"
    assert add_months(out["anchor"], out["composed"]["w75"]) == "2028-10"


def test_elapsed_dominates_when_window_already_passed():
    """已过去时间超过全部估计 → 三档都被 elapsed 抬起（拐点不发生在过去）。"""
    out = compose_window(
        anchor="2020-01",
        elapsed_months=100,
        dist_raw={"p25": 25, "p50": 28, "p75": 34},
        residual={"lo": 16, "point": 21, "hi": 26},
    )
    assert out["guard_ok"] is True
    assert out["composed"] == {"w25": 116, "w50": 116, "w75": 126}


def test_guard_fails_on_non_monotonic_dist():
    out = compose_window(
        anchor="2024-09",
        elapsed_months=27,
        dist_raw={"p25": 40, "p50": 20, "p75": 30},
        residual={"lo": 16, "point": 21, "hi": 26},
    )
    assert out["guard_ok"] is False
    assert out["composed"] == {"w25": 27, "w50": 27, "w75": 27}


def test_guard_fails_on_non_monotonic_residual():
    out = compose_window(
        anchor="2024-09",
        elapsed_months=27,
        dist_raw={"p25": 25, "p50": 28, "p75": 34},
        residual={"lo": 30, "point": 21, "hi": 26},
    )
    assert out["guard_ok"] is False
    assert out["composed"] == {"w25": 27, "w50": 27, "w75": 27}


def test_guard_fails_on_missing_input():
    out = compose_window(
        anchor="2024-09",
        elapsed_months=27,
        dist_raw={"p25": 25, "p50": 28},
        residual={"lo": 16, "point": 21, "hi": 26},
    )
    assert out["guard_ok"] is False
    assert out["dist_raw"]["p25"] is None
    assert out["composed"] == {"w25": 27, "w50": 27, "w75": 27}


def test_guard_fails_on_bool_input():
    """bool 是 int 子类，必须显式拒绝，避免 True/False 混进月数。"""
    out = compose_window(
        anchor="2024-09",
        elapsed_months=27,
        dist_raw={"p25": True, "p50": 28, "p75": 34},
        residual={"lo": 16, "point": 21, "hi": 26},
    )
    assert out["guard_ok"] is False


def test_monotonic_invariant_on_grid():
    for elapsed in (0, 1, 12, 27, 60):
        for p25 in (10, 25, 44):
            for spread in (2, 8, 24):
                out = compose_window(
                    anchor="2024-09",
                    elapsed_months=elapsed,
                    dist_raw={"p25": p25, "p50": p25 + spread // 2, "p75": p25 + spread},
                    residual={"lo": 4, "point": 8, "hi": 12},
                )
                assert out["guard_ok"] is True
                w = out["composed"]
                assert elapsed <= w["w25"] <= w["w50"] <= w["w75"]


def test_add_months_boundaries():
    assert add_months("2024-09", 43) == "2028-04"
    assert add_months("2026-12", 1) == "2027-01"
    assert add_months("2024-01", -1) == "2023-12"
    assert add_months("2024-01", 0) == "2024-01"


def test_no_calendar_keys_in_output():
    """turn_window 只放原料：产物内不得出现 from/to/date 键（S-AC4 的模块级保障）。"""
    out = compose_window(
        anchor="2024-09",
        elapsed_months=27,
        dist_raw={"p25": 25, "p50": 28, "p75": 34},
        residual={"lo": 16, "point": 21, "hi": 26},
    )
    assert not ({"from", "to", "date"} & set(out))
    assert not ({"from", "to", "date"} & set(out["composed"]))
