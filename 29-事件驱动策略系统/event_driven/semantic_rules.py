"""金融语义校验：方向必须符合事件类型的基础语义，否则不得作为 veto 方向。"""

from __future__ import annotations

from typing import Any

# (event_type, bucket) -> {stance: 允许方向}
DEFAULT_RULES: dict[tuple[str, str], dict[str, str]] = {
    ("fomc", "us_equity_growth"): {"hawkish": "short", "dovish": "long", "neutral": "neutral"},
    ("fomc", "us_equity_value"): {"hawkish": "short", "dovish": "long", "neutral": "neutral"},
    ("fomc", "precious_metal"): {"hawkish": "short", "dovish": "long"},
    ("fomc", "us_treasury"): {"hawkish": "short", "dovish": "long"},
    ("cpi", "us_equity_growth"): {"hot": "short", "cool": "long"},
    ("cpi", "precious_metal"): {"hot": "long", "cool": "short"},
    ("nfp", "us_equity_growth"): {"strong": "short", "weak": "long"},
}


def check_direction(
    event_type: Any,
    bucket: Any,
    direction: Any,
    *,
    stance: Any,
    rules: dict[tuple[str, str], dict[str, str]] | None = None,
) -> str:
    """返回 pass / fail / skipped；缺失规则或 stance 时 skipped（不阻断但记审计）。"""
    table = rules if rules is not None else DEFAULT_RULES
    mapping = table.get((str(event_type or ""), str(bucket or "")))
    if not mapping or stance is None:
        return "skipped"
    allowed = mapping.get(str(stance))
    if allowed is None:
        return "skipped"
    return "pass" if str(direction) == allowed else "fail"


__all__ = ["DEFAULT_RULES", "check_direction"]
