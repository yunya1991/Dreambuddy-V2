#!/usr/bin/env python3
"""13 域 Chandelier 滚动极值追踪止损测试
=====================================
覆盖 Task 3（SPEC AC-4）：将 trailing_stop 从「全历史峰值 + 固定距离」
升级为 Chandelier 口径：追踪价 = N 期滚动最高/最低 − k×ATR（多）/ + k×ATR（空）。

口径契约（对齐经验 100030491：先选定口径再改代码）：
  - trailing_method == "chandelier" 时启用
  - 滚动极值来源（优先级）：
      1) extra["highs"] / extra["lows"]（调用方提供，最近值在末尾）
      2) position.metadata["_px_window"] 自维护收盘价窗口（追加 current_price，截断到 N）
  - 多：candidate_stop = max(window[-N:]) - k * (current_price * atr_pct)
  - 空：candidate_stop = min(window[-N:]) + k * (current_price * atr_pct)
  - 单调性：多只上移、空只下移
  - 保本 guard：激活后追踪价不越过保本价（多 ≥ entry，空 ≤ entry），避免亏损离场
  - arm 门槛沿用 trailing_arm_pct；窗口为空/数据不足 → fail-open 返回 None（不抛错）
  - 默认 trailing_method 仍为 "pct"，既有行为不变（TR-3.4 回归保护）
"""

import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core.context import Direction, ExitAction, PositionState  # noqa: E402
from rules.exit_rules import trailing_stop  # noqa: E402


def _pos(
    entry: float = 100.0,
    current: float = 100.0,
    atr_pct: float = 0.01,
    side: Direction = Direction.LONG,
) -> PositionState:
    return PositionState(
        coin="BTC",
        side=side,
        entry_price=entry,
        current_price=current,
        atr_pct=atr_pct,
    )


class TestChandelierLong(unittest.TestCase):
    def test_tracks_rolling_high_and_only_moves_up(self):
        cfg = {
            "trailing_method": "chandelier",
            "trailing_arm_pct": 0.0,
            "chandelier_N": 3,
            "chandelier_k": 1.0,
        }
        pos = _pos()

        # Tick1: 高点 105，ATR=1.05 → stop=103.95
        pos.current_price = 105.0
        r = trailing_stop(pos, None, None, cfg, extra={"highs": [100.0, 102.0, 105.0]})
        self.assertIsNone(r)
        self.assertTrue(pos.trailing_armed)
        self.assertAlmostEqual(pos.trailing_stop_price, 103.95, places=4)
        stop_t1 = pos.trailing_stop_price

        # Tick2: 高点 108 → stop 上移到 106.92
        pos.current_price = 108.0
        r = trailing_stop(pos, None, None, cfg, extra={"highs": [102.0, 105.0, 108.0]})
        self.assertIsNone(r)
        self.assertGreater(pos.trailing_stop_price, stop_t1)
        self.assertAlmostEqual(pos.trailing_stop_price, 106.92, places=4)
        stop_t2 = pos.trailing_stop_price

        # Tick3: 滚动高仍 108，价格回落到 106 → 触发 CLOSE；stop 未下移
        pos.current_price = 106.0
        r = trailing_stop(pos, None, None, cfg, extra={"highs": [105.0, 108.0, 106.0]})
        self.assertIsNotNone(r)
        self.assertEqual(r.action, ExitAction.CLOSE)
        self.assertGreaterEqual(pos.trailing_stop_price, stop_t2)


class TestChandelierShort(unittest.TestCase):
    def test_tracks_rolling_low_and_only_moves_down(self):
        cfg = {
            "trailing_method": "chandelier",
            "trailing_arm_pct": 0.0,
            "chandelier_N": 3,
            "chandelier_k": 1.0,
        }
        pos = _pos(side=Direction.SHORT)

        # Tick1: 低点 95，ATR=0.95 → stop=95.95
        pos.current_price = 95.0
        r = trailing_stop(pos, None, None, cfg, extra={"lows": [100.0, 98.0, 95.0]})
        self.assertIsNone(r)
        self.assertAlmostEqual(pos.trailing_stop_price, 95.95, places=4)
        stop_t1 = pos.trailing_stop_price

        # Tick2: 低点 92 → stop 下移到 92.92
        pos.current_price = 92.0
        r = trailing_stop(pos, None, None, cfg, extra={"lows": [98.0, 95.0, 92.0]})
        self.assertIsNone(r)
        self.assertLess(pos.trailing_stop_price, stop_t1)
        self.assertAlmostEqual(pos.trailing_stop_price, 92.92, places=4)
        stop_t2 = pos.trailing_stop_price

        # Tick3: 滚动低仍 92，反弹到 94 → 触发 CLOSE；stop 未上移
        pos.current_price = 94.0
        r = trailing_stop(pos, None, None, cfg, extra={"lows": [95.0, 92.0, 94.0]})
        self.assertIsNotNone(r)
        self.assertEqual(r.action, ExitAction.CLOSE)
        self.assertLessEqual(pos.trailing_stop_price, stop_t2)


