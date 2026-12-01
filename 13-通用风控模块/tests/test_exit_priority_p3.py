#!/usr/bin/env python3
"""P3 离场优先级 + regime 缓存 TTL 回归测试
==========================================

Bug 1（P3 被 HOLD 吞掉）：
    ``ExitResult`` 默认 priority = ``P3_BEHAVIORAL``，而 ``ExitEngine.check`` 的
    ``best_result`` 初值也是 HOLD(P3)。旧比较 ``_is_higher_priority(P3, P3)=False``
    导致 **trailing_stop（P3）即使返回 CLOSE 也永远被 HOLD 覆盖**，跟踪止损实盘不生效。
    修复后 HOLD 视为最低优先，任何非 HOLD 结果都应被采纳。

Bug 2（TTL 与每日刷新矛盾）：
    ``CachedRegimeProvider`` 默认 TTL 3600s，而 regime 缓存每日刷新一次 →
    每日仅 1 小时可命中 trend/chop。默认 TTL 改为 86400s（24h）。
"""

import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core import regime_adapter  # noqa: E402
from core.context import Direction, ExitAction, ExitPriority, PositionState  # noqa: E402
from core.exit_engine import ExitEngine  # noqa: E402
from core.registry import RuleRegistry  # noqa: E402
from rules.exit_rules import register_default_exit_rules  # noqa: E402


class TestP3NotSwallowedByHold(unittest.TestCase):
    def _engine(self) -> ExitEngine:
        cfg = {
            "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.025},
            "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.04},
            "max_hold_time": {"max_hold_sec": 10**9},
            "time_barrier": {"time_barrier_sec": 10**9},
        }
        registry = RuleRegistry()
        register_default_exit_rules(registry, {"exit": cfg})
        return ExitEngine(registry, cfg)

    def test_p3_trailing_close_is_returned(self):
        # 多：entry=100, 峰值 110（mfe=10%），已激活；当前 98 低于跟踪止损 → CLOSE
        position = PositionState(
            coin="BTC-USDT-SWAP",
            side=Direction.LONG,
            entry_price=100.0,
            current_price=98.0,
            mfe_pnl_pct=0.10,
            trailing_armed=True,
            trailing_stop_price=99.0,
            leverage=1.0,
        )

        result = self._engine().check(position)

        self.assertEqual(result.action, ExitAction.CLOSE)
        self.assertEqual(result.priority, ExitPriority.P3_BEHAVIORAL)
        # 上层据此做「信号状态位」去重
        self.assertEqual(result.details.get("rule_name"), "trailing_stop")

    def test_hold_still_returned_when_no_rule_fires(self):
        position = PositionState(
            coin="BTC-USDT-SWAP",
            side=Direction.LONG,
            entry_price=100.0,
            current_price=101.0,
            leverage=1.0,
        )

        result = self._engine().check(position)

        self.assertEqual(result.action, ExitAction.HOLD)


class TestRegimeCacheTtlDefault(unittest.TestCase):
    def test_default_ttl_is_24h(self):
        provider = regime_adapter.CachedRegimeProvider(Path("/tmp/not-exist-regime.json"))
        self.assertEqual(provider.ttl_sec, 86400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
