"""
事后离场层 (ExitEngine)
========================
持仓风控与离场决策 — 决定何时离场。

四大优先级（与经典离场系统对齐）：
    P0 - L0 安全硬退出（永远一票否决）
    P1 - L1/L2 价值-风险评估（**建议层，不自动驱动平仓**）
    P2 - Triple Barrier（三重屏障）
    P3 - 执行层行为约束
"""

import copy
from typing import Any, Callable, Dict, List, Optional

from .context import (
    ExitAction,
    ExitPriority,
    ExitResult,
    MarketSnapshot,
    PositionState,
    RiskContext,
)
from .registry import RuleCategory, RuleRegistry

# ---------------------------------------------------------------------------
# regime 感知配置合并（SPEC AC-3 / Task 2）
# ---------------------------------------------------------------------------
#
# 离场参数按 regime（trend / chop / default）分三套。基础配置中用
# ``exit_regimes`` 子树声明各 regime 的覆盖层，结构与基础配置同构（按规则
# 名分子树），例如::
#
#     {
#       "stop_loss_barrier": {"atr_stop_multiplier": 2.0},
#       "exit_regimes": {
#         "trend": {"stop_loss_barrier": {"atr_stop_multiplier": 5.0}},
#         "chop":  {"stop_loss_barrier": {"atr_stop_multiplier": 2.0}},
#       }
#     }
#
# 合并只做字段投影与覆盖，不重算任何统计量（对齐经验 100030491）。


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """递归深合并 override 到 base 的副本，不修改入参。"""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def merge_regime_config(
    base: Optional[Dict[str, Any]],
    regime: Optional[str],
) -> Dict[str, Any]:
    """返回 regime 覆盖层合并后的离场配置；regime 为空/未知/无覆盖时返回基础副本。

    永不抛错，永不修改 base。
    """
    if not base:
        return {}
    if not regime or regime == "default":
        return copy.deepcopy(base)
    override = (base.get("exit_regimes") or {}).get(regime)
    if not override:
        return copy.deepcopy(base)
    return _deep_merge(base, override)


# 参数 provider 契约：(symbol, regime) -> 该 regime 的参数覆盖 dict（按规则子树）。
# 失败/返回非 dict 时由 resolve_regime_config 静默回退本地配置。
RegimeParamProvider = Callable[[str, str], Dict[str, Any]]


def resolve_regime_config(
    symbol: str,
    regime: Optional[str],
    base: Optional[Dict[str, Any]],
    param_provider: Optional[RegimeParamProvider] = None,
) -> Dict[str, Any]:
    """解析某 symbol 在某 regime 下的离场参数集。

    优先使用 param_provider（如 param_center），其返回覆盖在本地合并结果之上；
    provider 缺失或抛错 → 回退本地 ``merge_regime_config``。永不抛错（NFR-6）。
    """
    local = merge_regime_config(base, regime)
    if param_provider is None:
        return local
    try:
        override = param_provider(symbol, regime or "default")
        if isinstance(override, dict):
            return _deep_merge(local, override)
    except Exception:
        pass
    return local


