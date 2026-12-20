# -*- coding: utf-8 -*-
"""资产配额引擎验收测试（62 SPEC-62-周期资产配置表 v0.1.2）。

覆盖 AC-A2 / A3 / A4 / A5 / A6 / A7 / A8 / A9 / A10 / A18 / A19，
以及缺层重归一化、两层缺 fail-closed、clamp 不收敛不出 target。
全部使用固定 fixture，不依赖真实 19 DAL / 网络。
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_DOMAIN = Path(__file__).resolve().parents[1]
_SCRIPTS = _DOMAIN / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def alloc():
    return _load("asset_alloc", _SCRIPTS / "asset_alloc.py")


@pytest.fixture()
def params(alloc):
    return alloc.load_params()


@pytest.fixture()
def theory(alloc):
    """固定理论产物 fixture（相位与当期无关，仅用于算法验收）。"""
    return alloc.theory_block(
        {
            "generated_at": "2026-12-20T00:00:00+00:00",
            "contract_version": "0.7.0",
            "data_cutoff": "2026-10",
            "cycles": {
                "kondratieff": {"phase": "depression"},
                "juglar": {"phase": "contraction"},
                "kitchin": {"phase": "active_restock"},
            },
        },
        "40-周期神经网络系统/theory_cycle.json",
    )


@pytest.fixture()
def merrill(alloc):
    return alloc.merrill_block(
        {
            "schema": "merrill_dual_run.v1",
            "as_of": "2026-12-13",
            "agree": False,
            "r40": {"quadrant": "stagflation"},
            "r29": {"quadrant": "reflation"},
        },
        "40-周期神经网络系统/runtime/merrill_dual_run_20261213.json",
    )


def _computed(alloc, params, theory, merrill):
    phases, lambdas, degraded = alloc.build_phases(theory, merrill, params)
    out = alloc.compose(phases, params)
    out["phases"] = phases
    out["lambdas"] = lambdas
    out["phase_degraded"] = degraded
    return out


# ── A10：矩阵形状与单元硬顶 ──────────────────────────────────────


def test_matrix_shape_and_cell_cap(params, alloc):
    classes = params["classes"]
    rows = params["matrix"]["rows"]
    assert len(rows) == 14
    for row in rows:
        assert set(row["delta"].keys()) == set(classes)
        for value in row["delta"].values():
            assert -params["matrix"]["cell_cap"] <= value <= params["matrix"]["cell_cap"]


def test_matrix_row_index_matches_phase(params, alloc):
    rows = params["matrix"]["rows"]
    index = {(r["group"], r["phase"]): i for i, r in enumerate(rows)}
    # SPEC §7.2 示例的 0-based 行号
    assert index[("kondratieff", "depression")] == 2
    assert index[("merrill", "stagflation")] == 6
    assert index[("juglar", "contraction")] == 9
    assert index[("kitchin", "active_restock")] == 11


# ── A2 / A6：SAA 与 λ 契约 ───────────────────────────────────────


def test_saa_sums_to_100(params):
    assert abs(sum(params["saa"].values()) - 100) <= 0.01


def test_lambda_contract(params):
    lam = params["lambda"]
    assert lam["kondratieff"] == 0
    counted = lam["merrill"] + lam["juglar"] + lam["kitchin"]
    assert abs(counted - 1.0) <= 1e-9
    assert (lam["merrill"], lam["juglar"], lam["kitchin"]) == (0.47, 0.29, 0.24)


def test_effective_lambda_matches_params_when_three_layers_present(alloc, params, theory, merrill):
    out = _computed(alloc, params, theory, merrill)
    assert out["lambdas"]["kondratieff"] == 0.0
    assert out["lambdas"]["merrill"] == params["lambda"]["merrill"]
    assert out["lambdas"]["juglar"] == params["lambda"]["juglar"]
    assert out["lambdas"]["kitchin"] == params["lambda"]["kitchin"]
    assert not any(item.startswith("layer_missing") for item in out["phase_degraded"])


# ── A3 / A4 / A18 / A19 / A5：合成口径 ───────────────────────────


def test_compose_matches_spec_example(alloc, params, theory, merrill):
    out = _computed(alloc, params, theory, merrill)
    raw = out["taa_raw"]
    # SPEC §5.3：美林=滞胀 / 朱格拉=收缩 / 基钦=主动补库 的 Σλ·Δ
    assert raw["CASH"] == pytest.approx(1.28, abs=1e-9)
    assert raw["CRYPTO"] == pytest.approx(-1.04, abs=1e-9)
    assert raw["GOLD"] == pytest.approx(1.70, abs=1e-9)
    assert raw["US_EQ"] == pytest.approx(-1.51, abs=1e-9)
    assert raw["US_SEC"] == pytest.approx(-1.51, abs=1e-9)
    assert raw["CN_EQ"] == pytest.approx(-0.52, abs=1e-9)
    assert raw["BOND"] == pytest.approx(-0.13, abs=1e-9)
    assert raw["COMM"] == pytest.approx(1.60, abs=1e-9)


def test_taa_neutral_zero_sum(alloc, params, theory, merrill):
    out = _computed(alloc, params, theory, merrill)
    assert abs(sum(out["taa_neutral"].values())) <= 1e-9


def test_target_budget_and_caps(alloc, params, theory, merrill):
    out = _computed(alloc, params, theory, merrill)
    assert abs(sum(out["target"].values()) - 100) <= 0.05
    cap = params["constraints"]["cap"]
    invariant = params["constraints"]["invariant"]
    for cls, value in out["target"].items():
        assert value >= 0
        deviation = abs(value - params["saa"][cls])
        assert deviation <= cap + 0.05
        assert deviation <= invariant
    assert out["target"]["CRYPTO"] <= params["constraints"]["crypto_cap"]
    assert out["target"]["CASH"] >= params["constraints"]["cash_floor"]


def test_rel_cap_and_iterations(alloc, params, theory, merrill):
    out = _computed(alloc, params, theory, merrill)
    rel_cap = params["constraints"]["rel_cap"]
    for cls, rel in out["rel_delta"].items():
        assert abs(rel) <= rel_cap + 1e-3 or cls in out["constraints"]["clamped_rel"]
    assert out["constraints"]["iterations"] <= params["constraints"]["iterations"]
    assert "clamp_no_converge" not in out["degraded"]


def test_band_not_triggered_for_example(alloc, params, theory, merrill):
    out = _computed(alloc, params, theory, merrill)
    assert out["band"]["status"] == "inside_band"
    assert out["band"]["hit"] == []
    assert out["turnover"]["est_annual_pct"] == 0.0


# ── 相对上限 / 不收敛 / 缺层 ─────────────────────────────────────


def test_project_clamps_relative_ratio(alloc, params):
    constraints = dict(params["constraints"])
    saa = dict.fromkeys(params["classes"], 12.5)
    saa["COMM"] = 4.0  # 小权重类：4pp 相对变动 100% → 压到 50%（2pp）
    out = alloc.project(
        {c: (4.0 if c == "COMM" else 0.0) for c in params["classes"]}, saa, constraints
    )
    assert "COMM" in out["clamped_rel"]
    assert abs(out["neutral"]["COMM"]) <= 2.0 + 1e-9


def test_project_not_converged_when_single_iteration(alloc, params):
    constraints = dict(params["constraints"])
    constraints["iterations"] = 1
    saa = dict.fromkeys(params["classes"], 12.5)
    out = alloc.project({"CASH": 9.0, "CRYPTO": -9.0}, saa, constraints)
    assert out["converged"] is False


def test_missing_merrill_renormalizes(alloc, params, theory):
    merrill = {"available": False, "reason": "merrill_runtime_missing"}
    phases, lambdas, degraded = alloc.build_phases(theory, merrill, params)
    assert "layer_missing:merrill" in degraded
    assert lambdas["merrill"] == 0.0
    counted = lambdas["juglar"] + lambdas["kitchin"]
    assert abs(counted - 1.0) <= 1e-9
    out = alloc.compose(phases, params)
    assert out["target"] is not None
    assert abs(sum(out["target"].values()) - 100) <= 0.05


def test_two_layers_missing_fail_closed(alloc, params):
    theory = {"available": False, "phases": {}}
    merrill = {"available": False}
    phases, lambdas, degraded = alloc.build_phases(theory, merrill, params)
    assert "no_counted_layers" in degraded
    out = alloc.compose(phases, params)
    assert out["target"] is None
    assert out["deltas"] is None
    assert "no_counted_layers" in out["degraded"]


# ── A7 / A8 / A9：幂等与红线 ────────────────────────────────────


def test_run_is_idempotent(alloc, tmp_path, params, theory, merrill):
    params_path = tmp_path / "params.json"
    params_path.write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
    theory_path = tmp_path / "theory.json"
    theory_path.write_text(
        json.dumps(
            {
                "generated_at": "2026-12-20T00:00:00+00:00",
                "contract_version": "0.7.0",
                "cycles": {
                    "kondratieff": {"phase": "depression"},
                    "juglar": {"phase": "contraction"},
                    "kitchin": {"phase": "active_restock"},
                },
            }
        ),
        encoding="utf-8",
    )
    merrill_path = tmp_path / "merrill.json"
    merrill_path.write_text(
        json.dumps({"agree": True, "r40": {"quadrant": "stagflation"}}), encoding="utf-8"
    )
    out_path = tmp_path / "allocation_plan.json"
    history_path = tmp_path / "weights_history.json"
    snapshot_dir = tmp_path / "snapshots"

    kwargs = {
        "as_of": "2026-Q4",
        "params_path": params_path,
        "theory_path": theory_path,
        "merrill_path": merrill_path,
        "out_path": out_path,
        "history_path": history_path,
        "snapshot_dir": snapshot_dir,
    }
    assert alloc.run(**kwargs) == 0
    first = json.loads(out_path.read_text(encoding="utf-8"))
    assert alloc.run(**kwargs) == 0
    second = json.loads(out_path.read_text(encoding="utf-8"))

    assert first["run_hash"] == second["run_hash"]
    assert first["idempotency_key"] == "2026-Q4|alloc_params.v2|saa.v2"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    assert len(history["entries"]) == 1
    assert history["history_conflict"] is False
    assert (snapshot_dir / "2026-Q4.json").exists()


def test_plan_red_lines(alloc, tmp_path, params, theory, merrill):
    out = _computed(alloc, params, theory, merrill)
    plan = alloc.build_plan(params, theory, merrill, out, "2026-Q4", out["degraded"], "snap.json")
    assert plan["direction"] is None
    blob = alloc.canonical_json(plan)
    assert "macro_constraint" not in blob
    assert '"caps"' not in blob
    assert plan["matrix"]["cell_cap"] == 4
    assert len(plan["matrix"]["rows"]) == 14
    assert plan["saa_version"] == "saa.v2"


def test_quarter_of(alloc):
    assert alloc.quarter_of("2026-Q4") == "2026-Q4"
    assert alloc.quarter_of("2026-12-20") == "2026-Q4"
    assert alloc.quarter_of("2026-01") == "2026-Q1"
    with pytest.raises(ValueError):
        alloc.quarter_of("")
