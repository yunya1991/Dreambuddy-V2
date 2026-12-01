#!/usr/bin/env python3
"""离场规则语义回归测试
========================
覆盖 2026-12-01 修复的 4 项缺陷：
  1. trailing_stop 自维护状态（旧实现只读不写 → 永久不激活）
  2. max_loss_stop 杠杆语义（旧实现阈值随杠杆放大 → 高杠杆永不触发）
  3. take_profit RR 与止损口径一致（旧实现固定用 stop_loss_pct）
  4. P1 不注册进 EXIT 执行链（A9 硬约束，仅建议层）
"""

import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core.context import (  # noqa: E402
    Direction,
    ExitAction,
    ExitPriority,
    PositionState,
)
from core.registry import RuleCategory, RuleRegistry  # noqa: E402
from rules.exit_rules import (  # noqa: E402
    max_loss_stop,
    register_default_exit_rules,
    take_profit_barrier,
    trailing_stop,
)


def _pos(**kw):
    base = {
        "coin": "BTC",
        "side": Direction.LONG,
        "entry_price": 100.0,
        "current_price": 100.0,
    }
    base.update(kw)
    return PositionState(**base)


class TestTrailingStop(unittest.TestCase):
    """P3 跟踪止损：必须能自激活并触发平仓"""

    def test_long_arms_then_closes_on_retrace(self):
        cfg = {"trailing_arm_pct": 0.03, "trailing_pct": 0.02}
        pos = _pos()
        # 上涨到 +10%（MFE 10% ≥ arm 3%）→ 激活，跟踪价 = 110*(1-2%) = 107.8
        pos.current_price = 110.0
        res = trailing_stop(pos, None, None, cfg)
        self.assertIsNone(res)  # 激活不直接平仓
        self.assertTrue(pos.trailing_armed)
        self.assertAlmostEqual(pos.trailing_stop_price, 107.8, places=4)

        # 回落到 107（跌破 107.8）→ CLOSE
        pos.current_price = 107.0
        res = trailing_stop(pos, None, None, cfg)
        self.assertIsNotNone(res)
        self.assertEqual(res.action, ExitAction.CLOSE)
        self.assertEqual(res.priority, ExitPriority.P3_BEHAVIORAL)

    def test_long_below_arm_never_active(self):
        cfg = {"trailing_arm_pct": 0.03, "trailing_pct": 0.02}
        pos = _pos()
        for p in (101.0, 102.0, 102.5):  # MFE 最高 2.5% < 3%
            pos.current_price = p
            self.assertIsNone(trailing_stop(pos, None, None, cfg))
        self.assertFalse(pos.trailing_armed)

    def test_short_arms_then_closes(self):
        cfg = {"trailing_arm_pct": 0.03, "trailing_pct": 0.02}
        pos = _pos(side=Direction.SHORT)
        pos.current_price = 90.0  # 空单盈利 10%
        self.assertIsNone(trailing_stop(pos, None, None, cfg))
        self.assertTrue(pos.trailing_armed)
        self.assertAlmostEqual(pos.trailing_stop_price, 91.8, places=4)  # 90*(1+2%)

        pos.current_price = 92.0  # 反弹跌破跟踪价（空单止损在上方）
        res = trailing_stop(pos, None, None, cfg)
        self.assertIsNotNone(res)
        self.assertEqual(res.action, ExitAction.CLOSE)

    def test_atr_method(self):
        cfg = {"trailing_arm_pct": 0.03, "trailing_method": "atr", "trailing_atr_multiplier": 2.0}
        pos = _pos(atr_pct=0.01)
        pos.current_price = 110.0  # MFE 10%
        trailing_stop(pos, None, None, cfg)
        # ATR 距离 = 100*1%*2 = 2 → 跟踪价 = 110-2 = 108
        self.assertAlmostEqual(pos.trailing_stop_price, 108.0, places=4)