class ExitEngine:
    """事后离场引擎

    对持仓进行持续的风险监控和离场决策，确保盈利最大化、亏损最小化。

    四层离场体系（按优先级执行，高优先级优先触发）：
        P0 - 安全硬退出：最大持仓时间、最大亏损、强平缓冲、周线反转
        P1 - 价值-风险评估：建议层（REDUCE/RAISE_TP 提示），**不在 check() 链内**，
             依据硬约束 A9 不自动驱动平仓，由上层读取 l1_assessor 结果决策
        P2 - 三重屏障：止损屏障、止盈屏障、时间屏障
        P3 - 行为约束：跟踪止损、分批减仓、冷却机制

    使用方式：
        engine = ExitEngine(registry, config)
        result = engine.check(position, market, context)
        if result.action == ExitAction.CLOSE:
            # 平仓
    """

    def __init__(
        self,
        registry: Optional[RuleRegistry] = None,
        config: Optional[Dict[str, Any]] = None,
        param_provider: Optional[Any] = None,
    ):
        self.registry = registry if registry is not None else RuleRegistry()
        self.config = config or {}
        self.param_provider = param_provider

    def check(
        self,
        position: PositionState,
        market: Optional[MarketSnapshot] = None,
        context: Optional[RiskContext] = None,
        extra: Optional[Dict[str, Any]] = None,
        exit_regime: Optional[str] = None,
    ) -> ExitResult:
        """离场决策检查

        按优先级（P0→P3）执行所有启用的离场规则，返回最高优先级的离场动作。

        Args:
            position: 持仓状态
            market: 市场快照
            context: 风控上下文
            extra: 额外参数
            exit_regime: 离场 regime（"trend" / "chop" / None）。传入时按 regime
                加载对应参数集（见 ``merge_regime_config``）；None 用基础默认。

        Returns:
            ExitResult 离场决策结果
        """
        extra = extra or {}
        if self.param_provider is not None and hasattr(self.param_provider, "for_position"):
            effective_config = merge_regime_config(self.config, exit_regime)
            try:
                override = self.param_provider.for_position(position, exit_regime)
                if isinstance(override, dict):
                    effective_config = _deep_merge(effective_config, override)
            except Exception:
                pass
        else:
            effective_config = resolve_regime_config(
                position.coin, exit_regime, self.config, param_provider=self.param_provider
            )
        best_result = ExitResult(action=ExitAction.HOLD, reason="")

        priority_order = [  # noqa: F841
            ExitPriority.P0_L0_HARD,
            ExitPriority.P1_VALUE_RISK,
            ExitPriority.P2_TRIPLE_BARRIER,
            ExitPriority.P3_BEHAVIORAL,
        ]

        rules = self.registry.get_enabled_rules(RuleCategory.EXIT)

        for rule_info in rules:
            handler = self.registry.get_handler(rule_info.name)
            if not handler:
                continue

            rule_config = effective_config.get(rule_info.name, {})

            try:
                result = handler(
                    position=position,
                    market=market,
                    context=context,
                    config=rule_config,
                    extra=extra,
                )

                if not result or result.action == ExitAction.HOLD:
                    continue

                # 标记触发规则名：上层据此做「按信号状态位」去重（同一信号只执行一次）
                if isinstance(getattr(result, "details", None), dict):
                    result.details.setdefault("rule_name", rule_info.name)

                # best_result 初值为 HOLD，其 priority 默认也是 P3；若只比较优先级，
                # P3 规则（trailing_stop）的 CLOSE 会被 HOLD 吞掉而永不生效。
                # 因此 HOLD 视为最低优先，任何非 HOLD 结果都应被采纳。
                if best_result.action == ExitAction.HOLD or self._is_higher_priority(
                    result.priority, best_result.priority
                ):
                    best_result = result

                if result.priority == ExitPriority.P0_L0_HARD:
                    break

            except Exception:
                continue

        return best_result

    def check_batch(
        self,
        positions: List[PositionState],
        market_map: Optional[Dict[str, MarketSnapshot]] = None,
        context: Optional[RiskContext] = None,
        exit_regime: Optional[str] = None,
    ) -> Dict[str, ExitResult]:
        """批量检查多个持仓

        Args:
            exit_regime: 离场 regime，透传给 ``check``（见 ``merge_regime_config``）；
                None 用基础默认参数集。
        """
        results = {}
        market_map = market_map or {}

        for position in positions:
            market = market_map.get(position.coin)
            results[position.coin] = self.check(position, market, context, exit_regime=exit_regime)

        return results

    def _is_higher_priority(self, p1: ExitPriority, p2: ExitPriority) -> bool:
        """判断p1是否比p2优先级高"""
        priority_order = {
            ExitPriority.P0_L0_HARD: 0,
            ExitPriority.P1_VALUE_RISK: 1,
            ExitPriority.P2_TRIPLE_BARRIER: 2,
            ExitPriority.P3_BEHAVIORAL: 3,
        }
        return priority_order.get(p1, 99) < priority_order.get(p2, 99)

    def calculate_stop_loss_price(
        self,
        position: PositionState,
        method: str = "atr",
    ) -> float:
        """计算止损价格

        Args:
            position: 持仓状态
            method: 止损方法 ('atr' | 'pct' | 'fixed')

        Returns:
            止损价格
        """
        if method == "pct":
            stop_pct = self.config.get("stop_loss_pct", 0.03)
            if position.is_long:
                return position.entry_price * (1 - stop_pct)
            else:
                return position.entry_price * (1 + stop_pct)

        if method == "atr":
            atr_mult = self.config.get("atr_stop_multiplier", 2.0)
            atr_value = position.entry_price * position.atr_pct
            if position.is_long:
                return position.entry_price - atr_value * atr_mult
            else:
                return position.entry_price + atr_value * atr_mult

        return position.entry_price * 0.97

    def calculate_take_profit_price(
        self,
        position: PositionState,
        method: str = "rr",
    ) -> float:
        """计算止盈价格

        Args:
            position: 持仓状态
            method: 止盈方法 ('rr' | 'pct' | 'atr')

        Returns:
            止盈价格
        """
        if method == "pct":
            tp_pct = self.config.get("take_profit_pct", 0.06)
            if position.is_long:
                return position.entry_price * (1 + tp_pct)
            else:
                return position.entry_price * (1 - tp_pct)

        if method == "rr":
            rr_ratio = self.config.get("rr_ratio", 2.0)
            stop_price = self.calculate_stop_loss_price(position)
            stop_distance = abs(position.entry_price - stop_price)
            if position.is_long:
                return position.entry_price + stop_distance * rr_ratio
            else:
                return position.entry_price - stop_distance * rr_ratio

        return position.entry_price * 1.03
