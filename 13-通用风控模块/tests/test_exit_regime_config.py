#!/usr/bin/env python3
"""13 域离场 regime 参数加载测试
===============================
覆盖 Task 2（SPEC AC-3）：
  1. merge_regime_config 按 regime 深度合并覆盖层，不污染基础配置
  2. ExitEngine.check / RiskEngine.check_exit 传入 exit_regime 时走对应参数集
  3. param_center（参数 provider）不可用时 fail-open 回退本地默认
"""

import copy
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core.context import Direction, ExitAction, PositionState  # noqa: E402
from core.engine import RiskEngine  # noqa: E402
from core.exit_engine import (  # noqa: E402
    ExitEngine,
    merge_regime_config,
    resolve_regime_config,
)
from core.registry import RuleRegistry  # noqa: E402
from rules.exit_rules import register_default_exit_rules  # noqa: E402


def _long(entry: float, current: float, atr_pct: float = 0.02, age: float = 0.0) -> PositionState:
    upl = (current - entry) / entry
    return PositionState(
        coin="BTC",
        side=Direction.LONG,
        entry_price=entry,
        current_price=current,
        atr_pct=atr_pct,
        position_age_sec=age,
        unrealized_pnl_pct=upl,
        leverage=1.0,
    )


_BASE_CONFIG = {
    "stop_loss_barrier": {"stop_method": "atr", "atr_stop_multiplier": 2.0},
    "exit_regimes": {
        "trend": {"stop_loss_barrier": {"atr_stop_multiplier": 5.0}},
        "chop": {"stop_loss_barrier": {"atr_stop_multiplier": 2.0}},
    },
}


class TestMergeRegimeConfig(unittest.TestCase):
    def test_trend_override_applied(self):
        merged = merge_regime_config(_BASE_CONFIG, "trend")
        self.assertEqual(merged["stop_loss_barrier"]["atr_stop_multiplier"], 5.0)

    def test_chop_and_unknown_use_base(self):
        self.assertEqual(
            merge_regime_config(_BASE_CONFIG, "chop")["stop_loss_barrier"]["atr_stop_multiplier"],
            2.0,
        )
        self.assertEqual(
            merge_regime_config(_BASE_CONFIG, None)["stop_loss_barrier"]["atr_stop_multiplier"], 2.0
        )
        self.assertEqual(
            merge_regime_config(_BASE_CONFIG, "default")["stop_loss_barrier"][
                "atr_stop_multiplier"
            ],
            2.0,
        )

    def test_base_not_mutated(self):
        base = copy.deepcopy(_BASE_CONFIG)
        merge_regime_config(base, "trend")
        self.assertEqual(base["stop_loss_barrier"]["atr_stop_multiplier"], 2.0)
        self.assertEqual(
            base["exit_regimes"]["trend"]["stop_loss_barrier"]["atr_stop_multiplier"], 5.0
        )

    def test_deep_merge_preserves_other_keys(self):
        merged = merge_regime_config(_BASE_CONFIG, "trend")
        self.assertEqual(merged["stop_loss_barrier"]["stop_method"], "atr")


class TestExitEngineRegime(unittest.TestCase):
    def _engine(self) -> ExitEngine:
        reg = RuleRegistry()
        register_default_exit_rules(reg)
        return ExitEngine(reg, copy.deepcopy(_BASE_CONFIG))

    def test_trend_wider_stop_does_not_trigger(self):
        engine = self._engine()
        pos = _long(100, 95)  # 5% drop; default 2xATR(2%) => stop 96 => would CLOSE
        r_chop = engine.check(pos, exit_regime="chop")
        r_trend = engine.check(pos, exit_regime="trend")  # 5xATR => stop 90 => HOLD
        self.assertEqual(r_chop.action, ExitAction.CLOSE)
        self.assertEqual(r_trend.action, ExitAction.HOLD)

    def test_no_regime_uses_base(self):
        engine = self._engine()
        pos = _long(100, 95)
        r = engine.check(pos)  # exit_regime=None → base (2.0) → CLOSE
        self.assertEqual(r.action, ExitAction.CLOSE)


class TestRiskEngineForwardsRegime(unittest.TestCase):
    def test_check_exit_forwards_exit_regime(self):
        engine = RiskEngine({"exit": copy.deepcopy(_BASE_CONFIG)})
        engine.register_default_rules()
        pos = _long(100, 95)
        self.assertEqual(engine.check_exit(pos, exit_regime="chop").action, ExitAction.CLOSE)
        self.assertEqual(engine.check_exit(pos, exit_regime="trend").action, ExitAction.HOLD)


class TestResolveRegimeConfigFailOpen(unittest.TestCase):
    def test_param_provider_failure_falls_back_to_local(self):
        def boom(symbol, regime):
            raise RuntimeError("param_center down")

        merged = resolve_regime_config("BTC", "trend", _BASE_CONFIG, param_provider=boom)
        # 回退到本地合并：trend 覆盖生效
        self.assertEqual(merged["stop_loss_barrier"]["atr_stop_multiplier"], 5.0)

    def test_param_provider_override_used_when_available(self):
        def provider(symbol, regime):
            return {"stop_loss_barrier": {"atr_stop_multiplier": 9.0, "stop_method": "atr"}}

        merged = resolve_regime_config("BTC", "trend", _BASE_CONFIG, param_provider=provider)
        self.assertEqual(merged["stop_loss_barrier"]["atr_stop_multiplier"], 9.0)

    def test_no_provider_uses_local(self):
        merged = resolve_regime_config("BTC", "trend", _BASE_CONFIG)
        self.assertEqual(merged["stop_loss_barrier"]["atr_stop_multiplier"], 5.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
