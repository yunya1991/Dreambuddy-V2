#!/usr/bin/env python3
"""13 域离场参数优化脚本测试（SPEC AC-6 / Task 8）
=================================================
覆盖：
  - 各 regime 搜索空间定义（键 / 范围 / 整数标记）
  - 采样确定性（固定 seed + trial_index 可复现，range 内）
  - 离场参数评估（用 13 域 ExitEngine 逐 bar 模拟，数值输出且不崩）
  - 优化管线产出 result + checkpoint（TR-8.1）
  - checkpoint 中断续跑跳过已完成 trial（TR-8.2）
  - 结果不自动应用 / 不触达 param_center（TR-8.3）

不依赖 pandas / 11 域 / 54 域：通过注入合成 DataFrame（dict）与 klines_loader。
"""

import math
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

import optimize_exit_params as oep  # noqa: E402


def _synth_df(n=400):
    """上升趋势 + 周期回撤的合成 K 线（dict，模拟 DataFrame 列访问）。"""
    closes = []
    px = 100.0
    for i in range(n):
        px *= 1.0 + 0.002 + 0.01 * math.sin(i / 7.0)
        closes.append(px)
    highs = [c * 1.004 for c in closes]
    lows = [c * 0.996 for c in closes]
    return {"close": closes, "high": highs, "low": lows}


class TestSearchSpace(unittest.TestCase):
    def test_trend_space_bounds(self):
        sp = oep.search_space_for_regime("trend")
        self.assertIn("chandelier_N", sp)
        self.assertIn("chandelier_k", sp)
        self.assertIn("trailing_arm_pct", sp)
        lo, hi, kind = sp["chandelier_N"]
        self.assertEqual((lo, hi), (10, 30))
        self.assertEqual(kind, "int")
        lo, hi, kind = sp["chandelier_k"]
        self.assertEqual((lo, hi), (1.5, 4.0))
        self.assertEqual(kind, "float")
        # 决策 A：趋势期硬止损纳入搜索（放宽 4%~12%）
        self.assertIn("stop_loss_pct", sp)
        lo, hi, kind = sp["stop_loss_pct"]
        self.assertEqual((lo, hi), (0.04, 0.12))
        self.assertEqual(kind, "float")

    def test_chop_space_bounds(self):
        sp = oep.search_space_for_regime("chop")
        self.assertIn("trailing_pct", sp)
        self.assertIn("trailing_arm_pct", sp)
        lo, hi, _ = sp["trailing_pct"]
        self.assertEqual((lo, hi), (0.01, 0.03))
        lo, hi, _ = sp["trailing_arm_pct"]
        self.assertEqual((lo, hi), (0.01, 0.04))

    def test_unknown_regime_falls_back_to_chop(self):
        self.assertEqual(
            set(oep.search_space_for_regime("default")),
            set(oep.search_space_for_regime("chop")),
        )

    def test_sample_deterministic_and_in_range(self):
        a = oep.sample_params("trend", seed=1, trial_index=0)
        b = oep.sample_params("trend", seed=1, trial_index=0)
        self.assertEqual(a, b)
        self.assertIsInstance(a["chandelier_N"], int)
        self.assertGreaterEqual(a["chandelier_N"], 10)
        self.assertLessEqual(a["chandelier_N"], 30)
        self.assertGreaterEqual(a["chandelier_k"], 1.5)
        self.assertLessEqual(a["chandelier_k"], 4.0)

        distinct = {
            tuple(sorted(oep.sample_params("trend", seed=1, trial_index=i).items()))
            for i in range(12)
        }
        self.assertGreater(len(distinct), 5)  # 不同 trial 采样不同

    def test_sample_differs_by_seed(self):
        a = oep.sample_params("chop", seed=1, trial_index=0)
        b = oep.sample_params("chop", seed=2, trial_index=0)
        self.assertNotEqual(a, b)


