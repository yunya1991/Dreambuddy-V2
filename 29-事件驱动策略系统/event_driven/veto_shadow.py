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

# 分块稳定性准入（DIAGNOSIS-29-M1 §15/§16、§17）：把评估窗口按时间等分成 BLOCK_COUNT 块，
# 要求尾部连续 BLOCK_REQUIRED_RUN 块各自满足 n/hit/false 门槛，避免单点区间被
# 样本期单边行情骗过。2026-12-23 用户确认：连续门槛由 3 块降为 2 块。
BLOCK_COUNT = 6
BLOCK_REQUIRED_RUN = 2
BLOCK_MIN_N = 30
BLOCK_TARGET_HIT = 0.55
BLOCK_TARGET_FALSE = 0.45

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


def block_stability(
    records: Iterable[Mapping[str, Any]],
    *,
    blocks: int = BLOCK_COUNT,
    policy: str = "model",
    margin: float = MODEL_BLOCK_MARGIN,
    min_n: int = BLOCK_MIN_N,
    target_hit: float = BLOCK_TARGET_HIT,
    target_false: float = BLOCK_TARGET_FALSE,
    required_run: int = BLOCK_REQUIRED_RUN,
) -> dict:
    """按时间块判定拦截稳定性，要求**尾部连续 N 块**达标（2026-12-23 口径）。

    动机（DIAGNOSIS-29-M1 §15）：单点 valid 选出的 margin 会被样本期单边行情骗过
    （raw 口径 valid hit 0.5756 全过、test 只有 0.3970）。因此准入不再看单一区间，
    而是把评估窗口按时间等分成若干连续块，要求最近 ``required_run`` 块**每块**满足
    ``n ≥ min_n``、``hit ≥ target_hit``、``false ≤ target_false``。

    ``records`` 必须是**时间升序**（调用方按 ``ts`` 排序后传入）。
    """
    rows = [row for row in records or [] if isinstance(row, Mapping)]
    total = len(rows)
    block_count = max(1, int(blocks))
    per_block: list[dict] = []
    if total:
        size = max(1, total // block_count)
        chunks = [rows[i * size : (i + 1) * size] for i in range(block_count - 1)]
        chunks.append(rows[(block_count - 1) * size :])
    else:
        chunks = []

    for index, chunk in enumerate(chunks):
        items: list[tuple[float, bool, float]] = []
        for row in chunk:
            forward_return = _to_float(row.get("forward_return"))
            decision = decide(
                str(row.get("asset_class") or row.get("bucket") or ""),
                rule_direction=str(row.get("rule_direction") or ""),
                rule_strength=_to_float(row.get("rule_strength")),
                p_up=_to_float(row.get("p_up"), 0.5),
                model_block_margin=margin,
                model_close_margin=MODEL_CLOSE_MARGIN,
            )
            for side in _SIDES:
                if _policy_flag(decision, "block", policy, side):
                    items.append((abs(forward_return), _side_correct(side, forward_return), 0.0))
        stats = _summarize(items)
        passed = bool(
            stats["n"] >= min_n
            and (stats["hit_rate"] or 0.0) >= target_hit
            and (stats["false_block_rate"] if stats["n"] else 1.0) <= target_false
        )
        per_block.append(
            {
                "block": index,
                "n_rows": len(chunk),
                "n": stats["n"],
                "hit_rate": stats["hit_rate"],
                "false_block_rate": stats["false_block_rate"],
                "net_after_cost": stats["net_after_cost"],
                "passed": passed,
            }
        )

    run = 0
    for item in reversed(per_block):
        if not item["passed"]:
            break
        run += 1

    return {
        "policy": policy,
        "margin": margin,
        "blocks": block_count,
        "required_run": required_run,
        "consecutive_passed": run,
        "passed": run >= required_run,
        "thresholds": {
            "min_n": min_n,
            "target_hit": target_hit,
            "target_false": target_false,
        },
        "per_block": per_block,
    }
