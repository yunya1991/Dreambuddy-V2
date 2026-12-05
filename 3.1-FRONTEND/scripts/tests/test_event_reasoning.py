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


if __name__ == "__main__":
    unittest.main()
