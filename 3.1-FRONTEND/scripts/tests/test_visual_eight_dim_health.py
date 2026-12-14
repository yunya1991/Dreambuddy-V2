from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "visual_eight_dim_health.py"
SPEC = importlib.util.spec_from_file_location("visual_eight_dim_health_under_test", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
visual_health = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(visual_health)

from dreambuddy_evolution.feature_layer import health_matrix as HM  # noqa: E402
from dreambuddy_evolution.feature_layer import macro_current as MC  # noqa: E402


class VisualEightDimHealthCurrentTest(unittest.TestCase):
    def test_c4_current_assessment_uses_payload_as_of_without_full_projection(self):
        assessment = {
            "direction": -1,
            "strength": 0.804,
            "direction_label": "加息预期偏空",
            "basis": "current_policy_probability",
            "calibrated": False,
        }
        payload = {
            "as_of": 1797000000,
            "factors": [
                {"dimension": "C4", "factor": "fed_hike_prob"},
                {"dimension": "C1", "factor": "funding_rate"},
            ],
        }
        with (
            mock.patch.object(HM, "build_eight_dim_health_matrix", return_value=payload),
            mock.patch.object(
                MC, "load_current_assessment", return_value=assessment
            ) as load_current,
        ):
            out = visual_health._build("/tmp/panel.db", None)

        self.assertIs(out["factors"][0]["current_assessment"], assessment)
        self.assertNotIn("current_assessment", out["factors"][1])
        load_current.assert_called_once_with(
            "/tmp/panel.db",
            "fed_hike_prob",
            as_of=1797000000,
            display_mode=True,
        )

    def test_c4_assessment_failure_is_fail_open_per_factor(self):
        payload = {
            "as_of": 1797000000,
            "factors": [{"dimension": "C4", "factor": "cpi_z_momentum"}],
        }
        with (
            mock.patch.object(HM, "build_eight_dim_health_matrix", return_value=payload),
            mock.patch.object(
                MC, "load_current_assessment", side_effect=RuntimeError("read failed")
            ),
        ):
            out = visual_health._build("/tmp/panel.db", 1797000000)

        self.assertIsNone(out["factors"][0]["current_assessment"])


if __name__ == "__main__":
    unittest.main()
