#!/usr/bin/env python3
"""可执行真实离场训练闭环（SPEC Task 12-16）。"""

import importlib
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

from core.exit_snapshots import SnapshotStore, context_key  # noqa: E402


def _pipeline():
    try:
        return importlib.import_module("exit_training_pipeline")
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
NOW = datetime(2026, 2, 1, tzinfo=timezone.utc)

_PASS_STUB = """\
import argparse, json, sys
p = argparse.ArgumentParser()
p.add_argument("cmd"); p.add_argument("--journal", required=True); p.add_argument("--out", required=True)
a = p.parse_args()
json.dump({"verdict": "pass", "allowed": True}, open(a.out, "w", encoding="utf-8"))
sys.exit(0)
"""
_REJECT_STUB = """\
import argparse, json, sys
p = argparse.ArgumentParser()
p.add_argument("cmd"); p.add_argument("--journal", required=True); p.add_argument("--out", required=True)
a = p.parse_args()
json.dump({"verdict": "reject", "allowed": False}, open(a.out, "w", encoding="utf-8"))
sys.exit(2)
"""


class PipelineTestCase(unittest.TestCase):
    def setUp(self):
        self.mod = _pipeline()
        self.assertIsNotNone(self.mod, "缺少 scripts/exit_training_pipeline.py：训练入口尚未实现")
        self.replay = importlib.import_module("core.exit_replay")
        self.rounds = [
            self.replay.LedgerRound(
                round_id=f"r{i}",
                strategy_id="50-nn",
                symbol="BTC-USDT-SWAP",
                side="long",
                exit_regime="trend",
                entry_price=100.0,
                quantity=1.0,
                opened_at=f"2026-01-{i // 24 + 1:02d}T{i % 24:02d}:00:00Z",
                closed_at=f"2026-01-{i // 24 + 1:02d}T{i % 24:02d}:30:00Z",
            )
            for i in range(70)
        ]
        self.bars = {
            item.round_id: [{"close": 101.0, "high": 102.0, "low": 99.0}] for item in self.rounds
        }
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SnapshotStore(Path(self.tmp.name) / "snapshots", BASE)

    def tearDown(self):
        self.tmp.cleanup()

    def _wf_report(self, passed):
        return {
            "pass": passed,
            "sample_count": 70,
            "folds": 4 if passed else 0,
            "dataset_hash": "dataset-real",
            "candidate": {"net_return": 0.02, "win_rate": 0.8, "calmar": 1.5, "max_dd": 0.1},
            "active": {"net_return": 0.01, "win_rate": 0.7, "calmar": 1.0, "max_dd": 0.2},
            "oco": {"net_return": 0.005, "win_rate": 0.6, "calmar": 0.5, "max_dd": 0.2},
            "gate": {"sample_count": True} if passed else {"sample_count": False},
            "history": [],
        }

    def test_failed_gate_writes_no_candidate_and_never_promotes(self):
        called = []

        def search(*_args, **_kwargs):
            called.append(True)
            raise AssertionError("WF 失败后不得做最终训练")

        result = self.mod.run_pipeline(
            self.rounds,
            self.bars,
            BASE,
            self.store,
            code_sha="code-real",
            now=NOW,
            walk_forward_runner=lambda *args, **kwargs: self._wf_report(False),
            search_fn=search,
        )
        self.assertEqual(result["status"], "rejected")
        self.assertFalse(called)
        self.assertIsNone(self.store.active(context_key(self.rounds[0].__dict__)))
        self.assertFalse((self.store.root / "state.json").exists())

    def test_passed_gate_fits_all_data_and_enters_shadow_only(self):
        observed = {}

        def search(space, evaluate, **kwargs):
            observed["space"] = space
            observed["dataset_hash"] = kwargs["dataset_hash"]
            observed["code_sha"] = kwargs["code_sha"]
            return {
                "best_params": {"chandelier_N": 22, "chandelier_k": 3.0, "trailing_arm_pct": 0.02}
            }

        result = self.mod.run_pipeline(
            self.rounds,
            self.bars,
            BASE,
            self.store,
            code_sha="code-real",
            now=NOW,
            walk_forward_runner=lambda *args, **kwargs: self._wf_report(True),
            search_fn=search,
        )
        key = context_key(self.rounds[0].__dict__)
        self.assertEqual(result["status"], "shadow")
        self.assertIsNone(self.store.active(key), "训练通过不能直接成为 active")
        state = json.loads((self.store.root / "state.json").read_text(encoding="utf-8"))
        shadow_id = state["shadow"][key]["snapshot_id"]
        snapshot = json.loads((self.store.root / "snapshots" / f"{shadow_id}.json").read_text())
        self.assertEqual(snapshot["dataset_hash"], "dataset-real")
        self.assertEqual(snapshot["code_sha"], "code-real")
        self.assertEqual(snapshot["params"]["max_loss_stop"], BASE["max_loss_stop"])
        self.assertEqual(snapshot["params"]["trailing_stop"]["chandelier_N"], 22)
        self.assertEqual(observed["dataset_hash"], "dataset-real")

    def test_pct_take_profit_search_param_selects_pct_method(self):
        overrides = self.mod.params_to_overrides("trend", {"take_profit_pct": 0.30})
        self.assertEqual(overrides["take_profit_barrier"]["tp_method"], "pct")
        self.assertEqual(overrides["take_profit_barrier"]["take_profit_pct"], 0.30)

    def test_historical_regime_is_asof_and_never_uses_future(self):
        resolver = self.mod.HistoricalRegimeResolver(
            {
                "BTC-USDT-SWAP": [
                    {"ts": "2026-01-02T00:00:00Z", "exit_regime": "trend"},
                    {"ts": "2026-01-03T00:00:00Z", "exit_regime": "chop"},
                ]
            }
        )
        self.assertEqual(resolver.get("BTC-USDT-SWAP", "2026-01-01T23:59:00Z"), "default")
        self.assertEqual(resolver.get("BTC-USDT-SWAP", "2026-01-02T12:00:00Z"), "trend")
        self.assertEqual(resolver.get("BTC-USDT-SWAP", "2026-01-03T00:00:00Z"), "chop")

    def test_ledger_loader_is_read_only_and_preserves_entry_source(self):
        db = Path(self.tmp.name) / "ledger.db"
        conn = sqlite3.connect(db)
        conn.executescript(
            "CREATE TABLE position_lots (lot_id INTEGER, inst_id TEXT, pos_side TEXT, domain TEXT,"
            " qty REAL, remaining_qty REAL, px REAL, opened_at TEXT, source_detail TEXT,"
            " decision_id TEXT, status TEXT);"
            "CREATE TABLE fills (id INTEGER, ts TEXT, inst_id TEXT, pos_side TEXT, action TEXT,"
            " qty REAL, px REAL, fee REAL, source TEXT, decision_id TEXT, domain TEXT);"
        )
        conn.execute(
            "INSERT INTO position_lots VALUES (1,'BTC-USDT-SWAP','long','50',1,0,100,"
            "'2026-01-01T00:00:00Z','50-nn','d1','closed')"
        )
        conn.execute(
            "INSERT INTO fills VALUES (1,'2026-01-01T01:00:00Z','BTC-USDT-SWAP','long','close',"
            "1,101,0.1,'13-exit-authority','x','50')"
        )
        conn.commit()
        conn.close()
        before = db.read_bytes()
        rounds = self.mod.load_ledger_rounds(db, self.mod.HistoricalRegimeResolver({}))
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
        self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0], 0)
        conn.close()
        self.assertEqual(db.read_bytes(), before)
        self.assertEqual(rounds[0].strategy_id, "50-nn")

    def test_synthetic_end_to_end_wf_promote_and_decay_rollback(self):
        key = context_key(self.rounds[0].__dict__)
        old = self.mod.build_snapshot(
            self.rounds[0].__dict__,
            {
                "trailing_stop": {
                    "trailing_method": "pct",
                    "trailing_pct": 0.01,
                    "trailing_arm_pct": 0.01,
                }
            },
            BASE,
            {
                "walk_forward": {"passed": True},
                "oos": {"net_return": 0.03, "win_rate": 1.0, "calmar": 1.0},
            },
            code_sha="old-code",
            dataset_hash="old-data",
        )
        self.store.put_candidate(old)
        self.store.start_shadow(old["snapshot_id"], NOW - timedelta(days=2))
        self.assertTrue(
            self.store.maybe_promote(key, [f"old-{i}" for i in range(10)], NOW - timedelta(days=1))
        )
        bars = {
            item.round_id: [
                {"close": 106.0, "high": 106.0, "low": 105.0},
                {"close": 101.0, "high": 102.0, "low": 100.5},
                {"close": 120.0, "high": 121.0, "low": 119.0},
                {"close": 110.0, "high": 111.0, "low": 109.0},
            ]
            for item in self.rounds
        }

        def search(_space, _evaluate, **_kwargs):
            return {
                "best_params": {
                    "chandelier_N": 10,
                    "chandelier_k": 4.0,
                    "trailing_arm_pct": 0.01,
                    "stop_loss_pct": 0.12,
                    "take_profit_pct": 0.30,
                }
            }

        result = self.mod.run_pipeline(
            self.rounds,
            bars,
            BASE,
            self.store,
            code_sha="new-code",
            now=NOW,
            search_fn=search,
        )
        self.assertEqual(result["status"], "shadow", result)
        self.assertEqual(result["previous_id"], old["snapshot_id"])
        self.assertTrue(
            self.store.maybe_promote(
                key, [f"new-{i}" for i in range(10)], NOW + timedelta(hours=24)
            )
        )
        self.assertEqual(self.store.active(key)["snapshot_id"], result["snapshot_id"])
        self.assertEqual(
            self.store.review_active(key, [{"net_return": -0.02} for _ in range(10)]),
            "rolled_back",
        )
        self.assertEqual(self.store.active(key)["snapshot_id"], old["snapshot_id"])

    def test_cli_promote_uses_real_clock_and_distinct_round_ids(self):
        candidate = self.mod.build_snapshot(
            {
                "strategy_id": "50-nn",
                "symbol": "BTC-USDT-SWAP",
                "side": "long",
                "exit_regime": "trend",
            },
            {"trailing_stop": {"trailing_pct": 0.03}},
            BASE,
            {"walk_forward": {"passed": True}, "oos": {"net_return": 0.02}},
            code_sha="code",
            dataset_hash="data",
        )
        self.store.put_candidate(candidate)
        self.store.start_shadow(candidate["snapshot_id"], NOW)
        config = Path(self.tmp.name) / "base.json"
        config.write_text(json.dumps(BASE), encoding="utf-8")
        ids = Path(self.tmp.name) / "ids.json"
        ids.write_text(json.dumps([f"r{i}" for i in range(10)]), encoding="utf-8")
        rc = self.mod.main(
            [
                "promote",
                "--base-config",
                str(config),
                "--store-root",
                str(self.store.root),
                "--context-key",
                context_key(candidate["context"]),
                "--round-ids-json",
                str(ids),
                "--now",
                (NOW + timedelta(hours=24)).isoformat(),
            ]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(
            self.store.active(context_key(candidate["context"]))["snapshot_id"],
            candidate["snapshot_id"],
        )

    def _grf6_root(self, stub: str) -> Path:
        root = Path(self.tmp.name) / f"fake45_{abs(hash(stub))}"
        (root / "api").mkdir(parents=True)
        (root / "api" / "__init__.py").write_text("", encoding="utf-8")
        (root / "api" / "cli.py").write_text(stub, encoding="utf-8")
        return root

    def _grf6_search(self):
        return {
            "best_params": {"chandelier_N": 22, "chandelier_k": 3.0, "trailing_arm_pct": 0.02},
            "history": [
                {"i": 0, "params": {"chandelier_N": 20}, "target": 1.5},
                {"i": 1, "params": {"chandelier_N": 22}, "target": 1.2},
            ],
        }

    def _grf6_report(self):
        report = self._wf_report(True)
        report["folds"] = 5
        return report

    def test_gr_f6_enforce_passes_when_gate_allows(self):
        result = self.mod.run_pipeline(
            self.rounds,
            self.bars,
            BASE,
            self.store,
            code_sha="code-real",
            now=NOW,
            walk_forward_runner=lambda *a, **k: self._grf6_report(),
            search_fn=lambda *a, **k: self._grf6_search(),
            gr_f6_mode="enforce",
            eval_root=str(self._grf6_root(_PASS_STUB)),
        )
        self.assertEqual(result["status"], "shadow")
        self.assertTrue(result["gr_f6"]["allowed"])
        self.assertEqual(result["gr_f6"]["verdict"], "pass")

    def test_gr_f6_enforce_rejects_when_gate_rejects(self):
        result = self.mod.run_pipeline(
            self.rounds,
            self.bars,
            BASE,
            self.store,
            code_sha="code-real",
            now=NOW,
            walk_forward_runner=lambda *a, **k: self._grf6_report(),
            search_fn=lambda *a, **k: self._grf6_search(),
            gr_f6_mode="enforce",
            eval_root=str(self._grf6_root(_REJECT_STUB)),
        )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["gr_f6"]["verdict"], "reject")
        self.assertIsNone(self.store.active(context_key(self.rounds[0].__dict__)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