class TestEvaluate(unittest.TestCase):
    def test_evaluate_returns_numeric_metrics(self):
        df = _synth_df(400)
        params = oep.sample_params("trend", seed=3, trial_index=0)
        res = oep.evaluate_exit_params(df, "trend", params)
        for key in ("calmar", "trend_pnl", "n_trades"):
            self.assertIn(key, res)
            self.assertIsInstance(res[key], (int, float))
        self.assertGreaterEqual(res["n_trades"], 1)

    def test_evaluate_chop_runs(self):
        df = _synth_df(300)
        params = oep.sample_params("chop", seed=4, trial_index=1)
        res = oep.evaluate_exit_params(df, "chop", params)
        self.assertGreaterEqual(res["n_trades"], 1)

    def test_evaluate_short_series_no_crash(self):
        res = oep.evaluate_exit_params(
            {"close": [100.0]},
            "trend",
            {"chandelier_N": 10, "chandelier_k": 2.0, "trailing_arm_pct": 0.02},
        )
        self.assertEqual(res["n_trades"], 0)
        self.assertEqual(res["trend_pnl"], 0.0)

    def test_evaluate_none_df_no_crash(self):
        res = oep.evaluate_exit_params(
            None, "chop", {"trailing_pct": 0.02, "trailing_arm_pct": 0.02}
        )
        self.assertEqual(res["n_trades"], 0)


class TestRunOptimization(unittest.TestCase):
    def test_writes_result_and_checkpoint(self):
        with tempfile.TemporaryDirectory() as td:
            ckpt = Path(td) / "ck.json"
            out = Path(td) / "res.json"
            df = _synth_df(300)
            res = oep.run_optimization(
                "BTC",
                "trend",
                n_trials=4,
                seed=11,
                checkpoint_path=ckpt,
                out_path=out,
                df=df,
            )
            self.assertTrue(out.exists())
            self.assertTrue(ckpt.exists())
            self.assertEqual(res["n_trials"], 4)
            self.assertEqual(len(res["history"]), 4)
            self.assertIn("best_params", res)
            self.assertIsInstance(res["best_params"], dict)
            # TR-8.3：结果不自动应用
            self.assertFalse(res["applied"])

    def test_resume_skips_completed_trials(self):
        with tempfile.TemporaryDirectory() as td:
            ckpt = Path(td) / "ck.json"
            out = Path(td) / "res.json"
            df = _synth_df(300)

            calls = {"n": 0}
            orig = oep.evaluate_exit_params

            def counting(df_, regime, params, **kw):
                calls["n"] += 1
                return orig(df_, regime, params, **kw)

            oep.evaluate_exit_params = counting
            try:
                r1 = oep.run_optimization(
                    "BTC",
                    "trend",
                    n_trials=5,
                    seed=7,
                    checkpoint_path=ckpt,
                    out_path=out,
                    df=df,
                )
                self.assertEqual(calls["n"], 5)
                self.assertEqual(len(r1["history"]), 5)

                calls["n"] = 0
                r2 = oep.run_optimization(
                    "BTC",
                    "trend",
                    n_trials=8,
                    seed=7,
                    checkpoint_path=ckpt,
                    out_path=out,
                    df=df,
                )
                self.assertEqual(calls["n"], 3)  # 仅新增 3 个 trial
                self.assertEqual(len(r2["history"]), 8)
                self.assertEqual(r2["n_trials"], 8)
            finally:
                oep.evaluate_exit_params = orig

    def test_seed_mismatch_starts_fresh(self):
        with tempfile.TemporaryDirectory() as td:
            ckpt = Path(td) / "ck.json"
            out = Path(td) / "res.json"
            df = _synth_df(200)
            oep.run_optimization(
                "ETH", "chop", n_trials=3, seed=1, checkpoint_path=ckpt, out_path=out, df=df
            )
            # 换 seed → 不续用旧 checkpoint，重跑 3 个
            r = oep.run_optimization(
                "ETH", "chop", n_trials=3, seed=2, checkpoint_path=ckpt, out_path=out, df=df
            )
            self.assertEqual(len(r["history"]), 3)
            self.assertEqual(r["seed"], 2)

    def test_no_data_writes_error_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            ckpt = Path(td) / "ck.json"
            out = Path(td) / "res.json"

            def empty_loader(symbol, timeframe="1H"):
                return None

            res = oep.run_optimization(
                "BTC",
                "trend",
                n_trials=3,
                seed=1,
                checkpoint_path=ckpt,
                out_path=out,
                klines_loader=empty_loader,
            )
            self.assertEqual(res["n_trials"], 0)
            self.assertIn("error", res)
            self.assertTrue(out.exists())


class TestNoParamCenterSideEffect(unittest.TestCase):
    def test_module_does_not_touch_param_center(self):
        # 优化器不得 import / 写入 param_center 生效配置
        self.assertFalse(hasattr(oep, "param_center"))
        self.assertFalse(hasattr(oep, "get_sltp_params"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