class TestMaxLossStop(unittest.TestCase):
    """P0 最大亏损：按保证金口径，不得随杠杆放大阈值"""

    def test_default_margin_mode_triggers_at_10x_5pct(self):
        # 10x 仓价格反向 5% = 亏 50% 保证金 → 默认阈值 0.5 触发
        pos = _pos(leverage=10.0, unrealized_pnl_pct=-0.05)
        res = max_loss_stop(pos, None, None, {})
        self.assertIsNotNone(res)
        self.assertEqual(res.action, ExitAction.CLOSE)
        self.assertEqual(res.priority, ExitPriority.P0_L0_HARD)

    def test_margin_mode_custom(self):
        pos = _pos(leverage=10.0, unrealized_pnl_pct=-0.03)  # 30% 保证金亏损
        self.assertIsNone(max_loss_stop(pos, None, None, {"max_loss_margin_pct": 0.5}))
        self.assertIsNotNone(max_loss_stop(pos, None, None, {"max_loss_margin_pct": 0.25}))

    def test_legacy_price_mode_leverage_independent(self):
        # 旧口径 max_loss_pct=0.2 指价格变动；10x 反向 5% 不应触发
        pos = _pos(leverage=10.0, unrealized_pnl_pct=-0.05)
        self.assertIsNone(max_loss_stop(pos, None, None, {"max_loss_pct": 0.2}))
        pos.current_price = 80.0
        pos.unrealized_pnl_pct = -0.20
        self.assertIsNotNone(max_loss_stop(pos, None, None, {"max_loss_pct": 0.2}))

    def test_margin_mode_profitable_or_flat_position_never_triggers(self):
        for pnl_pct in (0.0, 0.06, 0.20):
            with self.subTest(pnl_pct=pnl_pct):
                pos = _pos(leverage=3.0, unrealized_pnl_pct=pnl_pct)
                self.assertIsNone(max_loss_stop(pos, None, None, {"max_loss_margin_pct": 0.5}))

    def test_legacy_price_mode_profitable_position_never_triggers(self):
        pos = _pos(leverage=10.0, unrealized_pnl_pct=0.30)
        self.assertIsNone(max_loss_stop(pos, None, None, {"max_loss_pct": 0.2}))

    def test_unconfigured_falls_through_to_price_floor(self):
        """P0 #4 回归：未配置 max_loss_margin_pct / max_loss_pct 时
        不得让价格口径变成死代码。

        场景：1x 杠杆，价格暴跌 30%/40%（<50% 保证金兜底），
        期望：价格口径默认 20% 兜底触发 CLOSE。
        """
        # 1x 杠杆价格跌 30% = 保证金亏 30% < 50% 兜底阈值
        # 当前实现 return None（死代码），修复后应触发价格口径兜底 20%
        for pnl_pct in (-0.30, -0.40):
            with self.subTest(pnl_pct=pnl_pct):
                pos = _pos(leverage=1.0, unrealized_pnl_pct=pnl_pct)
                res = max_loss_stop(pos, None, None, {})
                self.assertIsNotNone(res, f"未配置阈值时，价格跌 {abs(pnl_pct):.0%} 必须触发 CLOSE")
                self.assertEqual(res.action, ExitAction.CLOSE)
                self.assertEqual(res.priority, ExitPriority.P0_L0_HARD)
                self.assertEqual(res.details.get("mode"), "price")

        # 价格跌 15% < 20% 价格兜底阈值 → 不触发
        pos = _pos(leverage=1.0, unrealized_pnl_pct=-0.15)
        self.assertIsNone(max_loss_stop(pos, None, None, {}))

    def test_unconfigured_margin_default_still_works(self):
        """保证金兜底仍生效：1x 价格跌 60% = 保证金亏 60% >= 50% 兜底"""
        pos = _pos(leverage=1.0, unrealized_pnl_pct=-0.60)
        res = max_loss_stop(pos, None, None, {})
        self.assertIsNotNone(res)
        self.assertEqual(res.action, ExitAction.CLOSE)
        self.assertEqual(res.details.get("mode"), "margin_default")


class TestTakeProfitRR(unittest.TestCase):
    """P2 止盈 RR：风险距离须与止损口径一致"""

    def test_rr_with_atr_stop(self):
        cfg = {"tp_method": "rr", "rr_ratio": 2.0, "stop_method": "atr", "atr_stop_multiplier": 2.0}
        pos = _pos(atr_pct=0.05)  # ATR 止损距离 = 100*5%*2 = 10
        # RR 止盈距离 = 10*2 = 20 → 价格 ≥120 触发
        pos.current_price = 115.0
        self.assertIsNone(take_profit_barrier(pos, None, None, cfg))
        pos.current_price = 120.0
        res = take_profit_barrier(pos, None, None, cfg)
        self.assertIsNotNone(res)
        self.assertEqual(res.action, ExitAction.REDUCE)

    def test_rr_with_pct_stop(self):
        cfg = {"tp_method": "rr", "rr_ratio": 2.0, "stop_method": "pct", "stop_loss_pct": 0.03}
        pos = _pos()
        pos.current_price = 105.0
        self.assertIsNone(take_profit_barrier(pos, None, None, cfg))
        pos.current_price = 106.0  # 3%*2=6%
        self.assertIsNotNone(take_profit_barrier(pos, None, None, cfg))

    def test_rr_default_matches_atr_stop(self):
        # 未指定 stop_method 时默认与止损屏障一致（atr）
        cfg = {"tp_method": "rr", "rr_ratio": 2.0}
        pos = _pos(atr_pct=0.02)  # ATR 距离 100*2%*2=4 → 止盈 8%
        pos.current_price = 107.0
        self.assertIsNone(take_profit_barrier(pos, None, None, cfg))
        pos.current_price = 108.0
        self.assertIsNotNone(take_profit_barrier(pos, None, None, cfg))


class TestP1NotInChain(unittest.TestCase):
    """A9：P1 价值-风险不进 EXIT 执行链"""

    def test_exit_rules_exclude_p1(self):
        reg = RuleRegistry()
        register_default_exit_rules(reg, {})
        names = [r.name for r in reg.get_enabled_rules(RuleCategory.EXIT)]
        self.assertEqual(len(names), 7)
        for n in names:
            self.assertNotIn("value_risk", n)
            self.assertNotIn("l1", n)


if __name__ == "__main__":
    unittest.main(verbosity=2)
