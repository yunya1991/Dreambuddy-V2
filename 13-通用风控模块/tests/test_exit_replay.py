#!/usr/bin/env python3
"""真实账本闭合回合与多空 REDUCE 回放（SPEC Task 12）。"""

import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))


def _module():
    try:
        return importlib.import_module("core.exit_replay")
    except ModuleNotFoundError:
        return None


def _lot(lot_id=1, side="long", qty=2.0, px=100.0, source="50-nn", status="closed"):
    return {
        "lot_id": lot_id,
        "inst_id": "BTC-USDT-SWAP",
        "pos_side": side,
        "domain": "50",
        "qty": qty,
        "remaining_qty": 0.0 if status == "closed" else qty,
        "px": px,
        "opened_at": "2026-01-01T00:00:00Z",
        "source_detail": source,
        "decision_id": f"entry-{lot_id}",
        "status": status,
    }


def _fill(fill_id, action, qty, px, *, side="long", source="13-exit-authority", fee=0.0):
    return {
        "id": fill_id,
        "ts": f"2026-01-01T0{fill_id}:00:00Z",
        "inst_id": "BTC-USDT-SWAP",
        "pos_side": side,
        "domain": "50",
        "action": action,
        "qty": qty,
        "px": px,
        "fee": fee,
        "source": source,
        "decision_id": f"exit-{fill_id}",
    }


class TestLedgerRounds(unittest.TestCase):
    def setUp(self):
        self.mod = _module()
        self.assertIsNotNone(self.mod, "缺少 core.exit_replay：真实账本回合重建尚未实现")

    def test_strategy_comes_from_entry_lot_not_exit_fill(self):
        rounds = self.mod.reconstruct_rounds(
            [_lot()],
            [_fill(1, "reduce", 1.0, 110.0, fee=0.11), _fill(2, "close", 1.0, 120.0, fee=0.12)],
            regime_at=lambda _symbol, _ts: "trend",
        )
        self.assertEqual(len(rounds), 1)
        item = rounds[0]
        self.assertEqual(item.strategy_id, "50-nn")
        self.assertEqual(item.exit_regime, "trend")
        self.assertEqual(item.context_key, "50-nn|BTC-USDT-SWAP|long|trend")
        self.assertFalse(item.censored)
        self.assertAlmostEqual(item.actual_net_pnl, 29.57)

    def test_unknown_source_and_censored_round_are_explicit(self):
        rounds = self.mod.reconstruct_rounds(
            [_lot(lot_id=1, source="", status="closed"), _lot(lot_id=2, status="open")],
            [_fill(1, "close", 2.0, 101.0)],
            include_censored=True,
        )
        self.assertEqual(len(rounds), 2)
        self.assertEqual(rounds[0].strategy_id, "unknown")
        self.assertFalse(rounds[0].censored)
        self.assertTrue(rounds[1].censored)
        self.assertEqual(len(self.mod.closed_rounds(rounds)), 1)
        self.assertTrue(all(not item.censored for item in self.mod.closed_rounds(rounds)))

    def test_negative_exchange_fees_remain_costs(self):
        rounds = self.mod.reconstruct_rounds(
            [_lot(qty=1.0)],
            [
                _fill(1, "open", 1.0, 100.0, fee=-0.10),
                _fill(2, "close", 1.0, 110.0, fee=-0.11),
            ],
        )
        self.assertEqual(len(rounds), 1)
        self.assertAlmostEqual(rounds[0].actual_net_pnl, 9.79)


class TestReduceReplay(unittest.TestCase):
    def setUp(self):
        self.mod = _module()
        self.assertIsNotNone(self.mod, "缺少 core.exit_replay：REDUCE 回放尚未实现")
        self.round = self.mod.LedgerRound(
            round_id="r1",
            strategy_id="50-nn",
            symbol="BTC-USDT-SWAP",
            side="long",
            exit_regime="trend",
            entry_price=100.0,
            quantity=2.0,
            opened_at="2026-01-01T00:00:00Z",
        )

    @staticmethod
    def _decision(action, frac=0.0, rule="take_profit_barrier"):
        return SimpleNamespace(
            action=SimpleNamespace(value=action),
            reduce_frac=frac,
            details={"rule_name": rule},
        )

    def test_long_reduce_latch_close_and_fees(self):
        bars = [{"close": 110.0}, {"close": 111.0}, {"close": 120.0}]
        decisions = iter(
            [
                self._decision("reduce", 0.5),
                self._decision("reduce", 0.5),  # 同一信号持续成立，不得重复减仓
                self._decision("close"),
            ]
        )
        result = self.mod.replay_round(
            self.round, bars, lambda _position, _bar: next(decisions), fee_rate=0.001
        )
        self.assertFalse(result.censored)
        self.assertEqual(result.executed_quantities, [1.0, 1.0])
        self.assertAlmostEqual(result.fees, 0.43)
        self.assertAlmostEqual(result.net_pnl, 29.57)
        self.assertAlmostEqual(result.net_return, 29.57 / 200.0)

    def test_short_reduce_and_close_have_correct_sign_and_fees(self):
        short = self.mod.LedgerRound(
            round_id="s1",
            strategy_id="50-nn",
            symbol="BTC-USDT-SWAP",
            side="short",
            exit_regime="chop",
            entry_price=100.0,
            quantity=2.0,
            opened_at="2026-01-01T00:00:00Z",
        )
        bars = [{"close": 90.0}, {"close": 80.0}]
        decisions = iter([self._decision("reduce", 0.5), self._decision("close")])
        result = self.mod.replay_round(
            short, bars, lambda _position, _bar: next(decisions), fee_rate=0.001
        )
        self.assertEqual(result.executed_quantities, [1.0, 1.0])
        self.assertAlmostEqual(result.fees, 0.37)
        self.assertAlmostEqual(result.net_pnl, 29.63)
        self.assertAlmostEqual(result.net_return, 29.63 / 200.0)

    def test_unclosed_replay_is_censored_not_a_profit_sample(self):
        result = self.mod.replay_round(
            self.round,
            [{"close": 130.0}],
            lambda _position, _bar: self._decision("hold"),
            fee_rate=0.001,
        )
        self.assertTrue(result.censored)
        self.assertIsNone(result.net_return)


