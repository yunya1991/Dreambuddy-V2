"""通用技术风险参数计算层（Martin Risk Params v1）。

职责边界：
- 只做纯计算：输入已收盘 K 线、显式现价、配置和可选的外部周期评估；
- 不访问网络 / DB / 交易所，不读取 V15 仓位或资金分配器；
- 输出透明的锚点、Fib 修复比例、累计涨幅、回撤、均线偏离、数据质量和原因码。

“采用哪套加仓权重、是否拦截开仓”属于 V15 风险调控执行层
（``martin_risk_policy``）的策略决策。本模块仅给出风险带和建议 profile ID，
不包含 envelope / 保证金 / 下单逻辑。
"""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

MARTIN_RISK_SCHEMA = "martin_risk_params.v1"
EVALUATOR_VERSION = "1.0.0"
CYCLE_ASSESSMENT_SCHEMA = "cycle_assessment.v1"

PROFILE_NORMALIZED = "normalized"
PROFILE_BASE22_EQUAL = "base22_equal"
PROFILE_BASE22_PYRAMID = "base22_pyramid"

BAND_LOW = "low"
BAND_MIDDLE = "middle"
BAND_HIGH = "high"
BAND_EXTREME = "extreme"
BAND_UNKNOWN = "unknown"

DEPTH_SHALLOW = "shallow"
DEPTH_MODERATE = "moderate"
DEPTH_DEEP = "deep"
DEPTH_EXTREME = "extreme"

_DAY_MS = 86_400_000
_EPS = 1e-12


@dataclass(frozen=True)
class RiskEvaluatorConfig:
    """风险参数层阈值与数据窗口配置。比例均为小数。"""

    threshold_low: float = 0.382
    threshold_mid: float = 0.5
    threshold_high: float = 0.618
    min_daily_bars: int = 60
    min_weekly_bars: int = 20
    daily_lookback: int = 180
    weekly_min_leg_drawdown: float = 0.20
    depth_moderate_threshold: float = 0.20
    depth_deep_threshold: float = 0.35
    depth_extreme_threshold: float = 0.50
    vol_periods_per_year: int = 365
    stale_after_days: int = 7
    external_anchor_enabled: bool = False
    external_cycle_max_age_hours: float = 72.0
    profile_mapping: Mapping[str, Optional[str]] = field(
        default_factory=lambda: {
            BAND_LOW: PROFILE_NORMALIZED,
            BAND_MIDDLE: PROFILE_BASE22_EQUAL,
            BAND_HIGH: PROFILE_BASE22_PYRAMID,
            BAND_EXTREME: None,
            BAND_UNKNOWN: None,
        }
    )


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def load_risk_evaluator_config() -> RiskEvaluatorConfig:
    """从 ``V15_RISK_*`` 环境变量读取配置；非法值回退默认。"""

    return RiskEvaluatorConfig(
        threshold_low=_env_float("V15_RISK_THRESHOLD_LOW", 0.382),
        threshold_mid=_env_float("V15_RISK_THRESHOLD_MID", 0.5),
        threshold_high=_env_float("V15_RISK_THRESHOLD_HIGH", 0.618),
        min_daily_bars=max(20, _env_int("V15_RISK_MIN_DAILY_BARS", 60)),
        min_weekly_bars=max(2, _env_int("V15_RISK_MIN_WEEKLY_BARS", 20)),
        daily_lookback=max(60, _env_int("V15_RISK_DAILY_LOOKBACK", 180)),
        weekly_min_leg_drawdown=_env_float("V15_RISK_WEEKLY_MIN_LEG_DRAWDOWN", 0.20),
        depth_moderate_threshold=_env_float("V15_RISK_DEPTH_MODERATE", 0.20),
        depth_deep_threshold=_env_float("V15_RISK_DEPTH_DEEP", 0.35),
        depth_extreme_threshold=_env_float("V15_RISK_DEPTH_EXTREME", 0.50),
        vol_periods_per_year=_env_int("V15_RISK_VOL_PERIODS_YEAR", 365),
        stale_after_days=max(2, _env_int("V15_RISK_STALE_AFTER_DAYS", 7)),
        external_anchor_enabled=_env_bool("V15_RISK_EXTERNAL_ANCHOR_ENABLED", False),
        external_cycle_max_age_hours=_env_float("V15_RISK_EXTERNAL_MAX_AGE_HOURS", 72.0),
    )


