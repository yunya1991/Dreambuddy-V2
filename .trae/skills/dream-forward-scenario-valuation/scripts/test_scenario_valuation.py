from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from scenario_valuation import ValidationError, calculate

EXAMPLE = Path(__file__).resolve().parents[1] / "assets" / "input.example.json"


class ScenarioValuationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def test_example_calculates_weighted_price_and_envelope(self) -> None:
        result = calculate(self.payload)
        scenarios = {item["name"]: item for item in result["scenarios"]}

        self.assertAlmostEqual(scenarios["bear"]["target_price"]["low"], 6000 / 110)
        self.assertAlmostEqual(scenarios["bear"]["target_price"]["high"], 10000 / 102)
        self.assertAlmostEqual(scenarios["base"]["target_price"]["mid"], 15000 / 105)
        expected_weighted = 0.3 * (8000 / 105) + 0.5 * (15000 / 105) + 0.2 * (25000 / 105)
        self.assertAlmostEqual(
            result["probability_weighted"]["target_price_mid"], expected_weighted
        )
        self.assertEqual(result["probability_status"], "uncalibrated")
        self.assertTrue(result["risk"]["not_sharpe"])
        self.assertTrue(any("subjective" in warning for warning in result["warnings"]))

    def test_probability_sum_must_equal_one(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["scenarios"][0]["probability"] = 0.4
        with self.assertRaisesRegex(ValidationError, "probabilities must sum to 1"):
            calculate(payload)

    def test_missing_probabilities_disable_expected_return(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["scenarios"][1]["probability"] = None
        result = calculate(payload)
        self.assertIsNone(result["probability_weighted"]["target_price_mid"])
        self.assertIsNone(result["probability_weighted"]["expected_price_return"])
        self.assertEqual(result["probability_status"], "missing")

    def test_positive_supply_and_price_are_required(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["scenarios"][0]["future_supply"]["mid"] = 0
        with self.assertRaisesRegex(ValidationError, "greater than zero"):
            calculate(payload)

        payload = copy.deepcopy(self.payload)
        payload["market_snapshot"]["price"] = -1
        with self.assertRaisesRegex(ValidationError, "greater than zero"):
            calculate(payload)

    def test_stated_target_price_must_match_formula(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["scenarios"][0]["target_price"] = {
            "low": 1,
            "mid": 2,
            "high": 3,
        }
        with self.assertRaisesRegex(ValidationError, "expected .* from market cap and supply"):
            calculate(payload)

    def test_registered_driver_requires_formula_and_inputs(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["scenarios"][1]["driver_chain_status"] = "registered_only"
        payload["scenarios"][1]["drivers"][0]["formula"] = None
        with self.assertRaisesRegex(ValidationError, "formula"):
            calculate(payload)

    def test_recomputed_driver_must_match_target_market_cap(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["scenarios"][1]["target_market_cap"]["mid"] = 15001
        with self.assertRaisesRegex(ValidationError, "formula implies"):
            calculate(payload)

    def test_unknown_formula_cannot_claim_recomputed(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["scenarios"][1]["drivers"][0]["formula_id"] = "arbitrary.v1"
        with self.assertRaisesRegex(ValidationError, "unsupported formula_id"):
            calculate(payload)

    def test_current_market_cap_must_match_price_and_supply(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["market_snapshot"]["market_cap"] = 999999
        with self.assertRaisesRegex(ValidationError, "does not match"):
            calculate(payload)

    def test_fdv_uses_independent_supply_and_market_cap(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["supply_basis"] = "fully_diluted"
        for scenario in payload["scenarios"]:
            scenario["supply_basis"] = "fully_diluted"
        with self.assertRaisesRegex(ValidationError, "fully_diluted_supply"):
            calculate(payload)

        payload["market_snapshot"]["fully_diluted_supply"] = 120
        with self.assertRaisesRegex(ValidationError, "fdv"):
            calculate(payload)

        payload["market_snapshot"]["fdv"] = 12000
        result = calculate(payload)
        self.assertEqual(result["supply_basis"], "fully_diluted")
        self.assertEqual(result["current_supply"], 120)
        self.assertEqual(result["current_market_cap"], 12000)

    def test_total_return_matches_signed_additive_attribution(self) -> None:
        payload = copy.deepcopy(self.payload)
        bear_price_return = 8000 / 105 / 100 - 1
        payload["scenarios"][0]["total_return"] = {
            "status": "complete",
            "basis": "signed_additive_return_attribution.v1",
            "expected_return": bear_price_return + 0.02,
            "components": {
                "staking_yield": 0.05,
                "issuance_dilution": -0.03,
                "transaction_costs": -0.001,
                "taxes": 0,
            },
        }
        with self.assertRaisesRegex(ValidationError, "does not match price return"):
            calculate(payload)

        payload["scenarios"][0]["total_return"]["expected_return"] = bear_price_return + 0.019
        payload["scenarios"][0]["total_return"]["coverage"] = {
            "supply_path_includes_issuance_and_unlocks": False,
            "non_overlap_basis": "Supply path and issuance component are distinct; no unlock dilution is counted twice.",
        }
        result = calculate(payload)
        self.assertAlmostEqual(
            result["scenarios"][0]["total_return"]["expected_return"],
            bear_price_return + 0.019,
        )

    def test_nonzero_issuance_requires_non_overlap_coverage(self) -> None:
        payload = copy.deepcopy(self.payload)
        bear_price_return = 8000 / 105 / 100 - 1
        components = {
            "staking_yield": 0,
            "issuance_dilution": -0.03,
            "transaction_costs": 0,
            "taxes": 0,
        }
        payload["scenarios"][0]["total_return"] = {
            "status": "complete",
            "basis": "signed_additive_return_attribution.v1",
            "expected_return": bear_price_return - 0.03,
            "components": components,
        }
        result = calculate(payload)
        self.assertIsNone(result["scenarios"][0]["total_return"])

        payload["scenarios"][0]["total_return"]["coverage"] = {
            "supply_path_includes_issuance_and_unlocks": False,
            "non_overlap_basis": "Supply path and issuance component are distinct; no unlock dilution is counted twice.",
        }
        result = calculate(payload)
        self.assertEqual(result["scenarios"][0]["total_return"]["status"], "complete")

    def test_invalid_interval_order_is_rejected(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["scenarios"][0]["target_market_cap"]["low"] = 9000
        with self.assertRaisesRegex(ValidationError, "low <= mid <= high"):
            calculate(payload)

    def test_missing_sources_and_review_are_warnings(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["sources"] = []
        payload["review_at"] = []
        result = calculate(payload)
        self.assertTrue(any("sources" in item for item in result["warnings"]))
        self.assertTrue(any("review_at" in item for item in result["warnings"]))

    def test_caller_cannot_inject_calibrated_status(self) -> None:
        for status in ("calibrated", "backtest_calibrated", "strict_calibrated"):
            with self.subTest(status=status):
                payload = copy.deepcopy(self.payload)
                payload["calibration"] = {
                    "sample_count": 30,
                    "status": status,
                    "audit": {
                        "status": status,
                        "calibration_status": status,
                        "strict_calibrated": True,
                    },
                }
                payload["audit"] = {"calibration_status": status}

                result = calculate(payload)

                self.assertEqual(result["probability_status"], "uncalibrated")
                self.assertEqual(
                    result["probability_weighted"]["calibration_status"],
                    "no_outcome_samples",
                )
                rendered = json.dumps(result)
                self.assertNotIn(f'"status": "{status}"', rendered)
                self.assertNotIn(f'"calibration_status": "{status}"', rendered)
                self.assertTrue(
                    any(
                        "caller-declared sample count 30" in warning
                        and "not independently verified" in warning
                        for warning in result["warnings"]
                    )
                )

    def test_invalid_calendar_dates_are_rejected(self) -> None:
        cases = (
            ("as_of", "2026-02-30"),
            ("target_date", "2027-02-30"),
            ("as_of", "20260218"),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                payload = copy.deepcopy(self.payload)
                payload[field] = value
                with self.assertRaisesRegex(
                    ValidationError, f"{field}:.*(valid ISO date|YYYY-MM-DD format)"
                ):
                    calculate(payload)

    def test_target_date_before_as_of_is_rejected(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["as_of"] = "2027-12-31"
        payload["target_date"] = "2027-12-30"
        with self.assertRaisesRegex(ValidationError, "target_date.*as_of"):
            calculate(payload)

    def test_target_date_equal_to_as_of_is_accepted(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["target_date"] = payload["as_of"]
        result = calculate(payload)
        self.assertEqual(result["target_date"], result["as_of"])

    def test_horizon_days_must_match_date_difference(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["as_of"] = "2026-01-01"
        payload["target_date"] = "2026-01-31"
        payload["horizon_days"] = 30
        result = calculate(payload)
        self.assertEqual(result["target_date"], "2026-01-31")

        payload["horizon_days"] = None
        calculate(payload)

        for invalid_horizon in (29, 31, -1, 1.5, True):
            with self.subTest(horizon_days=invalid_horizon):
                invalid = copy.deepcopy(payload)
                invalid["horizon_days"] = invalid_horizon
                with self.assertRaisesRegex(ValidationError, "horizon_days"):
                    calculate(invalid)


if __name__ == "__main__":
    unittest.main()
