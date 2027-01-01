"""交易器执行周度 release allocation + risk_* 参数的纯策略层。

与研究回测共用 ``risk_replay_policy.evaluate_replay_rules``，但生产执行时：

- 关闭研究用宏观 Fib 开关和数据质量门（这两类由生产既有风险/槽位链路负责，避免双闸门）；
- 只消费标的层热度/深度/时间释放产生的尺寸、网格、层数和 profile 提示；
- 任何输入缺失/异常都回落到“不额外收紧”的基线，不能阻断交易主链路；
- 模式由周度 allocation 决定，连续 ``risk_*`` 参数由 active_params.json 提供。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from risk_replay_policy import (
    HORIZON_MEDIUM,
    HORIZON_SHORT,
    HORIZON_STRUCTURAL,
    ReplayRuleConfig,
    config_from_optimized_params,
    infer_bar_ms,
    normalize_release_mode,
    window_features,
)

RISK_LAYER_MODE_ENV = "V15_RELEASE_LAYER_MODE"
VALID_EXECUTION_MODES = ("off", "shadow", "enforce")
DEFAULT_EXECUTION_MODE = "enforce"
MAX_SPACING_MULT = 3.0


def normalize_execution_mode(value: Any, *, default: str = DEFAULT_EXECUTION_MODE) -> str:
    mode = str(value or "").strip().lower()
    return mode if mode in VALID_EXECUTION_MODES else default


def read_active_risk_params(path: str | Path) -> dict[str, Any]:
    """从优化器 active_params.json 读取 risk_* 参数；文件缺失/损坏时返回空 dict。"""

    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    params = payload.get("params") if isinstance(payload, Mapping) else None
    if not isinstance(params, Mapping):
        return {}
    return {
        str(key): value
        for key, value in params.items()
        if str(key).startswith("risk_") and value is not None
    }


def closed_daily_rows(
    rows: Sequence[Mapping[str, Any]],
    decision_ms: int,
    *,
    bar_ms: Optional[int] = None,
) -> list[Mapping[str, Any]]:
    period_ms = int(bar_ms or infer_bar_ms(rows) or 24 * 3_600_000)
    return [
        row
        for row in rows
        if isinstance(row, Mapping)
        and row.get("t") is not None
        and int(row["t"]) + period_ms <= int(decision_ms)
    ]


def evaluate_live_release(
    *,
    coin: str,
    direction: str,
    daily_candles: Sequence[Mapping[str, Any]],
    selected_mode: Optional[str],
    risk_params: Optional[Mapping[str, Any]] = None,
    decision_ms: int,
    asset_class: Optional[str] = None,
    base_config: Optional[ReplayRuleConfig] = None,
) -> dict[str, Any]:
    """计算生产开仓时点的标的层 release 决策与可执行乘数。

    返回的 ``execution`` 始终是安全基线（1.0/None），即使日 K 不足或评估异常也不会抛异常。
    """

    mode = normalize_release_mode(selected_mode)
    baseline_execution = {
        "mode": mode,
        "size_mult": 1.0,
        "spacing_mult": 1.0,
        "max_addons": None,
        "profile_hint": None,
        "horizon_signals": {},
        "reason_codes": [],
        "active": False,
    }
    try:
        rows = closed_daily_rows(daily_candles, decision_ms)
        if not rows:
            return {
                "decision": None,
                "execution": {**baseline_execution, "reason": "no_closed_daily_candle"},
                "risk_params_applied": sorted((risk_params or {}).keys()),
            }

        config = base_config or ReplayRuleConfig(
            enable_quality_gate=False,
            macro_enabled=False,
        )
        # 生产已有数据质量门、宏观/类别预算和槽位策略；release 层只负责标的热度防御。
        config = replace(
            config,
            enable_quality_gate=False,
            macro_enabled=False,
            release_mode=mode,
        )
        if risk_params:
            config = config_from_optimized_params(config, risk_params)
            config = replace(
                config,
                enable_quality_gate=False,
                macro_enabled=False,
                release_mode=mode,
            )

        end_index = len(rows) - 1
        windows = {
            horizon: window_features(rows, end_index=end_index, window=horizon)
            for horizon in (HORIZON_SHORT, HORIZON_MEDIUM, HORIZON_STRUCTURAL)
        }

        # 延迟导入避免模块循环；evaluate_replay_rules 仍由 risk_replay_policy 提供。
        from risk_replay_policy import evaluate_replay_rules

        decision = evaluate_replay_rules(
            direction=direction,
            asset_class=asset_class or "crypto",
            leader_features=None,
            coin_risk={},
            coin_windows=windows,
            config=config,
        )

        size_mult = float(decision.get("size_mult") or 1.0)
        size_mult = max(0.05, min(1.0, size_mult))
        spacing_mult = float(decision.get("addon_spacing_mult") or 1.0)
        spacing_mult = max(1.0, min(MAX_SPACING_MULT, spacing_mult))
        max_addons = decision.get("max_addons")
        if max_addons is not None:
            max_addons = max(0, int(max_addons))
        profile_hint = decision.get("profile_hint")

        heat_codes = list(decision.get("heat_reason_codes") or [])
        execution = {
            "mode": mode,
            "size_mult": size_mult,
            "spacing_mult": spacing_mult,
            "max_addons": max_addons,
            "profile_hint": profile_hint,
            "horizon_signals": decision.get("horizon_signals") or {},
            "reason_codes": heat_codes,
            "release_reason_codes": decision.get("release_reason_codes") or [],
            "active": bool(
                size_mult < 0.999 or spacing_mult > 1.001 or max_addons is not None or profile_hint
            ),
        }
        return {
            "decision": decision,
            "execution": execution,
            "config": {
                "gain20_threshold": config.gain20_threshold,
                "gain50_threshold": config.gain50_threshold,
                "gain120_threshold": config.gain120_threshold,
                "heat_size_mult": config.heat_size_mult,
                "heat_spacing_mult": config.heat_spacing_mult,
                "heat_max_addons": config.heat_max_addons,
                "release_mode": config.release_mode,
            },
            "risk_params_applied": sorted((risk_params or {}).keys()),
        }
    except Exception as exc:  # 执行层 fail-open：不能因研究/审计规则异常阻断实盘。
        return {
            "decision": None,
            "execution": {
                **baseline_execution,
                "reason": "evaluation_error",
                "error": str(exc)[:300],
            },
            "risk_params_applied": sorted((risk_params or {}).keys()),
        }


def effective_max_addons(*values: Optional[int], global_max: int) -> int:
    """对全局层数、Phase D/AI 层数和 release 层数取最小，并钳制到 [0, global_max]。"""

    limit = int(global_max)
    for value in values:
        if value is None:
            continue
        try:
            limit = min(limit, int(value))
        except (TypeError, ValueError):
            continue
    return max(0, min(int(global_max), limit))
