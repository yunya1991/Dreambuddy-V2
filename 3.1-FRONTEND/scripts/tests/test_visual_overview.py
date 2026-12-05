from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import visual_overview  # noqa: E402


def envelope(capability: str, block: dict | None = None) -> dict:
    return {"ok": True, "data": {"capabilities": {capability: block or {}}}}


class VisualOverviewContractTest(unittest.TestCase):
    def test_panel_metrics_are_nested_under_base_metrics(self):
        series = {"BTC": [100.0, 101.0, 102.0]}
        dates = ["2026-12-01", "2026-12-02", "2026-12-03"]
        raw = {"BTC": dict(zip(dates, series["BTC"], strict=True))}
        blocks = {
            "D-E15": {
                "ema": {"EMA20": 101.0},
                "ema_order": "bullish",
                "slope_table": [{"window": 20, "slope": 0.12}],
                "kalman": {"level": 101.0, "slope": 0.1},
            },
            "D-E10": {"mdd": 0.2, "current_drawdown": 0.03},
            "D-A04": {"percentile": 66.0, "lookback": 250, "sample_n": 250},
            "D-A06": {"volatility": 0.4, "window": 20, "sample_n": 20},
        }

        def run(capability: str, **_kwargs):
            return envelope(capability, blocks.get(capability))

        artifacts = ModuleType("l1agg.persistence.artifacts")
        artifacts.persist_visuals = lambda *_args, **_kwargs: {"enabled": False}
        l1agg = ModuleType("l1agg")
        l1agg.__path__ = []
        persistence = ModuleType("l1agg.persistence")
        persistence.__path__ = []
        persistence.artifacts = artifacts
        l1agg.persistence = persistence
        fake_modules = {
            "l1agg": l1agg,
            "l1agg.persistence": persistence,
            "l1agg.persistence.artifacts": artifacts,
        }

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "empty.db"
            db_path.touch()
            output = io.StringIO()
            with (
                mock.patch.object(visual_overview, "DB_PATH", str(db_path)),
                mock.patch.object(
                    visual_overview, "_parse_args", return_value=(["BTC"], "BTC", 120, 0)
                ),
                mock.patch.object(
                    visual_overview,
                    "_load_series",
                    return_value=(series, dates, dates[-1], [], raw),
                ),
                mock.patch.object(visual_overview, "_run", side_effect=run),
                mock.patch.object(
                    visual_overview,
                    "_run_crowding",
                    return_value=envelope("D-A14", {"score": 0.5, "percentile": 0.7}),
                ),
                mock.patch.object(visual_overview, "_collect"),
                mock.patch.object(visual_overview, "_load_l0_flow_series", return_value={}),
                mock.patch.object(visual_overview, "_build_visuals", return_value=[]),
                mock.patch.object(
                    visual_overview, "_extra_panels", return_value=([], {"rows": []})
                ),
                mock.patch.object(visual_overview, "_recommend", return_value=[]),
                mock.patch.dict(sys.modules, fake_modules),
                redirect_stdout(output),
            ):
                visual_overview.main()

        payload = json.loads(output.getvalue())
        self.assertNotIn("panel_metrics", payload)
        panel = payload["base_metrics"]["panel_metrics"]
        self.assertEqual(panel["trend"]["slope_table"][0]["slope"], 0.12)
        self.assertEqual(panel["volatility"]["annualized"], 0.4)
        self.assertEqual(panel["drawdown"]["mdd"], 0.2)
        self.assertEqual(panel["crowding"]["percentile"], 0.7)


if __name__ == "__main__":
    unittest.main()
