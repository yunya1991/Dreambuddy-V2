"""veto_shadow — veto 级影子对照（规则 vs M1 模型）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §7.2；REVIEW-SPEC-29赛道层 P0
     「准入指标依赖未开仓订单的影子价格」缺口。

职责：
    * ``decide``：把「规则方向/强度」与「模型 up 概率」压成对多/空持仓的
      would_block / would_close 布尔意图（纯计算，不改任何真实状态）；
    * ``compare``：在事后收益已知的样本上，汇总规则/模型/交集/并集的拦截胜率、
      误拦率与误平成本，回答「模型是否真的优于规则」。

阈值是**先验**，不是准入结论：
    * 规则：强度 ≥ ``on`` 拦反向仓，≥ ``close_on`` 平反向仓（与 gate 默认对齐）；
    * 模型：p_up ≥ 0.5+margin 视为看多、≤ 0.5-margin 视为看空；
      平仓档用更大的 ``close_margin``，具体数值待回放标定。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

__all__ = [
    "MODEL_BLOCK_MARGIN",
    "MODEL_CLOSE_MARGIN",
    "RULE_CLOSE_ON",
    "RULE_ON",
    "compare",
    "decide",
]

RULE_ON = 0.75
RULE_CLOSE_ON = 0.85
MODEL_BLOCK_MARGIN = 0.05
MODEL_CLOSE_MARGIN = 0.15

_SIDES = ("long", "short")
_POLICIES = ("rule", "model", "both", "either")


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def decide(
    bucket: str,
    *,
    rule_direction: str,
    rule_strength: float,
    p_up: float,
    on: float = RULE_ON,
    close_on: float = RULE_CLOSE_ON,
    model_block_margin: float = MODEL_BLOCK_MARGIN,
    model_close_margin: float = MODEL_CLOSE_MARGIN,
) -> dict:
    """单桶规则/模型的拦截与平仓意图（对多/空两侧分别给出）。"""
    direction = str(rule_direction or "")
    strength = _to_float(rule_strength)
    probability = _to_float(p_up, 0.5)

    rule_block_long = direction == "short" and strength >= on
    rule_block_short = direction == "long" and strength >= on
    rule_close_long = direction == "short" and strength >= close_on
    rule_close_short = direction == "long" and strength >= close_on

    model_block_long = probability <= 0.5 - model_block_margin
    model_block_short = probability >= 0.5 + model_block_margin
    model_close_long = probability <= 0.5 - model_close_margin
    model_close_short = probability >= 0.5 + model_close_margin

    return {
        "bucket": str(bucket),
        "rule_direction": direction,
        "rule_strength": round(strength, 6),
        "p_up": round(probability, 6),
        "rule": {
            "block_long": rule_block_long,
            "block_short": rule_block_short,
            "close_long": rule_close_long,
            "close_short": rule_close_short,
        },
        "model": {
            "direction": "long" if probability >= 0.5 else "short",
            "block_long": model_block_long,
            "block_short": model_block_short,
            "close_long": model_close_long,
            "close_short": model_close_short,
        },
    }


def _side_correct(side: str, forward_return: float) -> bool:
    """拦截/平掉该侧持仓是否「拦对了」：多仓怕跌，空仓怕涨。"""
    return forward_return < 0.0 if side == "long" else forward_return > 0.0


def _policy_flag(decision: Mapping[str, Any], kind: str, policy: str, side: str) -> bool:
    key = f"{kind}_{side}"
    rule = bool((decision.get("rule") or {}).get(key))
    model = bool((decision.get("model") or {}).get(key))
    if policy == "rule":
        return rule
    if policy == "model":
        return model
    if policy == "both":
        return rule and model
    return rule or model


def _summarize(items: list[tuple[float, bool, float]]) -> dict:
    """items = [(|forward_return|, correct, close_cost)], close_cost 仅平仓档用。"""
    n = len(items)
    hits = sum(1 for _, correct, _ in items if correct)
    saved = [magnitude for magnitude, correct, _ in items if correct]
    missed = [magnitude for magnitude, correct, _ in items if not correct]
    cost_paid = sum(cost for _, _, cost in items)
    total_saved = sum(saved)
    total_missed = sum(missed)
    return {
        "n": n,
        "hits": hits,
        "hit_rate": round(hits / n, 6) if n else None,
        "false_block_rate": round((n - hits) / n, 6) if n else None,
        "avg_saved": round(total_saved / len(saved), 6) if saved else 0.0,
        "avg_missed": round(total_missed / len(missed), 6) if missed else 0.0,
        "net": round(total_saved - total_missed, 8),
        "cost_paid": round(cost_paid, 8),
        "net_after_cost": round(total_saved - total_missed - cost_paid, 8),
    }


def compare(
    records: Iterable[Mapping[str, Any]],
    *,
    on: float = RULE_ON,
    close_on: float = RULE_CLOSE_ON,
    model_block_margin: float = MODEL_BLOCK_MARGIN,
    model_close_margin: float = MODEL_CLOSE_MARGIN,
) -> dict:
    """在带事后收益的样本上比较 rule/model/both/either 四套 veto 策略。

    每条 record 需含 ``rule_direction`` / ``rule_strength`` / ``p_up`` /
    ``forward_return``，可选 ``close_cost``（缺省 0）。对多/空两侧分别判断
    「如果持有该侧仓位，是否会被拦/被平」，因此不依赖真实持仓方向。
    """
    rows = [row for row in records or [] if isinstance(row, Mapping)]
    decisions = [
        decide(
            str(row.get("asset_class") or row.get("bucket") or ""),
            rule_direction=str(row.get("rule_direction") or ""),
            rule_strength=_to_float(row.get("rule_strength")),
            p_up=_to_float(row.get("p_up"), 0.5),
            on=on,
            close_on=close_on,
            model_block_margin=model_block_margin,
            model_close_margin=model_close_margin,
        )
        for row in rows
    ]

    policies: dict[str, dict[str, Any]] = {}
    for policy in _POLICIES:
        block_items: list[tuple[float, bool, float]] = []
        close_items: list[tuple[float, bool, float]] = []
        for row, decision in zip(rows, decisions, strict=False):
            forward_return = _to_float(row.get("forward_return"))
            close_cost = max(0.0, _to_float(row.get("close_cost")))
            magnitude = abs(forward_return)
            for side in _SIDES:
                correct = _side_correct(side, forward_return)
                if _policy_flag(decision, "block", policy, side):
                    block_items.append((magnitude, correct, 0.0))
                if _policy_flag(decision, "close", policy, side):
                    close_items.append((magnitude, correct, close_cost))
        policies[policy] = {
            "block": _summarize(block_items),
            "close": _summarize(close_items),
        }

    return {
        "n_rows": len(rows),
        "thresholds": {
            "rule_on": on,
            "rule_close_on": close_on,
            "model_block_margin": model_block_margin,
            "model_close_margin": model_close_margin,
            "model_block_probs": [0.5 - model_block_margin, 0.5 + model_block_margin],
            "model_close_probs": [0.5 - model_close_margin, 0.5 + model_close_margin],
        },
        "policies": policies,
    }
