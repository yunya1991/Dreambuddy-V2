"""event reasoning 看板后端测试：G-15 影子平仓透出。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fundamental_snapshot  # noqa: E402


class EventReasoningShadowTest(unittest.TestCase):
    def test_shadow_closes_included_and_marked(self):
        with tempfile.TemporaryDirectory() as td:
            shadow = Path(td) / "event_gate_close_shadow.jsonl"
            shadow.write_text(
                json.dumps(
                    {
                        "ts": "2026-11-30T10:00:00+00:00",
                        "shadow": True,
                        "symbol": "BTC-USDT-SWAP",
                        "pos_side": "short",
                        "qty": 3.0,
                        "entry_px": 100.0,
                        "veto_strength": 0.82,
                        "elapsed_h": 6.0,
                        "would_be_pnl": 0.012,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.object(
                fundamental_snapshot, "_resolve_29_runtime_dir", return_value=td
            ):
                out = fundamental_snapshot._build_event_reasoning("t")

        self.assertEqual(out["meta"]["shadow_count"], 1)
        row = out["shadow_closes"][0]
        self.assertTrue(row["shadow"])
        self.assertEqual(row["symbol"], "BTC-USDT-SWAP")
        self.assertEqual(row["elapsed_h"], 6.0)
        self.assertEqual(row["would_be_pnl"], 0.012)

    def test_missing_shadow_file_is_empty(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(
                fundamental_snapshot, "_resolve_29_runtime_dir", return_value=td
            ):
                out = fundamental_snapshot._build_event_reasoning("t")
        self.assertEqual(out["shadow_closes"], [])
        self.assertEqual(out["meta"]["shadow_count"], 0)

    def test_arbiter_asset_impacts_exposed(self):
        with tempfile.TemporaryDirectory() as td:
            state = {
                "schema_version": "1.4",
                "updated_at": "2026-12-05T10:00:00+00:00",
                "state": "active",
                "mode": "live",
                "open_block": {
                    "mode": "by_bucket",
                    "by_bucket": {"crypto_l1l2": {"mode": "both", "decision_id": "d1"}},
                },
                "components": {
                    "macro": {
                        "available": True,
                        "event_type": "cpi",
                        "phase": "pre_event",
                        "direction": "short",
                        "strength": 0.8,
                        "confidence": 0.7,
                        "open_block": "long",
                        "chain_trace": [],
                    },
                    "arbiter": {
                        "mode": "live",
                        "version": "v0.2",
                        "applied": True,
                        "killed": False,
                        "reason": "",
                        "asset_impacts": [
                            {
                                "bucket": "crypto_l1l2",
                                "direction": "short",
                                "sensitivity": 1.0,
                                "block_side": "long",
                                "blockable": True,
                                "event_class": "A_calendar",
                                "tier": "tier1",
                            }
                        ],
                    },
                },
                "targets": [],
            }
            (Path(td) / "event_veto_state.json").write_text(json.dumps(state), encoding="utf-8")
            with mock.patch.object(
                fundamental_snapshot, "_resolve_29_runtime_dir", return_value=td
            ):
                out = fundamental_snapshot._build_event_reasoning("t")

        current = out["current"]
        self.assertTrue(current["arbiter"]["applied"])
        self.assertEqual(current["asset_impacts"][0]["bucket"], "crypto_l1l2")
        self.assertEqual(current["open_block_global"]["mode"], "by_bucket")


class EventReasoningM1Test(unittest.TestCase):
    """SPEC-29 M1 影子预测只读展示：current.m1 白名单透传（不改准入）。"""

    def _run(self, components: dict) -> dict:
        with tempfile.TemporaryDirectory() as td:
            state = {
                "schema_version": "1.5",
                "updated_at": "2026-12-23T10:00:00+00:00",
                "state": "active",
                "mode": "shadow",
                "components": components,
                "targets": {},
            }
            (Path(td) / "event_veto_state.json").write_text(json.dumps(state), encoding="utf-8")
            with mock.patch.object(
                fundamental_snapshot, "_resolve_29_runtime_dir", return_value=td
            ):
                return fundamental_snapshot._build_event_reasoning("t")

    def test_m1_passthrough_whitelist(self):
        out = self._run(
            {
                "macro": {"available": True, "chain_trace": []},
                "m1": {
                    "available": True,
                    "reason": "ok",
                    "model_dir": "/srv/models",
                    "label_horizon": "24h",
                    "manifest_hash": "abc123",
                    "shadow_allowed": False,
                    "live_allowed": False,
                    "calibrated": True,
                    "as_of": "2026-12-23T10:00:00+00:00",
                    "coverage": 0.9123,
                    "missing_price_buckets": ["us_etf"],
                    "probabilities": {
                        "crypto_l1l2": {
                            "p_up": 0.724,
                            "coverage": 0.95,
                            "missing": ["mv_funding_z", "vol20"],
                        }
                    },
                    "shadow_veto": {"crypto_l1l2": {"intent": "block_long"}},
                    "snapshot": {"used": True},
                },
            }
        )
        m1 = out["current"]["m1"]
        self.assertTrue(m1["available"])
        self.assertEqual(m1["label_horizon"], "24h")
        self.assertEqual(m1["manifest_hash"], "abc123")
        self.assertFalse(m1["shadow_allowed"])
        self.assertFalse(m1["live_allowed"])
        self.assertTrue(m1["calibrated"])
        self.assertEqual(m1["coverage"], 0.9123)
        self.assertEqual(m1["missing_price_buckets"], ["us_etf"])
        self.assertEqual(m1["probabilities"]["crypto_l1l2"]["p_up"], 0.724)
        self.assertEqual(len(m1["probabilities"]["crypto_l1l2"]["missing"]), 2)
        # 非白名单字段不外泄
        self.assertNotIn("shadow_veto", m1)
        self.assertNotIn("snapshot", m1)

    def test_missing_m1_is_none(self):
        out = self._run({"macro": {"available": True, "chain_trace": []}})
        self.assertIsNone(out["current"]["m1"])

    def test_empty_probabilities_kept_as_empty_dict(self):
        out = self._run({"m1": {"available": True, "reason": "ok", "probabilities": {}}})
        m1 = out["current"]["m1"]
        self.assertEqual(m1["probabilities"], {})
        # gate 无受影响桶时早退不写 coverage
        self.assertIsNone(m1["coverage"])

    def test_bucket_missing_fields_degrade(self):
        out = self._run({"m1": {"available": True, "probabilities": {"fx": {"p_up": 0.5}}}})
        bucket = out["current"]["m1"]["probabilities"]["fx"]
        self.assertEqual(bucket["p_up"], 0.5)
        self.assertIsNone(bucket["coverage"])
        self.assertEqual(bucket["missing"], [])

    def test_gate_fields_not_changed(self):
        """只读展示不得改动 VetoState 其他字段与 meta 质量判定。"""
        out = self._run(
            {"macro": {"available": True, "chain_trace": []}, "m1": {"available": True}}
        )
        self.assertEqual(out["current"]["state"], "active")
        self.assertEqual(out["meta"]["data_quality"], "good")


if __name__ == "__main__":
    unittest.main()
