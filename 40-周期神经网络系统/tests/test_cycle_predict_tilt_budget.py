"""build_tilt 预算中性投影单测：Σtilt = 0（CASH 吸收差额）+ 单类硬顶回填（无 IO）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent / "scripts")
)  # noqa: guard-sys-path — 同域 scripts 内导入

import cycle_predict as cp

ASSETS = ["CASH", "CRYPTO", "GOLD", "US_EQ", "US_SEC", "CN_EQ", "BOND", "COMM"]

# 实测口径：kitchin active_restock → passive_restock 的条件 delta（合计 −6pp，非零和）
COND_RAW = {
    "CASH": 2.0,
    "CRYPTO": -3.0,
    "GOLD": 1.0,
    "US_EQ": -2.0,
    "US_SEC": -3.0,
    "CN_EQ": -1.0,
    "BOND": 2.0,
    "COMM": -2.0,
}


def _alloc() -> dict:
    def row(group: str, phase: str, delta: dict, counts: bool = True) -> dict:
        return {
            "key": f"{group}.{phase}",
            "group": group,
            "phase": phase,
            "counts_weight": counts,
            "delta": delta,
        }

    return {
        "as_of_quarter": "2026-Q4",
        "phases": [{"cycle": "kitchin", "phase": "active_restock"}],
        "constraints": {"cash_floor": 8.0, "budget_neutral": "absolute_pp"},
        "matrix": {
            "rows": [
                row(
                    "kitchin",
                    "active_restock",
                    {
                        "CASH": -1,
                        "CRYPTO": 3,
                        "GOLD": -1,
                        "US_EQ": 2,
                        "US_SEC": 3,
                        "CN_EQ": 1,
                        "BOND": -2,
                        "COMM": 2,
                    },
                ),
                row(
                    "kitchin",
                    "passive_restock",
                    {
                        "CASH": 1,
                        "CRYPTO": 0,
                        "GOLD": 0,
                        "US_EQ": 0,
                        "US_SEC": 0,
                        "CN_EQ": 0,
                        "BOND": 0,
                        "COMM": 0,
                    },
                ),
                row("kondratieff", "depression", {"CASH": 1}, counts=False),
            ]
        },
    }


def test_project_zero_sum_puts_residual_on_cash() -> None:
    proj = cp.project_tilt_cash(COND_RAW)
    assert abs(sum(proj.values())) < 1e-9
    # 差额 −6pp 全部落到 CASH：2 − (−6) = 8
    assert proj["CASH"] == 8.0
    # 其余类保持原位，不被均摊稀释
    assert proj["CRYPTO"] == -3.0
    assert proj["US_SEC"] == -3.0


def test_project_without_cash_falls_back_to_equal_split() -> None:
    cond = {"CRYPTO": -3.0, "US_EQ": -2.0, "GOLD": 1.0}
    proj = cp.project_tilt_cash(cond)
    assert abs(sum(proj.values())) < 1e-9
    # 无 CASH → 等额分摊差额（−6/3 = −2），尾差收到绝对值最大项
    assert proj["CRYPTO"] == -1.6667
    assert proj["US_EQ"] == -0.6667
    assert proj["GOLD"] == 2.3334


def test_clamp_caps_single_and_rebalances_to_cash() -> None:
    tilt = {"CASH": 1.0, "CRYPTO": -5.0, "US_EQ": 4.0, "GOLD": 0.0}
    out = cp.clamp_tilt_cash(tilt)
    assert out["CRYPTO"] == -3.0
    assert out["US_EQ"] == 3.0
    assert abs(sum(out.values())) < 1e-9
    # 超顶溢出（−2 + 1）回填 CASH：1 + (−2) + 1 = 0
    assert abs(out["CASH"]) < 1e-9


def test_build_tilt_is_budget_neutral() -> None:
    out = cp.build_tilt(_alloc(), "passive_restock", ASSETS, {}, p_turn_12m=0.3333)
    tilts = [r["tilt_pp"] for r in out["tilt"]]
    assert all(t is not None for t in tilts)
    assert abs(sum(tilts)) < 1e-9
    assert out["budget_neutral_method"] == "cash_absorb"
    assert out["tilt_sum_pp"] == 0.0
    # CASH 吸收全部差额 → +2 档；被减的两类保持 −1 档（信号未被均摊稀释）
    by_asset = {r["asset"]: r for r in out["tilt"]}
    assert by_asset["CASH"]["grade"] == 2
    assert by_asset["CRYPTO"]["grade"] == -1
    assert by_asset["US_SEC"]["grade"] == -1
    # 总换手 ≤ 10pp
    assert sum(abs(t) for t in tilts) <= out["constraints"]["max_total_turnover_pp"]


def test_build_tilt_without_w_eff_keeps_null() -> None:
    out = cp.build_tilt(_alloc(), "passive_restock", ASSETS, {}, p_turn_12m=None)
    assert all(r["tilt_pp"] is None for r in out["tilt"])
    assert all(r["grade"] == 0 for r in out["tilt"])
    assert out["tilt_sum_pp"] == 0.0
