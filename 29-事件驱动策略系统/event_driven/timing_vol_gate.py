"""timing_vol_gate — 技术指标只做 timing/vol 约束（SPEC-29 P1-9）。

背景（RESEARCH-传统金融事件驱动与周期波动 §2.2 / RESEARCH-金融理论深化汇总 §1）：
    技术分析在文献中更多是「时机/确认/波动状态」，不宜作为主要方向票。因此本模块
    把技术指标限制在**执行节奏**层：
        * 高波动 → 收紧执行（size_mult < 1），不改变方向；
        * 事件方向与动量同向且已过度延伸 → 标记 delay（追高抑制）；
        * 缺失/异常 → FAIL-OPEN（normal / allow / 1.0）。

硬边界：
    * 不产生 sign / target，不写 VetoState.targets；
    * 只输出 advisory，实际是否分批/限额留给 P1-11 / 22 执行器消费；
    * 不新增第三方依赖；K 线兜底只用标准库。

数据来源优先级：
    1. 54 证据包（``tech_state_from_evidence``：zscore / drawdown / percentile_rank）；
    2. 本地 K 线缓存（``tech_state_from_klines`` / ``make_default_tech_provider``）；
    3. 都不可用 → 降级（available=False / degraded=True）。
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

__all__ = [
    "CHASE_DIST_TO_MA",
    "CHASE_MOMENTUM_Z",
    "SIZE_BY_VOL",
    "build_timing_vol_gate",
    "classify_vol",
    "evaluate_bucket",
    "kline_cache_dir",
    "make_default_tech_provider",
    "tech_state_from_evidence",
    "tech_state_from_klines",
]

VOL_LOW_MAX = 0.30
VOL_HIGH_MIN = 0.70
VOL_EXTREME_MIN = 0.90

SIZE_BY_VOL: dict[str, float] = {
    "low": 1.0,
    "normal": 1.0,
    "high": 0.7,
    "extreme": 0.5,
}

CHASE_MOMENTUM_Z = 2.0
CHASE_DIST_TO_MA = 0.03

DEFAULT_ATR_PERIOD = 14
DEFAULT_VOL_WINDOW = 20
DEFAULT_MOMENTUM_WINDOW = 20

CACHE_TEMPLATE = "{symbol}_1d_400.json"
CACHE_DIR_ENV = "EVENT_GATE_TECH_DIR"


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def classify_vol(percentile: Any) -> str:
    """按 ATR 分位（0..1）划分波动档位；缺失按 normal（FAIL-OPEN）。"""
    value = _to_float(percentile)
    if value is None:
        return "normal"
    if value >= VOL_EXTREME_MIN:
        return "extreme"
    if value >= VOL_HIGH_MIN:
        return "high"
    if value <= VOL_LOW_MAX:
        return "low"
    return "normal"


def evaluate_bucket(state: Mapping[str, Any] | None, *, direction: str | None = None) -> dict:
    """单桶节奏建议：波动档位 + 追高抑制 + 执行倍数。"""
    if not isinstance(state, Mapping):
        state = {}

    percentile = _to_float(state.get("atr_percentile"))
    vol_regime = classify_vol(percentile)
    reasons: list[str] = [f"vol={vol_regime}"]
    if percentile is None and _to_float(state.get("atr_pct")) is None:
        reasons.append("tech_state_missing")

    momentum = _to_float(state.get("momentum_z"))
    dist = _to_float(state.get("dist_to_ma"))
    chase = "allow"
    direction_key = str(direction or "").lower()
    if direction_key == "long":
        if (momentum is not None and momentum >= CHASE_MOMENTUM_Z) or (
            dist is not None and dist >= CHASE_DIST_TO_MA
        ):
            chase = "delay"
            reasons.append("overextended_long")
    elif direction_key == "short":
        if (momentum is not None and momentum <= -CHASE_MOMENTUM_Z) or (
            dist is not None and dist <= -CHASE_DIST_TO_MA
        ):
            chase = "delay"
            reasons.append("overextended_short")

    return {
        "vol_regime": vol_regime,
        "chase": chase,
        "size_mult": SIZE_BY_VOL[vol_regime],
        "reason": "; ".join(reasons),
    }


def build_timing_vol_gate(
    tech_state: Mapping[str, Mapping[str, Any]] | None,
    directions: Mapping[str, str] | None = None,
) -> dict:
    """把逐桶技术状态压成 advisory；不改变任何方向/强度。"""
    if not isinstance(tech_state, Mapping) or not tech_state:
        return {
            "available": False,
            "degraded": True,
            "reason": "tech_state_unavailable",
            "per_class": {},
        }

    direction_map = directions if isinstance(directions, Mapping) else {}
    buckets = {str(bucket) for bucket in tech_state} | {str(bucket) for bucket in direction_map}
    per_class: dict[str, dict] = {}
    degraded = False
    for bucket in sorted(buckets):
        raw = tech_state.get(bucket)
        raw = raw if isinstance(raw, Mapping) else {}
        if _to_float(raw.get("atr_percentile")) is None:
            degraded = True
        per_class[bucket] = evaluate_bucket(raw, direction=direction_map.get(bucket))

    return {
        "available": True,
        "degraded": degraded,
        "reason": "partial" if degraded else "ok",
        "per_class": per_class,
    }


# ── 本地 K 线兜底（纯标准库）──────────────────────────────────────


def _atr_series(klines: Iterable[Mapping[str, Any]], window: int) -> list[float]:
    """True Range 的简单移动平均；返回从第 window 根开始的值。"""
    trs: list[float] = []
    prev_close: float | None = None
    for bar in klines:
        high = _to_float(bar.get("h"))
        low = _to_float(bar.get("l"))
        close = _to_float(bar.get("c"))
        if high is None or low is None or close is None:
            prev_close = None
            continue
        if prev_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
        prev_close = close
    if len(trs) < window:
        return []
    return [sum(trs[i - window + 1 : i + 1]) / window for i in range(window - 1, len(trs))]


def _percentile_rank(values: list[float], current: float) -> float:
    if not values:
        return 0.0
    return sum(1 for value in values if value <= current) / len(values)


def tech_state_from_klines(
    klines: Iterable[Mapping[str, Any]],
    *,
    atr_period: int = DEFAULT_ATR_PERIOD,
    vol_window: int = DEFAULT_VOL_WINDOW,
    momentum_window: int = DEFAULT_MOMENTUM_WINDOW,
) -> dict | None:
    """OHLC K 线 → 技术状态代理；样本不足返回 None（FAIL-OPEN）。"""
    rows = [bar for bar in klines if isinstance(bar, Mapping)]
    closes = [_to_float(bar.get("c")) for bar in rows]
    closes = [value for value in closes if value is not None]
    if len(closes) < max(atr_period + 1, vol_window, momentum_window + 1):
        return None

    atr_values = _atr_series(rows, atr_period)
    if len(atr_values) < vol_window:
        return None

    last_close = closes[-1]
    if last_close <= 0:
        return None
    current_atr = atr_values[-1]
    atr_pct = current_atr / last_close

    window = closes[-momentum_window:]
    mean = sum(window) / len(window)
    variance = sum((value - mean) ** 2 for value in window) / len(window)
    std = math.sqrt(variance)
    momentum_z = (last_close - mean) / std if std > 0 else 0.0
    dist_to_ma = last_close / mean - 1.0 if mean > 0 else 0.0
    peak = max(window)
    drawdown = last_close / peak - 1.0 if peak > 0 else 0.0

    return {
        "atr_pct": round(atr_pct, 8),
        "atr_percentile": round(_percentile_rank(atr_values, current_atr), 6),
        "momentum_z": round(momentum_z, 6),
        "dist_to_ma": round(dist_to_ma, 6),
        "drawdown_20d": round(drawdown, 6),
    }


_EVIDENCE_FIELD_MAP: dict[str, tuple[str, float]] = {
    "zscore": ("momentum_z", 1.0),
    "drawdown": ("drawdown_20d", 1.0),
    "percentile_rank": ("atr_percentile", 1.0),
    "atr_percentile": ("atr_percentile", 1.0),
    "atr_pct": ("atr_pct", 1.0),
    "momentum_z": ("momentum_z", 1.0),
    "dist_to_ma": ("dist_to_ma", 1.0),
}


def tech_state_from_evidence(items: Iterable[Mapping[str, Any]]) -> dict:
    """54 证据项 → 技术状态（只取可映射的 capability，缺失字段不臆造）。"""
    state: dict[str, float] = {}
    for item in items or []:
        if not isinstance(item, Mapping):
            continue
        mapping = _EVIDENCE_FIELD_MAP.get(str(item.get("capability_id") or ""))
        if mapping is None:
            continue
        value = _to_float(item.get("value"))
        if value is None:
            continue
        field, scale = mapping
        value *= scale
        if field == "atr_percentile" and abs(value) > 1.0:
            value *= 0.01  # 54 percentile_rank 常为 0-100，统一到 0-1
        state[field] = round(value, 8)
    return state


def kline_cache_dir() -> Path:
    """本地 K 线缓存目录；可用 ``EVENT_GATE_TECH_DIR`` 覆盖。"""
    override = os.environ.get(CACHE_DIR_ENV)
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "14-V15经典马丁策略" / "data" / "backtest_cache"


def _read_klines(path: Path) -> list[dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(payload, dict):
        payload = payload.get("data") or []
    return payload if isinstance(payload, list) else []


def make_default_tech_provider(cache_dir: str | Path | None = None) -> Callable[[Any], dict | None]:
    """构造默认 tech_provider：按 target 的首个符号读本地 K 线缓存。

    返回 ``{bucket: tech_state}``；无任何可用数据时返回 None（降级）。
    """
    base = Path(cache_dir) if cache_dir else kline_cache_dir()

    def _provider(track: Any) -> dict | None:
        targets = getattr(track, "targets", None) or {}
        tech: dict[str, dict] = {}
        for bucket, target in targets.items():
            symbols = getattr(target, "symbols", ()) or ()
            symbol = next((str(s) for s in symbols if s), "")
            if not symbol:
                continue
            state = tech_state_from_klines(
                _read_klines(base / CACHE_TEMPLATE.format(symbol=symbol))
            )
            if state:
                tech[str(bucket)] = state
        return tech or None

    return _provider
