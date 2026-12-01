#!/usr/bin/env python3
"""exit_loop_feeder 编排契约：train 门禁拒绝、promote/review 空状态 no-op。"""

import importlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

from core.exit_replay import LedgerRound  # noqa: E402
from core.exit_snapshots import SnapshotStore, context_key  # noqa: E402


def _feeder():
    return importlib.import_module("exit_loop_feeder")


BASE = {
    "max_loss_stop": {"max_loss_margin_pct": 0.5},
    "max_hold_time": {"max_hold_sec": 30 * 86400},
    "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.04},
    "take_profit_barrier": {"tp_method": "pct", "take_profit_pct": 0.06, "tp_reduce_frac": 0.5},
    "time_barrier": {"time_barrier_sec": 86400, "time_barrier_min_profit_pct": 0.01},
    "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.025},
}


def _rounds(n: int = 12) -> list:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        LedgerRound(
            round_id=f"r{i}",
            strategy_id="50-nn",
            symbol="BNB-USDT-SWAP",
            side="short",
            exit_regime="default",
            entry_price=100.0,
            quantity=1.0,
            opened_at=(start + timedelta(hours=i)).isoformat().replace("+00:00", "Z"),
            closed_at=(start + timedelta(hours=i + 1)).isoformat().replace("+00:00", "Z"),
            actual_net_return=0.01,
        )
        for i in range(n)
    ]


def _fake_market(symbol: str, timeframe: str):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    ts = [(start + timedelta(hours=i)).isoformat().replace("+00:00", "Z") for i in range(48)]
    return {
        "timestamp": ts,
        "close": [100.0 + i * 0.1 for i in range(48)],
        "high": [101.0 + i * 0.1 for i in range(48)],
        "low": [99.0 + i * 0.1 for i in range(48)],
    }


class FeederTestCase(unittest.TestCase):
    def setUp(self):
        self.mod = _feeder()
        self.assertIsNotNone(self.mod, "缺少 scripts/exit_loop_feeder.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base_path = self.root / "base.json"
        self.base_path.write_text(json.dumps(BASE), encoding="utf-8")
        self.store_root = self.root / "store"
        self.regime_path = self.root / "regime.json"
        self.regime_path.write_text("{}", encoding="utf-8")
        self.ledger_path = self.root / "position_ledger.db"
        # 保留原始函数以便恢复
        self._orig_load = self.mod.load_rounds
        self._orig_loader = self.mod.P._default_klines_loader

    def tearDown(self):
        self.mod.load_rounds = self._orig_load
        self.mod.P._default_klines_loader = self._orig_loader
        self.tmp.cleanup()

    def _run(self, mode: str) -> int:
        return self.mod.main(
            [
                mode,
                "--base-config",
                str(self.base_path),
                "--store-root",
                str(self.store_root),
                "--regime-history",
                str(self.regime_path),
                "--ledger-db",
                str(self.ledger_path),
                "--trials",
                "3",
            ]
        )

    def test_train_rejects_when_samples_below_gate_and_writes_no_candidate(self):
        rounds = _rounds(12)
        self.mod.load_rounds = lambda *_a, **_k: rounds
        self.mod.P._default_klines_loader = _fake_market

        rc = self._run("train")
        self.assertEqual(rc, 0)

        summary = json.loads(
            (self.store_root / "last_train_summary.json").read_text(encoding="utf-8")
        )
        self.assertEqual(summary["attempted"], 1)
        self.assertEqual(summary["shadow_started"], 0)
        run = summary["runs"][0]
        self.assertEqual(run["status"], "rejected")

        # 拒绝后不得产生 candidate / shadow / state 指针
        store = SnapshotStore(self.store_root, BASE)
        self.assertIsNone(store.active(context_key(rounds[0].__dict__)))
        self.assertFalse((self.store_root / "state.json").exists())
        snaps = self.store_root / "snapshots"
        self.assertFalse(snaps.exists() and any(snaps.iterdir()))

    def test_promote_noop_without_shadow(self):
        self.mod.load_rounds = lambda *_a, **_k: _rounds(12)
        rc = self._run("promote")
        self.assertEqual(rc, 0)
        self.assertFalse((self.store_root / "state.json").exists())

    def test_review_noop_without_active(self):
        self.mod.load_rounds = lambda *_a, **_k: _rounds(12)
        rc = self._run("review")
        self.assertEqual(rc, 0)
        self.assertFalse((self.store_root / "state.json").exists())


if __name__ == "__main__":
    unittest.main()
