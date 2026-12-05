"""Stage 0 研究脚本单测：弹性口径、趋势方向、指标与历史对齐。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import research_trend_consistency as rtc  # noqa: E402


class TestElasticity(unittest.TestCase):
    def test_elasticity_matches_production(self) -> None:
        self.assertEqual(rtc.compute_elasticity("long", "long"), 1.0)
        self.assertEqual(rtc.compute_elasticity("short", "short"), 1.0)
        self.assertEqual(rtc.compute_elasticity("long", "short"), -0.7)
        self.assertEqual(rtc.compute_elasticity("short", "long"), -0.7)
        self.assertEqual(rtc.compute_elasticity("neutral", "long"), 0.0)
        self.assertEqual(rtc.compute_elasticity("long", "neutral"), 0.0)

    def test_position_scale(self) -> None:
        self.assertAlmostEqual(rtc.position_scale(1.0), 1.30)
        self.assertAlmostEqual(rtc.position_scale(-0.7), 0.79)


class TestDirection(unittest.TestCase):
    def test_event_direction_from_matrix(self) -> None:
        self.assertEqual(rtc.event_direction_from_matrix(0.5), "long")
        self.assertEqual(rtc.event_direction_from_matrix(-1.0), "short")
        self.assertEqual(rtc.event_direction_from_matrix(0), "neutral")
        self.assertEqual(rtc.event_direction_from_matrix(None), "neutral")

    def test_slope_uses_first_and_last_of_last_20(self) -> None:
        self.assertEqual(rtc.trend_from_slope([1.0] * 19), "neutral")
        self.assertEqual(rtc.trend_from_slope(list(range(25))), "long")
        self.assertEqual(rtc.trend_from_slope(list(range(25, 0, -1))), "short")
        self.assertEqual(rtc.trend_from_slope([5.0] * 20), "neutral")
        # 只有最近 20 根参与：前 5 根下跌、后 20 根上涨 → long
        self.assertEqual(rtc.trend_from_slope(list(range(5, 0, -1)) + list(range(20))), "long")


class TestMetrics(unittest.TestCase):
    def test_pearson_and_spearman(self) -> None:
        self.assertAlmostEqual(rtc.pearson([1, 2, 3, 4], [1, 2, 3, 4]), 1.0)
        self.assertAlmostEqual(rtc.spearman([1, 2, 3, 4], [4, 3, 2, 1]), -1.0)
        self.assertIsNone(rtc.pearson([1, 1], [1, 2]))

    def test_evaluate_path_excludes_neutral_events(self) -> None:
        rows = [
            {"event_direction": "long", "trend_a_prime": "long", "forward_return": 0.02},
            {"event_direction": "short", "trend_a_prime": "short", "forward_return": -0.02},
            {"event_direction": "long", "trend_a_prime": "short", "forward_return": 0.01},
            {"event_direction": "neutral", "trend_a_prime": "long", "forward_return": 0.02},
        ]
        result = rtc.evaluate_path(rows, "trend_a_prime")
        self.assertEqual(result["n_used"], 3)
        self.assertEqual(result["n_neutral_event_excluded"], 1)
        self.assertGreater(result["ic_pearson"], 0.5)
        self.assertIn("+1.0", result["groups"])
        self.assertIn("-0.7", result["groups"])

    def test_attach_history_matches_ts_and_asset(self) -> None:
        rows = [
            {"ts": "2025-01-01T00:00:00+00:00", "asset_class": "fx"},
            {"ts": "2025-01-01T00:00:00+00:00", "asset_class": "energy"},
        ]
        history = [
            {
                "ts": "2025-01-01T00:00:00+00:00",
                "asset_class": "fx",
                "direction": "long",
            }
        ]
        out, coverage = rtc.attach_history(rows, history, "trend_a0")
        self.assertEqual(coverage["n_samples_matched"], 1)
        self.assertEqual(out[0]["trend_a0"], "long")
        self.assertEqual(out[1]["trend_a0"], "neutral")


if __name__ == "__main__":
    unittest.main()
