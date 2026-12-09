"""PM 质量门槛：薄盘/低深度/方向不一致时降级，禁止单独裁决方向。"""

from __future__ import annotations

from typing import Any

MAX_SPREAD = 0.05
MIN_DEPTH_USD = 5_000.0
MIN_VOLUME_24H = 10_000.0
MIN_AGREEMENT = 0.6
QUALITY_FLOOR = 0.6
WEIGHTS = {"spread": 0.3, "depth_usd": 0.25, "volume_24h": 0.2, "market_agreement": 0.25}


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def score_pm(
    spread: Any,
    depth_usd: Any,
    volume_24h: Any,
    market_agreement: Any,
) -> dict[str, Any]:
    raw = {
        "spread": _num(spread),
        "depth_usd": _num(depth_usd),
        "volume_24h": _num(volume_24h),
        "market_agreement": _num(market_agreement),
    }
    missing = [name for name, value in raw.items() if value is None]
    hard_fail: list[str] = []
    parts: dict[str, float] = {}

    if raw["spread"] is None:
        parts["spread"] = 0.0
    else:
        parts["spread"] = _clamp(1.0 - raw["spread"] / MAX_SPREAD)
        if raw["spread"] > MAX_SPREAD:
            hard_fail.append("spread")
    if raw["depth_usd"] is None:
        parts["depth_usd"] = 0.0
    else:
        parts["depth_usd"] = _clamp(raw["depth_usd"] / MIN_DEPTH_USD)
        if raw["depth_usd"] < MIN_DEPTH_USD:
            hard_fail.append("depth_usd")
    if raw["volume_24h"] is None:
        parts["volume_24h"] = 0.0
    else:
        parts["volume_24h"] = _clamp(raw["volume_24h"] / MIN_VOLUME_24H)
        if raw["volume_24h"] < MIN_VOLUME_24H:
            hard_fail.append("volume_24h")
    if raw["market_agreement"] is None:
        parts["market_agreement"] = 0.0
    else:
        parts["market_agreement"] = _clamp((raw["market_agreement"] - 0.5) / 0.5)
        if raw["market_agreement"] < MIN_AGREEMENT:
            hard_fail.append("market_agreement")

    score = sum(WEIGHTS[name] * parts[name] for name in WEIGHTS)
    grade = "ok" if (score >= QUALITY_FLOOR and not hard_fail) else "degraded"
    return {
        "score": round(score, 6),
        "grade": grade,
        "factors": {
            "parts": {name: round(value, 6) for name, value in parts.items()},
            "missing": missing,
            "hard_fail": hard_fail,
        },
    }


__all__ = ["QUALITY_FLOOR", "score_pm"]
