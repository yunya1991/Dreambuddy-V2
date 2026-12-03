#!/usr/bin/env python3
"""影子模式 runner 测试：只读账本、输出审计、状态持久化"""

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "scripts"))

import exit_shadow_runner as sr  # noqa: E402


def _make_db(path: Path, positions, fills):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE positions (inst_id TEXT, pos_side TEXT, qty REAL, avg_entry REAL,"
        "entry_known INTEGER, opened_at TEXT, source TEXT, status TEXT)"
    )
    con.execute("CREATE TABLE fills (inst_id TEXT, pos_side TEXT, px REAL, ts TEXT)")
    for p in positions:
        con.execute("INSERT INTO positions VALUES (?,?,?,?,?,?,?,?)", p)
    for f in fills:
        con.execute("INSERT INTO fills VALUES (?,?,?,?)", f)
    con.commit()
    con.close()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestShadowRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "ledger.db"
        self.state = self.tmp / "state.json"
        self.audit = self.tmp / "shadow.jsonl"
        _make_db(
            self.db,
            positions=[
                ("BTC-USDT-SWAP", "long", 1.0, 100.0, 1, "2026-11-30T00:00:00Z", "50-nn", "open")
            ],
            fills=[("BTC-USDT-SWAP", "long", 106.0, "2026-12-01T00:00:00Z")],
        )

    def test_generates_audit_and_never_writes_ledger(self):
        before = _sha(self.db)
        s = sr.run_once(self.db, self.state, self.audit, sr.DEFAULT_EXIT_CONFIG)
        self.assertEqual(s["positions"], 1)
        self.assertGreaterEqual(len(s["decisions"]), 1)
        rec = s["decisions"][0]
        self.assertTrue(rec["shadow"])
        self.assertFalse(rec["executed"])
        self.assertAlmostEqual(rec["pnl_pct"], 0.06, places=4)
        self.assertAlmostEqual(rec["mfe_pnl_pct"], 0.06, places=4)
        self.assertAlmostEqual(rec["trailing_stop_price"], 103.35, places=4)
        self.assertEqual(rec["atr_pct"], 0.02)
        self.assertEqual(rec["atr_source"], "default_constant_2pct")
        self.assertEqual(rec["window_period"], "60s_service_tick")
        self.assertIn("net_pnl_after_fee", rec)
        self.assertIsNone(rec["net_pnl_after_fee"])
        # 账本必须零写入
        self.assertEqual(before, _sha(self.db))
        self.assertEqual(len(self.audit.read_text().strip().splitlines()), 1)

    def test_state_persists_mfe(self):
        sr.run_once(self.db, self.state, self.audit, sr.DEFAULT_EXIT_CONFIG)
        st = json.loads(self.state.read_text())
        key = "BTC-USDT-SWAP|long"
        self.assertIn(key, st["positions"])
        self.assertAlmostEqual(st["positions"][key]["mfe_pnl_pct"], 0.06, places=4)

    def test_empty_positions(self):
        self.db.unlink()
        _make_db(self.db, positions=[], fills=[])
        s = sr.run_once(self.db, self.state, self.audit, sr.DEFAULT_EXIT_CONFIG)
        self.assertEqual(s["positions"], 0)
        self.assertEqual(s["decisions"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
