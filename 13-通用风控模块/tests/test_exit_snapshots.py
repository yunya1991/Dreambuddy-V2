#!/usr/bin/env python3
"""不可变离场快照、自动生命周期与生产 provider（SPEC Task 14/15/11）。"""

import importlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))


def _module():
    try:
        return importlib.import_module("core.exit_snapshots")
    except ModuleNotFoundError:
        return None


BASE = {
    "max_loss_stop": {"max_loss_margin_pct": 0.5},
    "liquidation_buffer": {"liq_buffer_pct": 0.02},
    "max_hold_time": {"max_hold_sec": 30 * 86400},
    "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.04},
    "take_profit_barrier": {"take_profit_pct": 0.06, "tp_reduce_frac": 0.5},
    "time_barrier": {"time_barrier_sec": 86400},
    "trailing_stop": {"trailing_method": "pct", "trailing_pct": 0.025},
}
CONTEXT = {
    "strategy_id": "50-nn",
    "symbol": "BTC-USDT-SWAP",
    "side": "long",
    "exit_regime": "trend",
}
T0 = datetime(2026, 1, 2, tzinfo=timezone.utc)


class SnapshotTestCase(unittest.TestCase):
    def setUp(self):
        self.mod = _module()
        self.assertIsNotNone(self.mod, "缺少 core.exit_snapshots：快照生命周期尚未实现")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.alerts = []
        self.store = self.mod.SnapshotStore(self.root, BASE, alert_sink=self.alerts.append)

    def tearDown(self):
        self.tmp.cleanup()

    def _candidate(self, trailing=0.03, previous_id=None, code="sha-1", dataset="data-1"):
        return self.mod.build_snapshot(
            CONTEXT,
            {"trailing_stop": {"trailing_pct": trailing}},
            BASE,
            {
                "walk_forward": {"passed": True},
                "oos": {"net_return": 0.02, "win_rate": 0.8, "calmar": 1.5},
            },
            code_sha=code,
            dataset_hash=dataset,
            previous_id=previous_id,
        )

    def _promote(self, candidate, started=T0):
        key = self.mod.context_key(CONTEXT)
        self.store.put_candidate(candidate)
        self.store.start_shadow(candidate["snapshot_id"], started)
        promoted = self.store.maybe_promote(
            key,
            [f"round-{i}" for i in range(10)],
            started + timedelta(hours=24),
        )
        self.assertTrue(promoted)
        return key


class TestSnapshotSafety(SnapshotTestCase):
    def test_snapshot_is_content_addressed_and_p0_is_frozen(self):
        candidate = self._candidate()
        for field in (
            "snapshot_id",
            "previous_id",
            "context",
            "code_sha",
            "dataset_hash",
            "params",
            "p0_safety_hash",
            "metrics",
            "status",
        ):
            self.assertIn(field, candidate)
        self.assertEqual(candidate["status"], "candidate")
        self.assertEqual(candidate["params"]["trailing_stop"]["trailing_pct"], 0.03)
        self.assertEqual(candidate["params"]["max_loss_stop"], BASE["max_loss_stop"])
        with self.assertRaisesRegex(ValueError, "P0"):
            self.mod.build_snapshot(
                CONTEXT,
                {"max_loss_stop": {"max_loss_margin_pct": 0.9}},
                BASE,
                {"walk_forward": {"passed": True}},
                code_sha="sha-1",
                dataset_hash="data-1",
            )

    def test_tampered_active_file_never_replaces_last_good(self):
        candidate = self._candidate()
        key = self._promote(candidate)
        clock = [0.0]
        provider = self.mod.SnapshotParamProvider(self.store, ttl_sec=60, clock=lambda: clock[0])
        good = provider.get_params("50-nn", "BTC-USDT-SWAP", "long", "trend")
        path = self.root / "snapshots" / f"{candidate['snapshot_id']}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["params"]["max_loss_stop"]["max_loss_margin_pct"] = 0.99
        path.write_text(json.dumps(data), encoding="utf-8")
        clock[0] = 61.0
        after = provider.get_params("50-nn", "BTC-USDT-SWAP", "long", "trend")
        self.assertEqual(after, good)
        self.assertEqual(self.store.active(key), None)
        self.assertEqual(provider.get_params("unknown", "BTC-USDT-SWAP", "long", "trend"), {})