class TestChandelierBreakevenGuard(unittest.TestCase):
    def test_below_arm_never_active(self):
        cfg = {
            "trailing_method": "chandelier",
            "trailing_arm_pct": 0.05,
            "chandelier_N": 3,
            "chandelier_k": 1.0,
        }
        pos = _pos()
        pos.current_price = 102.0  # mfe 2% < 5% arm
        r = trailing_stop(pos, None, None, cfg, extra={"highs": [100.0, 101.0, 102.0]})
        self.assertIsNone(r)
        self.assertFalse(pos.trailing_armed)
        self.assertEqual(pos.trailing_stop_price, 0.0)

    def test_breakeven_guard_can_be_disabled_for_true_chandelier_shadow(self):
        cfg = {
            "trailing_method": "chandelier",
            "trailing_arm_pct": 0.01,
            "chandelier_N": 3,
            "chandelier_k": 3.0,
            "chandelier_breakeven_guard": False,
        }
        pos = _pos(atr_pct=0.02)
        pos.current_price = 101.0
        r = trailing_stop(pos, None, None, cfg, extra={"highs": [101.0], "lows": [100.0]})
        self.assertIsNone(r)
        self.assertLess(pos.trailing_stop_price, pos.entry_price)

        pos.current_price = 100.0
        r = trailing_stop(
            pos, None, None, cfg, extra={"highs": [101.0, 100.0], "lows": [100.0, 99.0]}
        )
        self.assertIsNone(r, "关闭保本 guard 后，回到成本价不应直接平仓")
        self.assertLess(pos.trailing_stop_price, pos.entry_price)

        pos.current_price = 94.0
        r = trailing_stop(
            pos, None, None, cfg, extra={"highs": [101.0, 100.0, 94.0], "lows": [100.0, 99.0, 94.0]}
        )
        self.assertIsNotNone(r)
        self.assertIn("candidate_stop_price", r.details)

    def test_stop_floored_at_breakeven_no_loss_trigger(self):
        # k 极大 → candidate 远低于 entry → 保本 floor 把 stop 钉在 entry，
        # 价格在 entry 之上不会被止损（不亏损离场）
        cfg = {
            "trailing_method": "chandelier",
            "trailing_arm_pct": 0.0,
            "chandelier_N": 3,
            "chandelier_k": 20.0,
        }
        pos = _pos(atr_pct=0.01)
        pos.current_price = 105.0
        r = trailing_stop(pos, None, None, cfg, extra={"highs": [100.0, 103.0, 105.0]})
        self.assertIsNone(r)
        self.assertAlmostEqual(pos.trailing_stop_price, 100.0, places=4)  # = entry，保本
        # 回落到 101（仍 > entry）→ 不触发
        pos.current_price = 101.0
        r = trailing_stop(pos, None, None, cfg, extra={"highs": [103.0, 105.0, 101.0]})
        self.assertIsNone(r)


class TestChandelierFailOpen(unittest.TestCase):
    def test_empty_window_returns_none_no_raise(self):
        cfg = {
            "trailing_method": "chandelier",
            "trailing_arm_pct": 0.0,
            "chandelier_N": 3,
            "chandelier_k": 1.0,
        }
        pos = _pos()
        pos.current_price = 105.0
        # 显式空窗口 → fail-open HOLD，不抛错
        r = trailing_stop(pos, None, None, cfg, extra={"highs": []})
        self.assertIsNone(r)

    def test_self_maintained_window_appends_current(self):
        # 不提供 extra 极值 → 用 position.metadata 自维护窗口
        cfg = {
            "trailing_method": "chandelier",
            "trailing_arm_pct": 0.0,
            "chandelier_N": 3,
            "chandelier_k": 1.0,
        }
        pos = _pos(atr_pct=0.01)
        for p in (101.0, 103.0, 105.0):
            pos.current_price = p
            trailing_stop(pos, None, None, cfg)
        win = pos.metadata["_px_window"]
        self.assertEqual(win, [101.0, 103.0, 105.0])
        # 滚动高 105，ATR=1.05 → stop=103.95
        self.assertAlmostEqual(pos.trailing_stop_price, 103.95, places=4)

    def test_window_truncates_to_N(self):
        cfg = {
            "trailing_method": "chandelier",
            "trailing_arm_pct": 0.0,
            "chandelier_N": 2,
            "chandelier_k": 1.0,
        }
        pos = _pos(atr_pct=0.01)
        for p in (100.0, 102.0, 104.0, 106.0):
            pos.current_price = p
            trailing_stop(pos, None, None, cfg)
        self.assertEqual(pos.metadata["_px_window"], [104.0, 106.0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
