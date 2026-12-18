#!/usr/bin/env python3
"""13 域内部贝叶斯优化与无泄露 walk-forward（SPEC Task 13/14）。"""

import importlib
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))


def _module():
    try:
        return importlib.import_module("core.exit_optimization")
    except ModuleNotFoundError:
        return None


def _round(mod, index, *, censored=False, strategy="50-nn"):
    return mod.LedgerRound(
        round_id=f"r{index}",
        strategy_id=strategy,
        symbol="BTC-USDT-SWAP",
        side="long",
        exit_regime="trend",
        entry_price=100.0,
        quantity=1.0,
        opened_at=(
            f"2026-01-01T{index:02d}:00:00Z"
            if index < 24
            else f"2026-01-02T{index - 24:02d}:00:00Z"
        ),
        closed_at=None if censored else f"2026-02-{index // 24 + 1:02d}T{index % 24:02d}:00:00Z",
        censored=censored,
    )


class OptimizationTestCase(unittest.TestCase):
    def setUp(self):
        self.mod = importlib.import_module("core.exit_replay")
        self.opt = _module()
        self.assertIsNotNone(self.opt, "缺少 core.exit_optimization：贝叶斯/WF 闭环尚未实现")


class TestBayesianSearch(OptimizationTestCase):
    def test_real_bayes_optimizer_is_used_and_seed_is_reproducible(self):
        calls = []

        def factory(pbounds, seed):
            from bayes_opt import BayesianOptimization

            calls.append((pbounds, seed))
            return BayesianOptimization(f=None, pbounds=pbounds, random_state=seed, verbose=0)

        def run(seed):
            return self.opt.bayesian_search(
                {"x": (-2.0, 2.0, "float")},
                lambda p: -((p["x"] - 0.3) ** 2),
                n_trials=6,
                seed=seed,
                code_sha="code",
                dataset_hash="data",
                optimizer_factory=factory,
            )

        first = run(7)
        second = run(7)
        self.assertEqual(first["history"], second["history"])
        self.assertEqual(first["best_params"], second["best_params"])
        self.assertEqual(first["optimizer"], "bayes_opt.BayesianOptimization")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(seed == 7 for _pb, seed in calls))

    def test_int_params_checkpoint_resume_and_hash_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "checkpoint.json"
            evaluations = []

            def evaluate(params):
                evaluations.append(params.copy())
                return float(params["n"])

            first = self.opt.bayesian_search(
                {"n": (10, 30, "int")},
                evaluate,
                n_trials=3,
                seed=4,
                checkpoint_path=path,
                code_sha="code-a",
                dataset_hash="data-a",
            )
            self.assertTrue(all(isinstance(p["n"], int) for p in evaluations))
            self.assertEqual(first["n_trials"], 3)
            evaluations.clear()
            resumed = self.opt.bayesian_search(
                {"n": (10, 30, "int")},
                evaluate,
                n_trials=5,
                seed=4,
                checkpoint_path=path,
                code_sha="code-a",
                dataset_hash="data-a",
            )
            self.assertEqual(len(evaluations), 2)
            self.assertEqual(resumed["n_trials"], 5)
            evaluations.clear()
            changed = self.opt.bayesian_search(
                {"n": (10, 30, "int")},
                evaluate,
                n_trials=2,
                seed=4,
                checkpoint_path=path,
                code_sha="code-b",
                dataset_hash="data-a",
            )
            self.assertEqual(len(evaluations), 2, "代码变化不得复用旧 checkpoint")
            self.assertEqual(changed["code_sha"], "code-b")