class TestExitVariantReplay(unittest.TestCase):
    def setUp(self):
        self.mod = _module()
        self.round = self.mod.LedgerRound(
            round_id="variant-1",
            strategy_id="50-nn",
            symbol="BTC-USDT-SWAP",
            side="long",
            exit_regime="trend",
            entry_price=100.0,
            quantity=1.0,
            opened_at="2026-01-01T00:00:00Z",
        )

    @staticmethod
    def _config():
        return {
            "max_loss_stop": {"max_loss_margin_pct": 0.5},
            "max_hold_time": {"max_hold_sec": 999999},
            "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.5},
            "take_profit_barrier": {"tp_method": "pct", "take_profit_pct": 0.5},
            "time_barrier": {"time_barrier_sec": 999999},
            "exit_regimes": {
                "trend": {
                    "trailing_stop": {
                        "trailing_method": "chandelier",
                        "trailing_arm_pct": 0.01,
                        "chandelier_N": 3,
                        "chandelier_k": 3.0,
                    }
                }
            },
        }

    def test_three_variants_report_fee_adjusted_return_capture_and_mae(self):
        replay = getattr(self.mod, "replay_exit_variant", None)
        self.assertTrue(callable(replay), "缺少三组离场影子 replay_exit_variant")
        bars = [
            {"close": 100.0, "high": 100.0, "low": 100.0},
            {
                "close": 101.0,
                "high": 101.0,
                "low": 100.0,
                "atr_pct": 0.02,
                "atr_source": "test_1h_atr14",
                "window_period": "1h",
                "highs": [100.0, 101.0],
                "lows": [100.0, 100.0],
            },
            {
                "close": 100.0,
                "high": 101.0,
                "low": 99.0,
                "atr_pct": 0.02,
                "atr_source": "test_1h_atr14",
                "window_period": "1h",
                "highs": [100.0, 101.0, 100.0],
                "lows": [100.0, 100.0, 99.0],
            },
            {
                "close": 110.0,
                "high": 110.0,
                "low": 100.0,
                "atr_pct": 0.02,
                "atr_source": "test_1h_atr14",
                "window_period": "1h",
                "highs": [101.0, 100.0, 110.0],
                "lows": [100.0, 99.0, 100.0],
            },
        ]

        results = {
            name: replay(
                self.round, bars, self._config(), variant=name, fee_rate=0.001, bar_sec=60.0
            )
            for name in ("baseline", "real_atr", "first_reduce")
        }

        self.assertAlmostEqual(results["baseline"].net_pnl, -0.20)
        self.assertEqual(results["baseline"].exit_prices, [100.0])
        self.assertAlmostEqual(results["baseline"].mae_pct, 0.01)
        self.assertEqual(results["baseline"].audit["atr_source"], "default_constant_2pct")
        self.assertAlmostEqual(results["real_atr"].net_pnl, 9.79)
        self.assertEqual(results["real_atr"].exit_prices, [110.0])
        self.assertEqual(results["real_atr"].trend_capture, 1.0)
        self.assertEqual(results["real_atr"].audit["atr_source"], "test_1h_atr14")
        self.assertEqual(results["real_atr"].audit["window_period"], "1h")
        self.assertEqual(results["first_reduce"].executed_quantities, [0.5, 0.5])
        self.assertEqual(results["first_reduce"].exit_prices, [100.0, 110.0])
        self.assertAlmostEqual(results["first_reduce"].net_pnl, 4.795)
        self.assertEqual(results["first_reduce"].trend_capture, 0.5)


class TestOcoReplay(unittest.TestCase):
    def setUp(self):
        self.mod = _module()
        self.assertIsNotNone(self.mod)

    def _round(self, side):
        return self.mod.LedgerRound(
            round_id=side,
            strategy_id="50-nn",
            symbol="BTC-USDT-SWAP",
            side=side,
            exit_regime="trend",
            entry_price=100.0,
            quantity=2.0,
            opened_at="2026-01-01T00:00:00Z",
        )

    def test_long_oco_uses_trigger_price_and_stop_first_when_both_hit(self):
        take = self.mod.replay_oco_round(
            self._round("long"), [{"high": 103.5, "low": 99.0, "close": 102.0}]
        )
        self.assertAlmostEqual(take.net_pnl, 6.0 - 0.2 - 0.206)
        both = self.mod.replay_oco_round(
            self._round("long"), [{"high": 104.0, "low": 98.0, "close": 101.0}]
        )
        self.assertAlmostEqual(both.net_pnl, -3.0 - 0.2 - 0.197)

    def test_short_oco_mirrors_long(self):
        result = self.mod.replay_oco_round(
            self._round("short"), [{"high": 99.0, "low": 96.5, "close": 98.0}]
        )
        self.assertAlmostEqual(result.net_pnl, 6.0 - 0.2 - 0.194)


if __name__ == "__main__":
    unittest.main(verbosity=2)
