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
            spy = _prices_from_returns([0.8 * r for r in returns])
            nvda = _prices_from_returns(returns)
            aapl = _prices_from_returns([2 * r for r in returns])
            for symbol, prices in (
                ("BTC", btc),
                ("ETH", eth),
                ("SOL", sol),
                ("NVDA", nvda),
                ("SPY", spy),
                ("AAPL", aapl),
            ):
                _insert_series(conn, symbol, prices)
            _insert_series(conn, "BNB", btc[:20])
            conn.commit()
            conn.close()

            registry = root / "token_registry.json"
            registry.write_text(
                json.dumps(
                    {
                        "tokens": [
                            {"symbol": s, "name": s, "category": "crypto", "enabled": True}
                            for s in ("BTC", "ETH", "SOL", "BNB")
                        ]
                    }
                ),
                encoding="utf-8",
            )

            payload = visual_pool.build_payload(str(db), str(registry))
            analysis = payload["analysis"]
            self.assertIsNotNone(analysis)
            self.assertEqual(analysis["schema"], "pool_analysis.v2")
            self.assertEqual(analysis["windows"], [60, 120, 250])
            self.assertEqual(analysis["default_window"], 120)

            crypto = next(item for item in analysis["intra_class"] if item["class_id"] == "crypto")
            self.assertEqual(crypto["leader"], "BTC")
            self.assertIsNone(crypto["market_anchor"])
            rows = crypto["rows"]
            self.assertAlmostEqual(rows["ETH"]["corr"], 1.0, places=3)
            self.assertAlmostEqual(rows["ETH"]["beta"], 2.0, places=3)
            self.assertGreater(rows["SOL"]["corr"], 0.8)
            self.assertGreater(rows["SOL"]["beta"], 0.3)
            self.assertLess(rows["SOL"]["beta"], 0.7)
            self.assertIsNotNone(rows["BTC"]["cluster"])
            self.assertIsNotNone(rows["ETH"]["cluster"])
            self.assertIn("best_lag", rows["ETH"])
            self.assertIn("t_arrive", rows["ETH"])

            self.assertEqual(rows["BNB"]["status"], "insufficient")
            self.assertIsNone(rows["BNB"]["corr"])
            self.assertIsNone(rows["BNB"]["cluster"])

            self.assertGreaterEqual(crypto["stability"]["k"], 2)
            matrix = crypto["corr_matrix"]["120"]
            self.assertEqual(sorted(matrix["symbols"]), ["BNB", "BTC", "ETH", "SOL"])
            self.assertEqual(matrix["matrix"][0][0], 1.0)

            cross = analysis["cross_leader"]
            self.assertEqual(cross["anchors"], ["BTC", "XAU", "CL", "US500", "JP225", "TLT"])
            self.assertEqual(cross["rows"]["BTC"]["status"], "ok")
            self.assertEqual(cross["rows"]["XAU"]["status"], "insufficient")
            self.assertEqual(cross["lag_matrix"]["120"]["symbols"], cross["anchors"])
            # Beta / 下跌相关与 corr_matrix 同口径按窗口分桶（前端按 window 读取）
            self.assertIn("120", cross["beta_matrix"])
            self.assertEqual(cross["beta_matrix"]["120"]["symbols"], cross["anchors"])
            self.assertEqual(cross["down_corr_matrix"]["120"]["symbols"], cross["anchors"])
            # P3：PC1 解释方差 / 跨窗口一致性 / 滚动相关 / Granger 占位
            self.assertIsNotNone(crypto["pc1_explained"])
            self.assertIn("60_vs_120", crypto["stability_windows"])
            self.assertEqual(cross["rolling_corr"]["window"], 60)
            self.assertIn("granger", cross)
            self.assertIsInstance(cross["granger"]["pairs"], dict)

            us_stock = next(
                item for item in analysis["intra_class"] if item["class_id"] == "us_stock"
            )
            self.assertEqual(us_stock["market_anchor"], "SPY")
            self.assertAlmostEqual(us_stock["rows"]["AAPL"]["corr_market"], 1.0, places=3)
            self.assertAlmostEqual(us_stock["rows"]["NVDA"]["beta_market"], 1.25, places=3)

    def test_tlt_prefers_etf_price_over_rates_proxy(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "pool.db"
            conn = _create_db(db)
            _insert_series(conn, "TLT", [100.0 + i * 0.1 for i in range(300)])
            conn.commit()
            conn.close()
            registry = root / "token_registry.json"
            registry.write_text('{"tokens": []}', encoding="utf-8")

            payload = visual_pool.build_payload(str(db), str(registry))
            rates = next(cls for cls in payload["classes"] if cls["id"] == "rates_credit")
            tlt = next(row for row in rates["members"] if row["symbol"] == "TLT")
            self.assertEqual(tlt["series_id"], "TLT::close_usd")
            self.assertEqual(tlt["label"], "美债ETF")
            self.assertFalse(tlt["proxy"])
            self.assertEqual(tlt["status"], "available")

    def test_tlt_falls_back_to_rates_when_price_missing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "pool.db"
            conn = _create_db(db)
            conn.executemany(
                "INSERT OR REPLACE INTO mm_metrics VALUES (?,?,?,?,?)",
                [
                    (
                        "fred",
                        "DGS10",
                        "value",
                        4.2,
                        int((date(2025, 1, 1) + timedelta(days=i)).strftime("%s")),
                    )
                    for i in range(300)
                ],
            )
            conn.commit()
            conn.close()
            registry = root / "token_registry.json"
            registry.write_text('{"tokens": []}', encoding="utf-8")

            payload = visual_pool.build_payload(str(db), str(registry))
            rates = next(cls for cls in payload["classes"] if cls["id"] == "rates_credit")
            tlt = next(row for row in rates["members"] if row["symbol"] == "TLT")
            self.assertEqual(tlt["series_id"], "DGS10::value")
            self.assertTrue(tlt["proxy"])

    def test_pool_only_member_enters_intra_analysis(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "pool.db"
            conn = _create_db(db)
            returns = [0.01 if i % 2 else -0.008 for i in range(199)]
            _insert_series(conn, "BTC", _prices_from_returns(returns))
            _insert_series(conn, "ETH", _prices_from_returns([2 * r for r in returns]))
            _insert_series(conn, "ZEC", _prices_from_returns([1.5 * r for r in returns]))
            conn.commit()
            conn.close()
            registry = root / "token_registry.json"
            registry.write_text(
                json.dumps(
                    {
                        "tokens": [
                            {"symbol": "BTC", "name": "BTC", "category": "crypto", "enabled": True},
                            {"symbol": "ZEC", "name": "ZEC", "category": "crypto", "enabled": True},
                        ]
                    }
                ),
                encoding="utf-8",
            )

            payload = visual_pool.build_payload(str(db), str(registry))
            crypto = next(
                item for item in payload["analysis"]["intra_class"] if item["class_id"] == "crypto"
            )
            self.assertIn("ZEC", crypto["members"])
            self.assertEqual(crypto["rows"]["ZEC"]["status"], "ok")
            self.assertGreater(crypto["rows"]["ZEC"]["corr"], 0.5)

    def test_stale_symbols_are_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "pool.db"
            conn = _create_db(db)
            _insert_series(conn, "BTC", [100.0 + i for i in range(300)])
            _insert_series(conn, "ETH", [100.0 + i for i in range(120)])
            conn.commit()
            conn.close()
            registry = root / "token_registry.json"
            registry.write_text(
                json.dumps(
                    {
                        "tokens": [
                            {"symbol": s, "name": s, "category": "crypto", "enabled": True}
                            for s in ("BTC", "ETH")
                        ]
                    }
                ),
                encoding="utf-8",
            )

            payload = visual_pool.build_payload(str(db), str(registry))
            by_symbol = {row["symbol"]: row for row in payload["pool"]}
            self.assertFalse(by_symbol["BTC"]["stale"])
            self.assertTrue(by_symbol["ETH"]["stale"])
            self.assertGreater(by_symbol["ETH"]["age_days"], 5)
            self.assertEqual(payload["summary"]["stale_total"], 1)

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
            cash = {"CSI300", "STAR50", "CHINEXT", "000300.SS", "000688.SS", "399006.SZ"}
            # A 股指数 = cash_market（no_source）；OKX 代币化中国科技 = 0 行（missing）
            for row in cn["members"]:
                expected = "no_source" if row["symbol"] in cash else "missing"
                self.assertEqual(row["status"], expected, row["symbol"])


if __name__ == "__main__":
    unittest.main()
