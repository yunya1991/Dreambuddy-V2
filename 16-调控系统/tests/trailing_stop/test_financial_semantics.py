#!/usr/bin/env python3
"""16 域移动止盈：代码 vs 金融语义回归测试
覆盖 2026-12-01 修复：
  1. 追踪线必须在保本价之外才允许激活（避免「移动止盈」亏损离场）
  2. enabled_systems 允许 50/23（旧白名单静默丢弃）
  3. 22 域账本持仓接入（50_nn / 23_evolution）
  4. 50/23 域真实平仓硬门禁（须经 22 执行引擎）
"""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]  # 16-调控系统
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "core"))
sys.path.insert(0, str(BASE / "scripts"))

import core.unified_position_query as upq  # noqa: E402
from core.trailing_stop.component import TrailingStopComponent  # noqa: E402


def _tmp_config(tmp: Path, **over):
    cfg = {
        "persist_enabled": False,
        "enabled_systems": ["v15_martin"],
        "algorithm": {
            "arm_threshold_pct": 0.20,
            "atr_multiplier": 2.5,
            "min_trail_pct": 0.03,
            "atr_fallback_pct": 0.02,
            "breakeven_buffer_pct": 0.001,
        },
    }
    cfg.update(over)
    p = tmp / "cfg.json"
    p.write_text(json.dumps(cfg))
    return p


def _pos(price, entry=100.0, lev=10.0, side="LONG", system="v15_martin", atr=0.02):
    return {
        "system": system,
        "symbol": "BTC",
        "direction": side,
        "size": 1.0,
        "entry_price": entry,
        "leverage": lev,
        "upl_ratio": 0.0,
        "unrealized_pnl": 0.0,
        "meta": {"current_price": price, "atr_pct": atr},
    }


class TestBreakevenGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.comp = TrailingStopComponent(config_path=_tmp_config(self.tmp), cache_ttl=0)

    def _eval(self, pos):
        self.comp._lazy_fetch_positions = lambda systems=None: {
            "by_system": {"v15_martin": {"positions": [pos]}}
        }
        return self.comp.evaluate(systems=["v15_martin"])

    def test_arm_deferred_when_trail_below_entry(self):
        # 10x，价格 +2% → pnl_eff=20% 达阈值；但追踪距 5.1% → 追踪线 96.9 < 开仓 100
        snap = self._eval(_pos(102.0))
        self.assertEqual(snap.stats.armed_count, 0)
        self.assertEqual(snap.stats.idle_count, 1)
        r = list(snap.by_state.values())[0]
        self.assertNotEqual(r.action.value, "ARM")
        self.assertIn("延后激活", r.reason)

    def test_arm_when_trail_above_entry(self):
        # 低波动（atr 0.1%）时追踪距离由 min_trail_pct 3% 决定 → 106*97%=102.8 > 100.1
        snap = self._eval(_pos(106.0, atr=0.001))
        self.assertEqual(snap.stats.armed_count, 1)
        r = list(snap.by_state.values())[0]
        self.assertGreater(r.trailing_stop_price, 100.0)


class TestSystemWhitelist(unittest.TestCase):
    def test_50_nn_not_dropped(self):
        tmp = Path(tempfile.mkdtemp())
        comp = TrailingStopComponent(
            config_path=_tmp_config(tmp, enabled_systems=["50_nn"]), cache_ttl=0
        )
        self.assertEqual(comp._config["enabled_systems"], ["50_nn"])


class TestLedgerArmSemantics(unittest.TestCase):
    def test_ledger_system_arms_on_price_pct_when_leverage_missing(self):
        # 账本无杠杆（1x），价格 +4.5% ≥ ledger_arm_price_pct 4% → 应激活
        tmp = Path(tempfile.mkdtemp())
        comp = TrailingStopComponent(
            config_path=_tmp_config(tmp, enabled_systems=["50_nn"]), cache_ttl=0
        )
        pos = _pos(104.5, lev=1.0, side="LONG", system="50_nn", atr=0.001)
        comp._lazy_fetch_positions = lambda systems=None: {
            "by_system": {"50_nn": {"positions": [pos]}}
        }
        snap = comp.evaluate(systems=["50_nn"])
        self.assertEqual(snap.stats.armed_count, 1)
        r = list(snap.by_state.values())[0]
        self.assertIn("价格盈利", r.reason)


class TestLedgerFetcher(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "ledger.db"
        con = sqlite3.connect(self.db)
        con.execute(
            "CREATE TABLE positions (inst_id TEXT,pos_side TEXT,qty REAL,avg_entry REAL,"
            "entry_known INTEGER,opened_at TEXT,source TEXT,status TEXT)"
        )
        con.execute("CREATE TABLE fills (inst_id TEXT,pos_side TEXT,px REAL,ts TEXT)")
        con.execute(
            "INSERT INTO positions VALUES ('ETH-USDT-SWAP','long',2.0,2000.0,1,"
            "'2026-11-30T00:00:00Z','50-nn','open')"
        )
        con.execute(
            "INSERT INTO fills VALUES ('ETH-USDT-SWAP','long',2100.0,'2026-12-01T00:00:00Z')"
        )
        con.commit()
        con.close()
        self._orig = upq.LEDGER_DB
        upq.LEDGER_DB = self.db
        upq._cache.clear()

    def tearDown(self):
        upq.LEDGER_DB = self._orig
        upq._cache.clear()

    def test_fetch_50_nn(self):
        r = upq.fetch_50_nn_positions(use_live_mark=False)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(len(r["positions"]), 1)
        p = r["positions"][0]
        self.assertEqual(p["symbol"], "ETH-USDT-SWAP")
        self.assertEqual(p["direction"], "LONG")
        self.assertAlmostEqual(p["upl_ratio"], 0.05, places=4)

    def test_fetch_all_with_optional_only(self):
        res = upq.fetch_all_positions(systems=["50_nn"], use_live_mark=False)
        self.assertIn("50_nn", res["systems"])
        self.assertEqual(res["total_systems"], 1)


class TestRealExecutionGuard(unittest.TestCase):
    def test_ledger_system_real_is_blocked(self):
        import trailing_stop_runner as tsr

        orig_log = tsr._log
        tsr._log = lambda *a, **k: None
        try:
            ex = object.__new__(tsr.TrailingExecutor)
            ex.mode = "real"
            ex._executor = None
            r = ex.execute_trigger(
                {"system": "50_nn", "symbol": "ETH-USDT-SWAP", "direction": "long"}
            )
            self.assertEqual(r["status"], "skipped")
            self.assertEqual(r["reason"], "route_via_22_required")
        finally:
            tsr._log = orig_log


if __name__ == "__main__":
    unittest.main(verbosity=2)