def _to_ts_ms(raw: Any) -> int:
    try:
        ts = int(float(raw))
    except (TypeError, ValueError):
        return 0
    # OKX returns milliseconds; tolerate seconds-level timestamps in tests/custom feeds.
    return ts * 1000 if ts > 0 and ts < 10_000_000_000 else ts


def _parse_candles(candles: Optional[Sequence[Mapping[str, Any]]]) -> Tuple[List[dict], List[str]]:
    """Normalize, deduplicate and validate OHLC candles.

    Returns ``(rows, error_codes)``. Rows are sorted ascending by timestamp and
    contain float OHLC plus the original timestamp in milliseconds.
    """

    if not candles:
        return [], ["NO_CANDLES"]

    by_ts: Dict[int, dict] = {}
    duplicates = 0
    invalid = False
    for raw in candles:
        if not isinstance(raw, Mapping):
            invalid = True
            continue
        ts = _to_ts_ms(raw.get("t") or raw.get("ts") or raw.get("timestamp"))
        try:
            high = float(raw.get("h") if raw.get("h") is not None else raw.get("high"))
            low = float(raw.get("l") if raw.get("l") is not None else raw.get("low"))
            close = float(raw.get("c") if raw.get("c") is not None else raw.get("close"))
        except (TypeError, ValueError):
            invalid = True
            continue
        if ts <= 0 or not all(math.isfinite(x) and x > 0 for x in (high, low, close)):
            invalid = True
            continue
        if high + _EPS < low or high < close - _EPS or low > close + _EPS:
            invalid = True
            continue
        if ts in by_ts:
            duplicates += 1
        by_ts[ts] = {"t": ts, "h": high, "l": low, "c": close}

    if invalid:
        return [], ["INVALID_OHLC"]
    rows = [by_ts[ts] for ts in sorted(by_ts)]
    if len(rows) < 2:
        return rows, ["INSUFFICIENT_BARS"]
    codes = ["DUPLICATE_TIMESTAMPS_REMOVED"] if duplicates else []
    return rows, codes


