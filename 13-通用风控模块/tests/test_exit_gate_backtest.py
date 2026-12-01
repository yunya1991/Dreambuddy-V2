#!/usr/bin/env python3
"""13 域离场门禁回测测试（SPEC AC-7 / Task 9）
================================================
覆盖：walk-forward 分折、OCO 基线模拟、13 域折内评估、门禁判定与稳定性评分。
不依赖 pandas / 11 域 / 54 域（注入合成 df）。
"""

import math
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

import exit_gate_backtest as egb  # noqa: E402
import optimize_exit_params as oep  # noqa: E402


def _synth_df(n=400):
    closes = []
    px = 100.0
    for i in range(n):
        px *= 1.0 + 0.002 + 0.01 * math.sin(i / 7.0)
        closes.append(px)
    return {
        "close": closes,
        "high": [c * 1.004 for c in closes],
        "low": [c * 0.996 for c in closes],
    }


class TestFolds(unittest.TestCase):
    def test_split_covers_range_no_overlap(self):
        folds = egb.walk_forward_folds(100, 4)
        self.assertEqual(folds, [(0, 25), (25, 50), (50, 75), (75, 100)])

    def test_uneven_split(self):
        folds = egb.walk_forward_folds(10, 3)
        self.assertEqual(len(folds), 3)
        self.assertEqual(folds[0][0], 0)
        self.assertEqual(folds[-1][1], 10)
        for (_a, b), (c, _) in zip(folds, folds[1:], strict=False):
            self.assertEqual(b, c)

    def test_zero_bars(self):
        self.assertEqual(egb.walk_forward_folds(0, 4), [])


class TestOco(unittest.TestCase):
    def test_oco_runs_and_numeric(self):
        res = egb.simulate_oco(_synth_df(200))
        for k in ("avg_pnl", "max_dd", "n_trades"):
            self.assertIn(k, res)
        self.assertGreaterEqual(res["n_trades"], 1)

    def test_oco_short_no_crash(self):
        res = egb.simulate_oco({"close": [100.0]})
        self.assertEqual(res["n_trades"], 0)


class TestStability(unittest.TestCase):
    def test_stable_scores_high(self):
        self.assertEqual(egb.fold_stability_score([0.01, 0.011, 0.009, 0.0105]), 5)

    def test_volatile_sign_flip_scores_low(self):
        self.assertLessEqual(egb.fold_stability_score([0.05, -0.05, 0.05, -0.05]), 2)

    def test_too_few_folds_low(self):
        self.assertEqual(egb.fold_stability_score([0.01]), 1)


class TestRunGate(unittest.TestCase):
    def test_report_keys_and_consistency(self):
        df = _synth_df(400)
        params = oep.sample_params("trend", seed=5, trial_index=0)
        rep = egb.run_gate(
            "BTC", "trend", df, params, folds=4, regime_provider=lambda _sub: "trend"
        )
        for k in (
            "domain13",
            "oco",
            "gate",
            "pass",
            "thresholds",
            "fold_regimes",
            "trend_folds",
            "trend_avg_pnl",
        ):
            self.assertIn(k, rep)
        for k in (
            "trend_avg_pnl_nonneg",
            "drawdown_ok",
            "not_worse_than_oco",
            "fold_stability_score",
            "fold_stability_ok",
            "passed",
        ):
            self.assertIn(k, rep["gate"])
        self.assertEqual(rep["fold_regimes"], ["trend"] * 4)
        self.assertEqual(rep["trend_folds"], 4)
        self.assertTrue(1 <= rep["gate"]["fold_stability_score"] <= 5)
        recomputed = all(
            rep["gate"][k]
            for k in (
                "trend_avg_pnl_nonneg",
                "drawdown_ok",
                "not_worse_than_oco",
                "fold_stability_ok",
            )
        )
        self.assertEqual(recomputed, rep["gate"]["passed"])
        self.assertEqual(recomputed, rep["pass"])

    def test_regime_aware_chop_folds_fail_trend_gate(self):
        df = _synth_df(400)
        params = oep.sample_params("trend", seed=6, trial_index=0)
        rep = egb.run_gate("BTC", "trend", df, params, folds=4, regime_provider=lambda _sub: "chop")
        self.assertEqual(rep["fold_regimes"], ["chop"] * 4)
        self.assertEqual(rep["trend_folds"], 0)
        # 无 trend 折 → 趋势期门禁无法验证，fail-closed
        self.assertFalse(rep["gate"]["trend_avg_pnl_nonneg"])
        self.assertFalse(rep["pass"])

    def test_no_data_fails_closed(self):
        rep = egb.run_gate(
            "BTC",
            "trend",
            {"close": [100.0]},
            {"chandelier_N": 10, "chandelier_k": 2.0, "trailing_arm_pct": 0.02},
        )
        self.assertFalse(rep["pass"])
        self.assertEqual(rep["error"], "no_data")


if __name__ == "__main__":
    unittest.main(verbosity=2)
