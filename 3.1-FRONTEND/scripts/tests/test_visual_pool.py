from __future__ import annotations

import json
import math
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


def _create_db(db_path: Path):
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics (source TEXT NOT NULL, sub_category TEXT NOT NULL, "
        "metric_name TEXT NOT NULL, metric_value REAL, timestamp INTEGER NOT NULL, "
        "PRIMARY KEY (source, sub_category, metric_name, timestamp)) WITHOUT ROWID"
    )
    conn.commit()
    return conn


def _insert_series(conn, symbol: str, prices, start: date = date(2025, 1, 1)):
    for i, price in enumerate(prices):
        ts = int((start + timedelta(days=i)).strftime("%s"))
        conn.execute(
            "INSERT OR REPLACE INTO mm_metrics VALUES (?,?,?,?,?)",
            ("okx", symbol, "close_usd", float(price), ts),
        )


def _prices_from_returns(returns):
    prices = [100.0]
    for value in returns:
        prices.append(prices[-1] * math.exp(value))
    return prices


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

    def test_analysis_correlation_beta_and_clusters(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "pool.db"
            conn = _create_db(db)
            returns = [0.012 if i % 3 else -0.009 for i in range(199)]
            btc = _prices_from_returns(returns)
            eth = _prices_from_returns([2 * r for r in returns])
            sol = _prices_from_returns(
                [0.5 * r + 0.001 * math.sin(i) for i, r in enumerate(returns)]
            )
            _insert_series(conn, "BTC", btc)
            _insert_series(conn, "ETH", eth)
            _insert_series(conn, "SOL", sol)
            _insert_series(conn, "NEW", btc[:20])
            conn.commit()
            conn.close()

            registry = root / "token_registry.json"
            registry.write_text(
                json.dumps(
                    {
                        "tokens": [
                            {"symbol": s, "name": s, "category": "crypto", "enabled": True}
                            for s in ("BTC", "ETH", "SOL", "NEW")
                        ]
                    }
                ),
                encoding="utf-8",
            )

            payload = visual_pool.build_payload(str(db), str(registry))
            analysis = payload["analysis"]
            self.assertIsNotNone(analysis)
            self.assertEqual(analysis["schema"], "pool_analysis.v1")
            self.assertGreaterEqual(analysis["eligible"], 3)

            rows = analysis["rows"]
            self.assertAlmostEqual(rows["ETH"]["corr_btc"], 1.0, places=3)
            self.assertAlmostEqual(rows["ETH"]["beta_btc"], 2.0, places=3)
            self.assertGreater(rows["SOL"]["corr_btc"], 0.8)
            self.assertGreater(rows["SOL"]["beta_btc"], 0.3)
            self.assertLess(rows["SOL"]["beta_btc"], 0.7)
            self.assertIsNotNone(rows["BTC"]["cluster"])
            self.assertIsNotNone(rows["ETH"]["cluster"])

            self.assertEqual(rows["NEW"]["status"], "insufficient")
            self.assertIsNone(rows["NEW"]["corr_btc"])
            self.assertIsNone(rows["NEW"]["cluster"])

            self.assertEqual(len(analysis["clusters"]), analysis["k"])
            self.assertEqual(sorted(analysis["corr_matrix"]["symbols"]), ["BTC", "ETH", "SOL"])
            self.assertEqual(analysis["corr_matrix"]["matrix"][0][0], 1.0)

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