def _infer_interval_ms(rows: Sequence[Mapping[str, Any]]) -> Optional[int]:
    if len(rows) < 3:
        return None
    deltas = sorted(
        int(rows[i]["t"]) - int(rows[i - 1]["t"])
        for i in range(1, len(rows))
        if int(rows[i]["t"]) > int(rows[i - 1]["t"])
    )
    if not deltas:
        return None
    return deltas[len(deltas) // 2]


def _closed_rows_as_of(rows: List[dict], as_of_ms: Optional[int]) -> List[dict]:
    """历史回放时排除 as_of 时点尚未收盘的 K 线，避免前视偏差。"""

    if not as_of_ms:
        return rows
    interval = _infer_interval_ms(rows)
    if interval and interval > 0:
        return [row for row in rows if int(row["t"]) + interval <= int(as_of_ms) + 1]
    # 无法推断周期时退化为只取严格早于 as_of 的 K 线。
    return [row for row in rows if int(row["t"]) < int(as_of_ms)]


def _realized_volatility(
    rows: Sequence[Mapping[str, Any]], periods_per_year: int = 365
) -> Tuple[Optional[float], Optional[float]]:
    closes = [float(row["c"]) for row in rows]
    returns: list[float] = []
    for prev, cur in zip(closes, closes[1:], strict=False):
        if prev > 0 and cur > 0:
            returns.append(cur / prev - 1.0)
    if len(returns) < 5:
        return None, None
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    daily_vol = math.sqrt(max(0.0, variance))
    annualized = daily_vol * math.sqrt(max(1, int(periods_per_year)))
    return daily_vol, annualized


def _atr_pct(rows: Sequence[Mapping[str, Any]], period: int = 14) -> Optional[float]:
    if len(rows) < period + 1:
        return None
    true_ranges: list[float] = []
    for idx in range(len(rows) - period, len(rows)):
        high = float(rows[idx]["h"])
        low = float(rows[idx]["l"])
        prev_close = float(rows[idx - 1]["c"])
        true_ranges.append(
            max(
                high - low,
                abs(high - prev_close),
                abs(low - prev_close),
            )
        )
    atr = sum(true_ranges) / period
    last_close = float(rows[-1]["c"])
    return atr / last_close if last_close > 0 else None


def classify_depth(drawdown: Optional[float], config: RiskEvaluatorConfig) -> str:
    if drawdown is None or not math.isfinite(float(drawdown)):
        return BAND_UNKNOWN
    depth = abs(min(0.0, float(drawdown)))
    if depth + _EPS >= config.depth_extreme_threshold:
        return DEPTH_EXTREME
    if depth + _EPS >= config.depth_deep_threshold:
        return DEPTH_DEEP
    if depth + _EPS >= config.depth_moderate_threshold:
        return DEPTH_MODERATE
    return DEPTH_SHALLOW


def _structure_confirmation(
    *,
    rows: Sequence[Mapping[str, Any]],
    anchor_low: float,
    ratio: Optional[float],
    ma200: Optional[float],
    current_price: float,
    config: RiskEvaluatorConfig,
) -> Dict[str, Any]:
    recent = rows[-20:] if rows else []
    recent_low = min((float(row["l"]) for row in recent), default=None)
    fib_reclaimed = (
        ratio is not None and math.isfinite(ratio) and ratio + _EPS >= config.threshold_low
    )
    anchor_low_held = recent_low is not None and recent_low + _EPS >= anchor_low
    higher_low = (
        recent_low is not None and anchor_low > 0 and recent_low >= anchor_low * (1.0 + 0.03)
    )
    ma200_reclaimed = bool(ma200 and current_price >= ma200)
    flags: list[str] = []
    if fib_reclaimed:
        flags.append("FIB_382_RECLAIMED")
    else:
        flags.append("BELOW_FIB_382")
    if ma200 is None:
        flags.append("MA200_UNAVAILABLE")
    elif ma200_reclaimed:
        flags.append("ABOVE_MA200")
    else:
        flags.append("BELOW_MA200")
    if anchor_low_held:
        flags.append("ANCHOR_LOW_HELD")
    else:
        flags.append("ANCHOR_LOW_BROKEN_OR_UNKNOWN")
    if higher_low:
        flags.append("HIGHER_LOW_FORMING")

    return {
        "fib_382_reclaimed": fib_reclaimed,
        "ma200_reclaimed": ma200_reclaimed,
        "anchor_low_held": anchor_low_held,
        "higher_low": higher_low,
        "recent_low_20": recent_low,
        "flags": flags,
    }


def classify_band(
    ratio: Optional[float],
    config: RiskEvaluatorConfig,
    *,
    below_anchor_low: bool = False,
) -> Dict[str, Any]:
    """Map a Fib repair ratio to risk band and profile recommendation."""

    reasons: List[str] = []
    if ratio is None or not math.isfinite(float(ratio)):
        band = BAND_UNKNOWN
        reasons.append("RATIO_UNAVAILABLE")
    elif ratio < config.threshold_low - _EPS:
        band = BAND_LOW
        reasons.append("RATIO_LOW")
    elif ratio < config.threshold_mid - _EPS:
        band = BAND_MIDDLE
        reasons.append("RATIO_MIDDLE")
    elif ratio <= config.threshold_high + _EPS:
        band = BAND_HIGH
        reasons.append("RATIO_HIGH")
    else:
        band = BAND_EXTREME
        reasons.append("RATIO_EXTREME")

    if below_anchor_low:
        reasons.append("BELOW_ANCHOR_LOW")

    mapping = config.profile_mapping or {}
    recommended = mapping.get(band)
    allowed = band != BAND_EXTREME
    if band == BAND_UNKNOWN:
        # The parameter layer has no ratio-based block; execution policy owns unknown handling.
        allowed = True
    return {
        "risk_band": band,
        "recommended_profile": recommended,
        "martin_open_allowed_long": allowed,
        "reason_codes": reasons,
    }


def _empty_result(
    symbol: str,
    config: RiskEvaluatorConfig,
    reasons: List[str],
    *,
    quality: str = "invalid",
    as_of_ms: Optional[int] = None,
    price: Optional[float] = None,
    external_cycle: Optional[dict] = None,
) -> Dict[str, Any]:
    band = BAND_UNKNOWN
    return {
        "schema_version": MARTIN_RISK_SCHEMA,
        "evaluator_version": EVALUATOR_VERSION,
        "symbol": symbol,
        "as_of_ms": as_of_ms,
        "as_of": _iso_utc(as_of_ms),
        "price": price,
        "direction_scope": "long_only_v1",
        "applicable_directions": ["long"],
        "primary_metric": "fib_repair_ratio",
        "ratio": None,
        "ratio_unclamped": None,
        "gain_from_low": None,
        "drawdown_from_high": None,
        "range_position": None,
        "anchor_high": None,
        "anchor_high_ts": None,
        "anchor_low": None,
        "anchor_low_ts": None,
        "anchor_source": "insufficient",
        "daily_ma200": None,
        "distance_to_ma200_pct": None,
        "risk_band": band,
        "risk_type": BAND_UNKNOWN,
        "depth_band": BAND_UNKNOWN,
        "depth_drawdown_pct": None,
        "realized_vol_daily": None,
        "realized_vol_annualized": None,
        "drawdown_vol_normalized": None,
        "atr14_pct": None,
        "drawdown_atr_multiple": None,
        "trend_state": "unknown",
        "structure_confirmation": None,
        "action_tier": BAND_UNKNOWN,
        "recommended_profile": None,
        "martin_open_allowed_long": False,
        "thresholds": [
            config.threshold_low,
            config.threshold_mid,
            config.threshold_high,
        ],
        "reason_codes": reasons,
        "data_quality": quality,
        "stale": False,
        "external_cycle": _external_summary(external_cycle),
        "calculation_ms": None,
    }


def _iso_utc(ts_ms: Optional[int]) -> Optional[str]:
    if not ts_ms:
        return None
    from datetime import datetime, timezone

    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _extremum_after_high(rows: List[dict], high_idx: int) -> Tuple[float, int]:
    after = rows[high_idx + 1 :]
    if not after:
        before = rows[: high_idx + 1]
        low_idx_local = min(range(len(before)), key=lambda i: before[i]["l"])
        low_idx = low_idx_local
        return rows[low_idx]["l"], low_idx
    low_idx_local = min(range(len(after)), key=lambda i: after[i]["l"])
    low_idx = high_idx + 1 + low_idx_local
    return rows[low_idx]["l"], low_idx


def _daily_anchor(rows: List[dict], lookback: int) -> Dict[str, Any]:
    seg = rows[-lookback:]
    offset = len(rows) - len(seg)
    high_idx_local = max(range(len(seg)), key=lambda i: seg[i]["h"])
    high_idx = offset + high_idx_local
    high = rows[high_idx]["h"]
    low, low_idx = _extremum_after_high(rows, high_idx)
    return {
        "anchor_high": high,
        "anchor_high_ts": rows[high_idx]["t"],
        "anchor_low": low,
        "anchor_low_ts": rows[low_idx]["t"],
        "source": "daily_fallback",
        "reason": "DAILY_FALLBACK",
    }


def _weekly_anchor(
    weekly: List[dict],
    daily: List[dict],
    config: RiskEvaluatorConfig,
) -> Optional[Dict[str, Any]]:
    if len(weekly) < config.min_weekly_bars:
        return None

    high_idx = max(range(len(weekly)), key=lambda i: weekly[i]["h"])
    high = weekly[high_idx]["h"]
    after = weekly[high_idx + 1 :]
    if not after:
        return None
    low_idx_local = min(range(len(after)), key=lambda i: after[i]["l"])
    low_idx = high_idx + 1 + low_idx_local
    low = weekly[low_idx]["l"]
    if high <= 0 or (high - low) / high < config.weekly_min_leg_drawdown:
        return None

    high_ts = weekly[high_idx]["t"]
    low_ts = weekly[low_idx]["t"]
    anchor = {
        "anchor_high": high,
        "anchor_high_ts": high_ts,
        "anchor_low": low,
        "anchor_low_ts": low_ts,
        "source": "weekly_confirmed",
        "reason": "WEEKLY_ANCHOR",
    }

    # Use daily bars from the weekly high onward to refine price/timestamp precision.
    daily_after = [i for i, b in enumerate(daily) if b["t"] >= high_ts]
    if daily_after:
        dh_idx = max(daily_after, key=lambda i: daily[i]["h"])
        refined_high = daily[dh_idx]["h"]
        refined_low, dl_idx = _extremum_after_high(daily, dh_idx)
        if refined_low < refined_high and refined_low > 0:
            anchor.update(
                {
                    "anchor_high": refined_high,
                    "anchor_high_ts": daily[dh_idx]["t"],
                    "anchor_low": refined_low,
                    "anchor_low_ts": daily[dl_idx]["t"],
                    "source": "weekly_high_daily_low",
                }
            )
    return anchor


def _ma200(rows: List[dict]) -> Tuple[Optional[float], Optional[float]]:
    if len(rows) < 200:
        return None, None
    value = sum(b["c"] for b in rows[-200:]) / 200.0
    return value, value


def validate_external_cycle(
    external_cycle: Optional[Mapping[str, Any]],
    *,
    as_of_ms: Optional[int],
    config: RiskEvaluatorConfig,
) -> Tuple[Optional[dict], List[str]]:
    """Validate a future ``cycle_assessment.v1`` payload.

    Returns ``(normalized_cycle, reason_codes)``. When the provider is disabled,
    the payload is summarized but not used as anchor.
    """

    if not external_cycle:
        return None, []

    if not config.external_anchor_enabled:
        return None, ["EXTERNAL_CYCLE_DISABLED"]

    if not isinstance(external_cycle, Mapping):
        return None, ["EXTERNAL_CYCLE_INVALID"]
    if external_cycle.get("schema") != CYCLE_ASSESSMENT_SCHEMA:
        return None, ["EXTERNAL_CYCLE_INVALID_SCHEMA"]

    high = external_cycle.get("cycle_high")
    low = external_cycle.get("cycle_low")
    high_ts = external_cycle.get("cycle_high_ts")
    low_ts = external_cycle.get("cycle_low_ts")
    generated_ms = _to_ts_ms(
        external_cycle.get("generated_at_ms")
        or external_cycle.get("as_of_ms")
        or external_cycle.get("as_of")
    )
    try:
        high_f = float(high)
        low_f = float(low)
    except (TypeError, ValueError):
        return None, ["EXTERNAL_CYCLE_INVALID_FIELDS"]
    if high_f <= 0 or low_f <= 0 or high_f <= low_f or not high_ts or not low_ts:
        return None, ["EXTERNAL_CYCLE_INVALID_FIELDS"]

    ttl_hours = float(external_cycle.get("ttl_hours") or config.external_cycle_max_age_hours)
    if as_of_ms and generated_ms:
        age_h = max(0.0, (as_of_ms - generated_ms) / 3_600_000.0)
        if age_h > ttl_hours:
            return None, ["EXTERNAL_CYCLE_EXPIRED"]

    normalized = dict(external_cycle)
    normalized.update(
        {
            "cycle_high": high_f,
            "cycle_low": low_f,
            "cycle_high_ts": _to_ts_ms(high_ts),
            "cycle_low_ts": _to_ts_ms(low_ts),
        }
    )
    return normalized, ["EXTERNAL_CYCLE_VALID"]


def _external_summary(external_cycle: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(external_cycle, Mapping):
        return None
    keys = (
        "schema",
        "source",
        "as_of_ms",
        "generated_at_ms",
        "phase",
        "cycle_high",
        "cycle_low",
        "risk_score",
        "confidence",
        "ttl_hours",
    )
    return {k: external_cycle[k] for k in keys if k in external_cycle}


def evaluate_risk_params(
    symbol: str,
    *,
    daily_candles: Optional[Sequence[Mapping[str, Any]]] = None,
    weekly_candles: Optional[Sequence[Mapping[str, Any]]] = None,
    as_of_price: Optional[float] = None,
    as_of_ms: Optional[int] = None,
    config: Optional[RiskEvaluatorConfig] = None,
    external_cycle: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute ``martin_risk_params.v1`` from closed candles and explicit price.

    This function never raises for bad market data; unexpected programming errors
    are deliberately allowed to surface to the caller's fail-open/fail-safe wrapper.
    """

    started = time.perf_counter()
    cfg = config or RiskEvaluatorConfig()
    price: Optional[float]
    try:
        price = float(as_of_price) if as_of_price is not None else None
        if price is not None and (not math.isfinite(price) or price <= 0):
            raise ValueError("bad price")
    except (TypeError, ValueError):
        reasons = ["INVALID_PRICE"]
        return _empty_result(symbol, cfg, reasons, as_of_ms=as_of_ms, external_cycle=external_cycle)

    daily_all, daily_codes = _parse_candles(daily_candles)
    weekly_all, weekly_codes = _parse_candles(weekly_candles)
    # 历史回放必须在锚点/指标计算前截断；实时调用也排除尚未收盘的最新日/周 K。
    daily = _closed_rows_as_of(daily_all, as_of_ms)
    weekly = _closed_rows_as_of(weekly_all, as_of_ms)
    reasons = list(daily_codes)
    if as_of_ms and len(daily) < len(daily_all):
        reasons.append("UNCLOSED_OR_FUTURE_DAILY_BARS_EXCLUDED")

    cycle, ext_codes = validate_external_cycle(external_cycle, as_of_ms=as_of_ms, config=cfg)
    reasons.extend(ext_codes)

    if "INVALID_OHLC" in daily_codes:
        return _empty_result(
            symbol,
            cfg,
            reasons,
            quality="invalid",
            as_of_ms=as_of_ms,
            price=price,
            external_cycle=external_cycle,
        )

    if len(daily) < cfg.min_daily_bars:
        reasons.append("INSUFFICIENT_DAILY_BARS")
        result = _empty_result(
            symbol,
            cfg,
            reasons,
            quality="invalid",
            as_of_ms=as_of_ms,
            price=price,
            external_cycle=external_cycle,
        )
        result["calculation_ms"] = round((time.perf_counter() - started) * 1000, 3)
        return result

    anchor: Optional[Dict[str, Any]] = None
    if cycle is not None:
        anchor = {
            "anchor_high": cycle["cycle_high"],
            "anchor_high_ts": cycle["cycle_high_ts"],
            "anchor_low": cycle["cycle_low"],
            "anchor_low_ts": cycle["cycle_low_ts"],
            "source": "external_cycle",
            "reason": "EXTERNAL_CYCLE_ANCHOR",
        }
    else:
        anchor = _weekly_anchor(weekly, daily, cfg)
        if anchor is not None:
            reasons.append(anchor["reason"])
        else:
            anchor = _daily_anchor(daily, cfg.daily_lookback)
            reasons.append(anchor["reason"])
            if len(weekly) < cfg.min_weekly_bars:
                reasons.append("WEEKLY_INSUFFICIENT")

    high = float(anchor["anchor_high"])
    low = float(anchor["anchor_low"])
    if high <= low or high <= 0 or low <= 0:
        reasons.append("INVALID_ANCHOR_RANGE")
        result = _empty_result(
            symbol,
            cfg,
            reasons,
            quality="invalid",
            as_of_ms=as_of_ms,
            price=price,
            external_cycle=external_cycle,
        )
        result["calculation_ms"] = round((time.perf_counter() - started) * 1000, 3)
        return result

    current_price = price if price is not None else daily[-1]["c"]
    ratio = (current_price - low) / (high - low)
    gain = current_price / low - 1.0
    drawdown = current_price / high - 1.0
    range_position = max(0.0, min(1.0, ratio))

    below_low = current_price + _EPS < low
    above_high = current_price - _EPS > high
    band_result = classify_band(ratio, cfg, below_anchor_low=below_low)
    reasons.extend(band_result["reason_codes"])
    if above_high:
        reasons.append("ABOVE_ANCHOR_HIGH")

    ma200, _ = _ma200(daily)
    ma_distance = (current_price / ma200 - 1.0) if ma200 else None

    realized_vol_daily, realized_vol_annualized = _realized_volatility(
        daily, cfg.vol_periods_per_year
    )
    atr_pct = _atr_pct(daily)
    depth_band = classify_depth(drawdown, cfg)
    risk_type = (
        depth_band if depth_band in {DEPTH_SHALLOW, BAND_UNKNOWN} else f"{depth_band}_drawdown"
    )
    drawdown_vol_normalized = (
        abs(drawdown) / realized_vol_daily
        if realized_vol_daily and realized_vol_daily > _EPS
        else None
    )
    drawdown_atr_multiple = abs(drawdown) / atr_pct if atr_pct and atr_pct > _EPS else None
    trend_state = (
        "above_ma200"
        if ma200 and current_price >= ma200
        else "below_ma200" if ma200 else "ma200_unavailable"
    )
    structure = _structure_confirmation(
        rows=daily,
        anchor_low=low,
        ratio=ratio,
        ma200=ma200,
        current_price=current_price,
        config=cfg,
    )

    last_ts = daily[-1]["t"]
    stale = False
    if as_of_ms:
        age_days = max(0.0, (as_of_ms - last_ts) / _DAY_MS)
        stale = age_days > cfg.stale_after_days
        if stale:
            reasons.append("STALE_DATA")

    quality = "ok"
    if len(daily) < 120:
        quality = "short_window"
    if stale:
        quality = "stale"
    if cycle is not None and len(daily) < 120:
        quality = "external_partial"

    # De-duplicate reason codes while preserving deterministic insertion order.
    seen = set()
    reasons = [r for r in reasons if not (r in seen or seen.add(r))]

    return {
        "schema_version": MARTIN_RISK_SCHEMA,
        "evaluator_version": EVALUATOR_VERSION,
        "symbol": symbol,
        "as_of_ms": as_of_ms,
        "as_of": _iso_utc(as_of_ms),
        "price": current_price,
        "direction_scope": "long_only_v1",
        "applicable_directions": ["long"],
        "primary_metric": "fib_repair_ratio",
        "ratio": ratio,
        "ratio_unclamped": ratio,
        "gain_from_low": gain,
        "drawdown_from_high": drawdown,
        "range_position": range_position,
        "anchor_high": high,
        "anchor_high_ts": anchor["anchor_high_ts"],
        "anchor_low": low,
        "anchor_low_ts": anchor["anchor_low_ts"],
        "anchor_source": anchor["source"],
        "daily_ma200": ma200,
        "distance_to_ma200_pct": ma_distance,
        "risk_band": band_result["risk_band"],
        "risk_type": risk_type,
        "depth_band": depth_band,
        "depth_drawdown_pct": round(drawdown * 100.0, 4),
        "realized_vol_daily": realized_vol_daily,
        "realized_vol_annualized": realized_vol_annualized,
        "drawdown_vol_normalized": drawdown_vol_normalized,
        "atr14_pct": atr_pct,
        "drawdown_atr_multiple": drawdown_atr_multiple,
        "trend_state": trend_state,
        "structure_confirmation": structure,
        "action_tier": band_result["risk_band"],
        "recommended_profile": band_result["recommended_profile"],
        "martin_open_allowed_long": band_result["martin_open_allowed_long"],
        "thresholds": [
            cfg.threshold_low,
            cfg.threshold_mid,
            cfg.threshold_high,
        ],
        "reason_codes": reasons,
        "data_quality": quality,
        "stale": stale,
        "external_cycle": _external_summary(external_cycle),
        "calculation_ms": round((time.perf_counter() - started) * 1000, 3),
    }
