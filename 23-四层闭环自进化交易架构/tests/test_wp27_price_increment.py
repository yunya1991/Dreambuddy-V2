#!/usr/bin/env python3
"""WP2.7 价格增量实验的最小行为测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
MOD_PATH = ROOT / "scripts" / "wp27_price_increment_readonly.py"


def load_module():
    spec = importlib.util.spec_from_file_location("wp27_price_increment_readonly", MOD_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_candidates_are_preregistered_and_all_contain_price():
    mod = load_module()
    rows = [
        {"past20": 0.1, "z": {"C1": 1.0, "C7": 2.0}},
        {"past20": -0.2, "z": {"C1": -1.0, "C7": 3.0}},
    ]
    dims = ["C1", "C2", "C3", "C4", "C7", "C8", "news"]
    candidates = mod.candidate_matrices(rows, dims)

    assert list(candidates) == ["K0_price", "K1_price_all", "K2_price_c1c7", "K3_price_pool"]
    assert candidates["K0_price"].shape == (2, 1)
    assert candidates["K1_price_all"].shape == (2, 8)
    assert candidates["K2_price_c1c7"].shape == (2, 3)
    np.testing.assert_array_equal(candidates["K0_price"][:, 0], [0.1, -0.2])
    np.testing.assert_array_equal(candidates["K1_price_all"], candidates["K3_price_pool"])
    np.testing.assert_array_equal(candidates["K2_price_c1c7"][:, 1:], [[1.0, 2.0], [-1.0, 3.0]])


def test_calibration_split_is_ordered_and_disjoint():
    mod = load_module()
    fit_idx, calib_idx = mod.split_calibration(list(range(200)), size=60)
    assert len(fit_idx) == 140
    assert len(calib_idx) == 60
    assert max(fit_idx) < min(calib_idx)
    assert set(fit_idx).isdisjoint(calib_idx)


def test_fit_does_not_consume_future_targets():
    mod = load_module()
    rng = np.random.default_rng(7)
    X = rng.normal(size=(180, 3))
    y = X[:, 0] * 0.01 + rng.normal(scale=0.001, size=180)
    fit_idx = list(range(120))
    beta1 = mod.fit_candidate(X, y, fit_idx, h=1)
    y_future = y.copy()
    y_future[120:] = 999.0
    beta2 = mod.fit_candidate(X, y_future, fit_idx, h=1)
    np.testing.assert_allclose(beta1, beta2)


@pytest.mark.parametrize(
    ("spa_p", "fold_delta", "n", "expected"),
    [
        (0.01, [0.2, 0.1, -0.1, 0.3], 240, "PASS"),
        (0.20, [0.2, 0.1, -0.1, 0.3], 240, "NO_INCREMENT"),
        (0.01, [0.2, -0.1, -0.2, -0.3], 240, "NO_INCREMENT"),
        (0.01, [0.2, 0.1, -0.1, 0.3], 60, "INSUFFICIENT_SAMPLE"),
    ],
)
def test_increment_gate(spa_p, fold_delta, n, expected):
    mod = load_module()
    candidate = {
        "n": n,
        "ic": 0.1,
        "cov95": 0.95,
        "net_sharpe": {"20": 1.5},
        "spa_p": spa_p,
        "fold_delta_sharpe": fold_delta,
    }
    baseline = {"net_sharpe": {"20": 1.0}}
    assert mod.increment_verdict(candidate, baseline) == expected


def test_negative_candidate_cannot_pass_against_worse_baseline():
    mod = load_module()
    candidate = {
        "n": 240,
        "ic": 0.1,
        "cov95": 0.95,
        "net_sharpe": {"20": -0.5},
        "spa_p": 0.01,
        "fold_delta_sharpe": [0.2, 0.1, 0.3, 0.2],
    }
    baseline = {"net_sharpe": {"20": -1.0}}
    assert mod.increment_verdict(candidate, baseline) == "NO_INCREMENT"


def test_identical_predictions_are_not_significant():
    mod = load_module()
    mu = np.array([0.01, -0.02, 0.03])
    candidate = {"_mu": mu, "_y": np.array([0.02, 0.01, -0.01])}
    baseline = {"_mu": mu.copy()}
    assert mod.spa_against_baseline(candidate, baseline) == 1.0


def test_worse_candidate_cannot_get_significant_spa():
    mod = load_module()
    candidate = {"_mu": np.ones(240), "_y": np.zeros(240)}
    baseline = {"_mu": np.zeros(240)}
    assert mod.spa_against_baseline(candidate, baseline) == 1.0