class TestWalkForward(OptimizationTestCase):
    def _run(self, count=70, candidate_metrics=None, active_metrics=None, oco_metrics=None):
        rounds = [_round(self.mod, i) for i in range(count)]
        training = []
        candidate_metrics = candidate_metrics or {"net_return": 0.02, "calmar": 2.0, "max_dd": 0.1}
        active_metrics = active_metrics or {"net_return": 0.01, "calmar": 1.0, "max_dd": 0.2}
        oco_metrics = oco_metrics or {"net_return": 0.005, "calmar": 0.5, "max_dd": 0.2}

        def select(train, fold):
            training.append(([r.round_id for r in train], fold))
            return {"strength": 1.0 + fold}

        def evaluate(_params, oos):
            return dict(candidate_metrics, n=len(oos))

        report = self.opt.run_walk_forward(
            rounds,
            select,
            evaluate,
            lambda oos: dict(active_metrics, n=len(oos)),
            lambda oos: dict(oco_metrics, n=len(oos)),
            folds=4,
            min_samples=50,
        )
        return report, training

    def test_expanding_training_never_reads_oos_and_all_gates_pass(self):
        report, training = self._run()
        self.assertTrue(report["pass"], report)
        self.assertEqual(report["sample_count"], 70)
        self.assertEqual(report["folds"], 4)
        self.assertEqual([len(ids) for ids, _fold in training], [14, 28, 42, 56])
        for fold in report["history"]:
            self.assertLess(max(fold["train_closed_at"]), min(fold["oos_closed_at"]))
            self.assertEqual(fold["candidate"]["n"], 14)
        self.assertTrue(all(report["gate"].values()))

    def test_sample_shortage_and_unknown_context_fail_closed(self):
        report, _ = self._run(count=40)
        self.assertFalse(report["pass"])
        self.assertFalse(report["gate"]["sample_count"])
        rounds = [_round(self.mod, i, strategy="unknown") for i in range(70)]
        report = self.opt.run_walk_forward(
            rounds,
            lambda train, fold: {},
            lambda _p, oos: {"net_return": 1, "calmar": 2, "max_dd": 0},
            lambda oos: {"net_return": 0, "calmar": 0, "max_dd": 1},
            lambda oos: {"net_return": 0, "calmar": 0, "max_dd": 1},
        )
        self.assertFalse(report["pass"])
        self.assertEqual(report["error"], "unknown_context")

    def test_censored_rounds_do_not_count_toward_50(self):
        rounds = [_round(self.mod, i, censored=i >= 45) for i in range(70)]
        report = self.opt.run_walk_forward(
            rounds,
            lambda train, fold: {},
            lambda _p, oos: {"net_return": 1, "calmar": 2, "max_dd": 0},
            lambda oos: {"net_return": 0, "calmar": 0, "max_dd": 1},
            lambda oos: {"net_return": 0, "calmar": 0, "max_dd": 1},
        )
        self.assertEqual(report["sample_count"], 45)
        self.assertFalse(report["gate"]["sample_count"])
        self.assertFalse(report["pass"])

    def test_calmar_threshold_and_nonpositive_active_special_case(self):
        gate = self.opt.promotion_gates(
            {"net_return": 0.02, "calmar": 1.09, "max_dd": 0.1},
            {"net_return": 0.01, "calmar": 1.0, "max_dd": 0.2},
            {"net_return": 0.0, "calmar": 0.0, "max_dd": 0.2},
            [(True, True), (True, True), (True, True), (True, True)],
            sample_count=50,
        )
        self.assertFalse(gate["calmar_improved"])
        special = self.opt.promotion_gates(
            {"net_return": 0.02, "calmar": 1.0, "max_dd": 0.3},
            {"net_return": 0.01, "calmar": 0.0, "max_dd": 0.2},
            {"net_return": 0.0, "calmar": 0.0, "max_dd": 0.2},
            [(True, True)] * 4,
            sample_count=50,
        )
        self.assertFalse(special["calmar_improved"], "现役≤0 时必须收益与回撤双改善")
        special = self.opt.promotion_gates(
            {"net_return": 0.02, "calmar": 1.0, "max_dd": 0.1},
            {"net_return": 0.01, "calmar": 0.0, "max_dd": 0.2},
            {"net_return": 0.0, "calmar": 0.0, "max_dd": 0.2},
            [(True, True)] * 4,
            sample_count=50,
        )
        self.assertTrue(special["calmar_improved"])

    def test_at_least_three_of_four_folds_must_not_be_worse(self):
        args = (
            {"net_return": 0.02, "calmar": 2.0, "max_dd": 0.1},
            {"net_return": 0.01, "calmar": 1.0, "max_dd": 0.2},
            {"net_return": 0.0, "calmar": 0.0, "max_dd": 0.2},
        )
        self.assertFalse(
            self.opt.promotion_gates(
                *args, [(True, True), (True, True), (False, True), (False, True)], 50
            )["folds_not_worse"]
        )
        self.assertTrue(
            self.opt.promotion_gates(
                *args, [(True, True), (True, True), (True, True), (False, True)], 50
            )["folds_not_worse"]
        )


class TestCSCVPBO(OptimizationTestCase):
    def test_dominant_strategy_has_zero_pbo(self):
        matrix = [[3.0, 3.0, 3.0, 3.0], [1.0, 1.0, 1.0, 1.0]]
        self.assertEqual(self.opt.cscv_pbo(matrix), 0.0)

    def test_anti_correlated_is_best_oos_worst_is_full_overfit(self):
        # A 样本内最优但样本外最差，两个分块 → 每个组合都过拟合
        self.assertEqual(self.opt.cscv_pbo([[5.0, 1.0], [1.0, 5.0]]), 1.0)

    def test_pbo_in_unit_range(self):
        pbo = self.opt.cscv_pbo([[3, 3, 1, 1], [1, 1, 3, 3]])
        self.assertGreaterEqual(pbo, 0.0)
        self.assertLessEqual(pbo, 1.0)

    def test_odd_blocks_truncated_to_even(self):
        matrix = [[3, 3, 3, 3, 3], [1, 1, 1, 1, 1]]
        self.assertEqual(self.opt.cscv_pbo(matrix), 0.0)

    def test_requires_at_least_two_strategies(self):
        with self.assertRaises(ValueError):
            self.opt.cscv_pbo([[1.0, 2.0]])

    def test_rejects_odd_s_blocks(self):
        with self.assertRaises(ValueError):
            self.opt.cscv_pbo([[1, 2, 3, 4], [4, 3, 2, 1]], s_blocks=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
