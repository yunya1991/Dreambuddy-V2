from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import visual_pool  # noqa: E402


def _seed(db_path: Path, rows):
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics (source TEXT NOT NULL, sub_category TEXT NOT NULL, "
        "metric_name TEXT NOT NULL, metric_value REAL, timestamp INTEGER NOT NULL, "
        "PRIMARY KEY (source, sub_category, metric_name, timestamp)) WITHOUT ROWID"
    )
    base = date(2025, 1, 1)
    for symbol, source, metric, n in rows:
        for i in range(n):
            ts = int((base + timedelta(days=i)).strftime("%s"))
            conn.execute(
                "INSERT OR REPLACE INTO mm_metrics VALUES (?,?,?,?,?)",
                (source, symbol, metric, 100.0 + i, ts),
            )
    conn.commit()
    conn.close()


class VisualPoolContractTest(unittest.TestCase):
    def test_coverage_status_and_pool_membership(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "pool.db"
            registry = root / "token_registry.json"
            registry.write_text(
                json.dumps(
                    {
                        "tokens": [
                            {
                                "symbol": "BTC",
                                "name": "Bitcoin",
                                "category": "crypto",
                                "enabled": True,
                            },
                            {"symbol": "BNB", "name": "BNB", "category": "crypto", "enabled": True},
                            {
                                "symbol": "NVDA",
                                "name": "NVIDIA",
                                "category": "stock",
                                "enabled": True,
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            _seed(db, [("BTC", "okx", "close_usd", 300), ("BNB", "okx", "close_usd", 100)])

            payload = visual_pool.build_payload(str(db), str(registry))

            self.assertTrue(payload["ok"])
            self.assertEqual(payload["summary"]["pool_total"], 3)
            self.assertEqual(payload["summary"]["pool_available"], 1)
            self.assertEqual(payload["summary"]["pool_partial"], 1)
            self.assertEqual(payload["summary"]["pool_missing"], 1)

            by_symbol = {row["symbol"]: row for row in payload["pool"]}
            self.assertEqual(by_symbol["BTC"]["status"], "available")
            self.assertEqual(by_symbol["BNB"]["status"], "partial")
            self.assertEqual(by_symbol["BNB"]["degraded_reason"], "history_lt_250")
            self.assertEqual(by_symbol["NVDA"]["status"], "missing")

            crypto = next(cls for cls in payload["classes"] if cls["id"] == "crypto")
            self.assertEqual(crypto["leader"], "BTC")
            self.assertTrue(
                any(row["symbol"] == "BNB" and row["in_pool"] for row in crypto["members"])
            )

    def test_cash_market_is_no_source(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "pool.db"
            db.touch()
            registry = root / "token_registry.json"
            registry.write_text('{"tokens": []}', encoding="utf-8")

            payload = visual_pool.build_payload(str(db), str(registry))
            cn = next(cls for cls in payload["classes"] if cls["id"] == "cn_equity")
            self.assertTrue(cn["members"])
            self.assertTrue(all(row["status"] == "no_source" for row in cn["members"]))


if __name__ == "__main__":
    unittest.main()