class TestAutomaticLifecycle(SnapshotTestCase):
    def test_shadow_requires_24h_and_10_distinct_closed_rounds(self):
        candidate = self._candidate()
        key = self.mod.context_key(CONTEXT)
        self.store.put_candidate(candidate)
        self.store.start_shadow(candidate["snapshot_id"], T0)
        path = self.root / "snapshots" / f"{candidate['snapshot_id']}.json"
        before = path.read_bytes()
        self.assertFalse(
            self.store.maybe_promote(key, [f"r{i}" for i in range(10)], T0 + timedelta(hours=23))
        )
        self.assertFalse(self.store.maybe_promote(key, ["r"] * 10, T0 + timedelta(hours=24)))
        self.assertTrue(
            self.store.maybe_promote(key, [f"r{i}" for i in range(10)], T0 + timedelta(hours=24))
        )
        self.assertFalse(
            self.store.maybe_promote(key, [f"r{i}" for i in range(10)], T0 + timedelta(hours=25))
        )
        self.assertEqual(self.store.active(key)["snapshot_id"], candidate["snapshot_id"])
        self.assertEqual(self.store.active(key)["status"], "active")
        self.assertEqual(path.read_bytes(), before, "晋升不得改写不可变快照文件")

    def test_kill_blocks_automatic_promotion(self):
        candidate = self._candidate()
        key = self.mod.context_key(CONTEXT)
        self.store.put_candidate(candidate)
        self.store.start_shadow(candidate["snapshot_id"], T0)
        self.assertFalse(
            self.store.maybe_promote(
                key, [f"r{i}" for i in range(10)], T0 + timedelta(days=2), kill=True
            )
        )
        self.assertIsNone(self.store.active(key))

    def test_decay_rolls_back_previous_good_then_safe_baseline(self):
        first = self._candidate(trailing=0.03)
        key = self._promote(first)
        second = self._candidate(
            trailing=0.04, previous_id=first["snapshot_id"], code="sha-2", dataset="data-2"
        )
        self.store.put_candidate(second)
        self.store.start_shadow(second["snapshot_id"], T0 + timedelta(days=1))
        self.assertTrue(
            self.store.maybe_promote(key, [f"next-{i}" for i in range(10)], T0 + timedelta(days=2))
        )
        self.assertEqual(self.store.active(key)["previous_id"], first["snapshot_id"])
        decayed = [{"net_return": -0.01} for _ in range(10)]
        self.assertEqual(self.store.review_active(key, decayed), "rolled_back")
        self.assertEqual(self.store.active(key)["snapshot_id"], first["snapshot_id"])
        self.assertTrue(self.alerts)
        self.assertEqual(self.store.review_active(key, decayed), "safe_baseline")
        self.assertIsNone(self.store.active(key))

    def test_provider_caches_for_60_seconds_and_forwards_position_context(self):
        first = self._candidate()
        key = self._promote(first)
        clock = [0.0]
        provider = self.mod.SnapshotParamProvider(self.store, ttl_sec=60, clock=lambda: clock[0])
        position = SimpleNamespace(
            coin="BTC-USDT-SWAP",
            side=SimpleNamespace(value="long"),
            metadata={"strategy_id": "50-nn"},
        )
        self.assertEqual(
            provider.for_position(position, "trend")["trailing_stop"]["trailing_pct"], 0.03
        )
        second = self._candidate(
            trailing=0.04, previous_id=first["snapshot_id"], code="sha-2", dataset="data-2"
        )
        self.store.put_candidate(second)
        self.store.start_shadow(second["snapshot_id"], T0 + timedelta(days=1))
        self.store.maybe_promote(key, [f"n{i}" for i in range(10)], T0 + timedelta(days=2))
        self.assertEqual(
            provider.for_position(position, "trend")["trailing_stop"]["trailing_pct"], 0.03
        )
        clock[0] = 60.0
        self.assertEqual(
            provider.for_position(position, "trend")["trailing_stop"]["trailing_pct"], 0.04
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
