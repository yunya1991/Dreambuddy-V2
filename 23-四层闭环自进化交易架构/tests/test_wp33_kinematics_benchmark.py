#!/usr/bin/env python3
"""WP3.3 运动学增量基准的最小行为测试（TDD 先行）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MOD_PATH = ROOT / "scripts" / "wp33_kinematics_benchmark_readonly.py"


def load_module():
    spec = importlib.util.spec_from_file_location("wp33_kinematics_benchmark_readonly", MOD_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _kin(n: int, *, nan_row: int | None = None) -> dict:
    dims = ["C1", "C2", "C3", "C4", "C6", "C7", "C8", "news"]
    feats = ("lvl_rz", "vel_7d", "acc_7d", "curv", "agree", "disp")
    out = {}
    for di, dim in enumerate(dims):
        out[dim] = {}
        for fi, name in enumerate(feats):
            arr = np.full(n, 0.1 * (di + 1) + 0.01 * fi, dtype=float)
            if nan_row is not None and di == 0:
                arr[nan_row] = np.nan
            out[dim][name] = arr
    return out


def _rows(n: int) -> list[dict]:
    rng = np.random.default_rng(3)
    vol = np.abs(rng.normal(0.02, 0.005, size=n))
    return [
        {"past20": float(rng.normal(0, 0.05)), "sigma1": float(vol[i]), "i": i} for i in range(n)
    ]


def test_candidates_frozen_and_shapes():
    mod = load_module()
    rows = _rows(5)
    mats = mod.candidate_matrices(rows, _kin(5))

    assert list(mats) == ["K0_price", "K1_price_kin", "K2_price_kin_regime"]
    assert mats["K0_price"].shape == (5, 1)
    assert mats["K1_price_kin"].shape == (5, 1 + 8 * 6 + 8)
    assert mats["K2_price_kin_regime"].shape == (5, 1 + 8 * 6 + 8 + 1 + 7 * 7)
    for key, mat in mats.items():
        assert np.all(np.isfinite(mat)), key
    np.testing.assert_array_equal(mats["K0_price"][:, 0], [r["past20"] for r in rows])


def test_missing_dim_zeroed_with_indicator():
    mod = load_module()
    rows = _rows(4)
    mat = mod.candidate_matrices(rows, _kin(4, nan_row=2))["K1_price_kin"]

    # 列布局：price(1) + 48 运动学 + 8 缺失指示位
    first_dim = mat[:, 1:7]
    assert np.allclose(first_dim[2], 0.0)
    assert np.allclose(first_dim[0], [0.1 + 0.01 * k for k in range(6)], rtol=0, atol=1e-12)
    assert mat[2, 49] == 1.0  # C1 缺失指示位
    assert mat[0, 49] == 0.0
    assert np.allclose(mat[2, 7:13], [0.2 + 0.01 * k for k in range(6)])  # 其余维度仍可用


def test_asof_alignment_never_uses_future_feature_point():
    mod = load_module()
    day = 86400

    class FakeF:
        timestamps = np.array([day - 1, 2 * day - 1], dtype=np.int64)
        features = {"lvl_rz": np.array([1.0, 2.0])}

    ts = [int(1.5 * day), int(2.5 * day), int(0.5 * day)]
    aligned = mod.align_features(FakeF, ts)
    assert aligned["lvl_rz"][0] == 1.0  # 1.5 日只能看到第 1 天末
    assert aligned["lvl_rz"][1] == 2.0
    assert np.isnan(aligned["lvl_rz"][2])


def _met(sr: float, ic: float = 0.1, cov95: float = 0.95, n: int = 240) -> dict:
    return {
        "n": n,
        "ic": ic,
        "cov95": cov95,
        "net_sharpe": {"20": sr, "10": sr, "30": sr},
    }


def test_symbol_verdict_requires_all_six_criteria():
    mod = load_module()
    base = _met(1.0)
    good = dict(_met(1.5), spa_p=0.01, fold_delta_sharpe=[0.2, 0.1, -0.1, 0.3])
    assert mod.symbol_verdict(good, base) == "PASS"

    bad_spa = dict(good, spa_p=0.20)
    assert mod.symbol_verdict(bad_spa, base) == "NO_INCREMENT"

    bad_cov = dict(good, cov95=0.80)
    assert mod.symbol_verdict(bad_cov, base) == "NO_INCREMENT"

    bad_ic = dict(good, ic=-0.01)
    assert mod.symbol_verdict(bad_ic, base) == "NO_INCREMENT"

    fewer_folds = dict(good, fold_delta_sharpe=[0.3, -0.1, -0.2, -0.3])
    assert mod.symbol_verdict(fewer_folds, base) == "NO_INCREMENT"

    negative = dict(good, net_sharpe={"20": -0.5})
    assert mod.symbol_verdict(negative, base) == "NO_INCREMENT"


def test_ablation_dominance_across_two_symbols():
    mod = load_module()
    ablation = {
        "C1": {"BTC": 0.15, "ETH": 0.12, "SOL": 0.01},
        "C2": {"BTC": 0.05, "ETH": 0.05, "SOL": 0.11},
    }
    assert mod.ablation_dominant(ablation) == ["C1"]


def test_final_gate_needs_majority_and_no_dominance():
    mod = load_module()
    verdicts = {
        "K1_price_kin": {"BTC": "PASS", "ETH": "PASS", "SOL": "NO_INCREMENT"},
        "K2_price_kin_regime": {"BTC": "NO_INCREMENT", "ETH": "NO_INCREMENT", "SOL": "PASS"},
    }
    ablation = {"C2": {"BTC": 0.0, "ETH": 0.0, "SOL": 0.0}}
    out = mod.final_gate(verdicts, ablation)
    assert out["K1_price_kin"] == "PASS"
    assert out["K2_price_kin_regime"] == "NO_INCREMENT"
    assert out["global"] == "CONTINUE"

    blocked = mod.final_gate(verdicts, {"C1": {"BTC": 0.2, "ETH": 0.2, "SOL": 0.0}})
    assert blocked["K1_price_kin"] == "NO_INCREMENT"

    kill = mod.final_gate(
        {"K1_price_kin": {"BTC": "NO_INCREMENT", "ETH": "NO_INCREMENT", "SOL": "PASS"}},
        {},
    )
    assert kill["global"] == "KILL"


def test_multiseed_spa_is_small_when_candidate_dominates():
    mod = load_module()
    n = 240
    y = np.linspace(-0.01, 0.01, n)
    base = {"_mu": np.zeros(n), "_y": y}
    cand = {"_mu": y.copy(), "_y": y}
    p, sd = mod.multiseed_spa_p(cand, base, seeds=5)
    assert p < 0.05 and sd >= 0.0

    same = {"_mu": np.zeros(n), "_y": y}
    p_same, _ = mod.multiseed_spa_p(same, base, seeds=5)
    assert p_same == 1.0
