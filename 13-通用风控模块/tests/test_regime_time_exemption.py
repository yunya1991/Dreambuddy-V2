#!/usr/bin/env python3
"""13 域趋势期 time_barrier / max_hold_time 豁免测试
===================================================
覆盖 Task 4（SPEC AC-5）：regime=trend 时放宽时间类离场阈值（由 regime 参数集
控制，不硬编码），chop/default 保持收紧；P0 损失类离场（max_loss）不受影响。

实现机制：复用 Task 2 的 merge_regime_config —— trend 覆盖层只重写
max_hold_time / time_barrier 的阈值，规则本身无需感知 regime，口径单一。
"""

import copy
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core.context import Direction, ExitAction, ExitPriority, PositionState  # noqa: E402
from core.engine import RiskEngine  # noqa: E402

_DAY = 86400

_BASE = {
    "max_loss_stop": {"max_loss_margin_pct": 0.5},
    "max_hold_time": {"max_hold_sec": 7 * _DAY},
    "time_barrier": {"time_barrier_sec": 1 * _DAY, "time_barrier_min_profit_pct": 0.01},
    # 抬高止盈避免干扰时间类断言
    "take_profit_barrier": {"tp_method": "pct", "take_profit_pct": 0.5},
    "exit_regimes": {
        "trend": {
            "max_hold_time": {"max_hold_sec": 365 * _DAY},
            "time_barrier": {"time_barrier_sec": 365 * _DAY},
        },
    },
}


def _engine() -> RiskEngine:
    eng = RiskEngine({"exit": copy.deepcopy(_BASE)})
    eng.register_default_rules()
    return eng


def _pos(
    age_days: float, pnl_pct: float, leverage: float = 1.0, entry: float = 100.0
) -> PositionState:
    return PositionState(
        coin="BTC",
        side=Direction.LONG,
        entry_price=entry,
        current_price=entry * (1 + pnl_pct),
        position_age_sec=age_days * _DAY,
        unrealized_pnl_pct=pnl_pct,
        leverage=leverage,
        atr_pct=0.02,
    )


class TestRegimeTimeExemption(unittest.TestCase):
    def test_trend_exempts_max_hold(self):
        eng = _engine()
        pos = _pos(age_days=8, pnl_pct=0.05)  # > 7d 基础阈值，但趋势期放宽到 365d
        self.assertEqual(eng.check_exit(pos, exit_regime="trend").action, ExitAction.HOLD)
        self.assertEqual(eng.check_exit(pos, exit_regime="chop").action, ExitAction.CLOSE)

    def test_trend_exempts_time_barrier(self):
        eng = _engine()
        # 2d > 1d 基础时间屏障；盈利达标 → 非趋势触发 REDUCE，趋势豁免 → HOLD
        pos = _pos(age_days=2, pnl_pct=0.05)
        self.assertEqual(eng.check_exit(pos, exit_regime="trend").action, ExitAction.HOLD)
        self.assertEqual(eng.check_exit(pos, exit_regime="default").action, ExitAction.REDUCE)

    def test_chop_keeps_tight_time_barrier(self):
        eng = _engine()
        pos = _pos(age_days=2, pnl_pct=0.05)
        res = eng.check_exit(pos, exit_regime="chop")
        self.assertEqual(res.action, ExitAction.REDUCE)

    def test_p0_max_loss_unaffected_by_trend_exemption(self):
        # 趋势期只放宽时间类，P0 损失止损仍必须触发（AC-5：豁免不影响 P0）
        eng = _engine()
        pos = _pos(age_days=0, pnl_pct=-0.05, leverage=10.0)  # 亏 50% 保证金
        res = eng.check_exit(pos, exit_regime="trend")
        self.assertEqual(res.action, ExitAction.CLOSE)
        self.assertEqual(res.priority, ExitPriority.P0_L0_HARD)

    def test_no_regime_uses_base_thresholds(self):
        eng = _engine()
        pos = _pos(age_days=8, pnl_pct=0.05)
        # exit_regime=None → 基础 7d 阈值 → CLOSE
        self.assertEqual(eng.check_exit(pos).action, ExitAction.CLOSE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
