"""event_positioning — 拥挤度（positioning）代理（SPEC-29 P1-12 / G-06）。

背景（RESEARCH-事件驱动理论-可计算代理 §3.4）：
    政策底 ≠ 市场底，本质是 capacity 兑现与 positioning 时滞。拥挤度用来刻画
    "当前持仓是否已过度拥挤"，只约束执行节奏（size / 分批），**不构成方向**：

        crowd = 0.40·pct(COT 非商业净持仓/OI, 260d)
              + 0.20·pct(funding_rate, 90d)
              + 0.20·pct(ETF 份额 20d 变化)
              + 0.20·pct(多空账户比, 90d)

        crowd > 0.80 → 拥挤多（分批、降 size）
        crowd < 0.20 → 拥挤空（已充分出清，不据此加码）
        其余          → 中性

数据来源（19 DAL ``mm_metrics``，只读）：
    * funding      : ``okx_derivatives / funding_rate_pct``
    * long_short   : ``long_short_ratio / long_short_ratio``
    * etf_share    : ``etf_flow / total_flow``（20 日滚动净流入的百分位）
    * cot          : 当前 19 DAL 无数据 → 缺失按 0.5 中性（不造数）

硬约束：
    * crowd ∈ [0,1]，缺失分量一律按 0.5 代入并在 ``missing`` 标注；
    * 输出**不含 direction 字段**，不得改写 targets 方向；
    * size 只能收紧（≤1.0），拥挤时才分批；
    * DAL 不可用 / 异常 → FAIL-OPEN：中性 0.5 + degraded，不阻塞门禁。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

__all__ = [
    "CROWD_HIGH",
    "CROWD_LOW",
    "CROWD_NEUTRAL",
    "CRYPTO_BUCKETS",
    "POSITIONING_WEIGHTS",
    "build_positioning",
    "default_positioning_loader",
    "load_positioning",
    "percentile_rank",
    "positioning_size_mult",
]

CROWD_NEUTRAL = 0.5
CROWD_HIGH = 0.80
CROWD_LOW = 0.20
POSITIONING_WEIGHTS: dict[str, float] = {
    "cot": 0.40,
    "funding": 0.20,
    "etf_share": 0.20,
    "long_short": 0.20,
}
_COMPONENT_ORDER = ("cot", "funding", "etf_share", "long_short")

# 当前 19 DAL 的 positioning 数据仅覆盖加密（股票 COT/两融/ETF 份额缺数据）。
CRYPTO_BUCKETS = frozenset({"crypto_l1l2", "crypto_l3l4"})

# (sub_category, metric_name, lookback_days)
_SERIES_SOURCES: dict[str, tuple[str, str, int]] = {
    "funding": ("okx_derivatives", "funding_rate_pct", 90),
    "long_short": ("long_short_ratio", "long_short_ratio", 90),
    "etf_share": ("etf_flow", "total_flow", 400),
}
ETF_SHARE_WINDOW = 20
MIN_OBS = 20

_DB_PATH = Path(__file__).resolve().parents[2] / "19-数据访问层" / "data" / "dreambuddy_core.db"

PositioningLoader = Callable[[str, datetime], Mapping[str, Any] | None]


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp_pct(value: Any) -> float | None:
    """百分位容错：只接受 [0,1]；越界/非法 → None（按缺失处理，不臆造）。"""
    number = _to_float(value)
    if number is None or not 0.0 <= number <= 1.0:
        return None
    return number


def percentile_rank(values: Any, latest: Any) -> float | None:
    """latest 在 values 中的经验百分位（≤ latest 的占比）；空/非法 → None。"""
    if not values:
        return None
    target = _to_float(latest)
    if target is None:
        return None
    cleaned = [number for number in (_to_float(v) for v in values) if number is not None]
    if not cleaned:
        return None
    return sum(1 for number in cleaned if number <= target) / float(len(cleaned))


def positioning_size_mult(crowd: Any) -> float:
    """拥挤度 → 仓位倍数（只收紧，不放大；缺失/异常按 1.0）。"""
    value = _to_float(crowd)
    if value is None:
        return 1.0
    value = max(0.0, min(1.0, value))
    if value <= CROWD_HIGH:
        return 1.0
    if value <= 0.90:
        return 0.8
    return 0.6


def _zone(crowd: float) -> str:
    if crowd > CROWD_HIGH:
        return "crowded"
    if crowd < CROWD_LOW:
        return "unwound"
    return "neutral"


def build_positioning(
    *,
    cot: Any = None,
    funding: Any = None,
    etf_share: Any = None,
    long_short: Any = None,
    as_of: Any = None,
    source: str = "",
) -> dict:
    """按固定权重合成拥挤度；缺失分量按 0.5 代入并标注。"""
    raw = {"cot": cot, "funding": funding, "etf_share": etf_share, "long_short": long_short}
    components: dict[str, float | None] = {}
    missing: list[str] = []
    for name in _COMPONENT_ORDER:
        value = _clamp_pct(raw.get(name))
        components[name] = value
        if value is None:
            missing.append(name)

    crowd = sum(
        POSITIONING_WEIGHTS[name]
        * (components[name] if components[name] is not None else CROWD_NEUTRAL)
        for name in _COMPONENT_ORDER
    )
    crowd = round(max(0.0, min(1.0, crowd)), 4)
    size_mult = positioning_size_mult(crowd)
    staged = crowd > CROWD_HIGH
    moment = as_of or datetime.now(timezone.utc).isoformat()

    reasons = [f"crowd={crowd:.2f}", f"zone={_zone(crowd)}"]
    if missing:
        reasons.append("missing:" + ",".join(missing))

    return {
        # 注意：只含拥挤度与执行约束，不含 direction（不产生方向）
        "crowd": crowd,
        "zone": _zone(crowd),
        "components": components,
        "missing": missing,
        "available": len(missing) < len(_COMPONENT_ORDER),
        "degraded": bool(missing),
        "size_mult": size_mult,
        "staged": staged,
        "as_of": str(moment),
        "source": source,
        "reason": "; ".join(reasons),
    }


def _read_series(sub_category: str, metric_name: str, as_of: datetime) -> list[float]:
    """只读 mm_metrics，严格截断到 as_of（禁止未来数据）；失败 → 空。"""
    if not _DB_PATH.exists():
        return []
    cutoff = as_of.timestamp()
    values: list[float] = []
    try:
        conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "select timestamp, metric_value from mm_metrics "
                "where sub_category=? and metric_name=? and metric_value is not null "
                "order by timestamp",
                (sub_category, metric_name),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    for timestamp, value in rows:
        try:
            stamp = float(timestamp)
            if stamp > cutoff:
                continue
            number = float(value)
        except (TypeError, ValueError):
            continue
        values.append(number)
    return values


def _rolling_sum(values: list[float], window: int) -> list[float]:
    if len(values) < window:
        return []
    total = sum(values[:window])
    sums = [total]
    for index in range(window, len(values)):
        total += values[index] - values[index - window]
        sums.append(total)
    return sums


def default_positioning_loader(bucket: str, as_of: datetime) -> Mapping[str, Any] | None:
    """19 DAL 默认 loader：仅加密桶有数据；任一分量不足 → 该项留空（按 0.5）。"""
    if str(bucket) not in CRYPTO_BUCKETS:
        return None
    as_of = as_of or datetime.now(timezone.utc)

    components: dict[str, float | None] = {}
    for name, (sub_category, metric_name, lookback) in _SERIES_SOURCES.items():
        series = _read_series(sub_category, metric_name, as_of)
        if len(series) < MIN_OBS:
            components[name] = None
            continue
        window = series[-lookback:] if lookback > 0 else series
        if name == "etf_share":
            rolling = _rolling_sum(window, ETF_SHARE_WINDOW)
            components[name] = percentile_rank(rolling, rolling[-1] if rolling else None)
        else:
            components[name] = percentile_rank(window, window[-1])

    components["cot"] = None  # 19 DAL 暂无 COT 数据
    if all(value is None for value in components.values()):
        return None
    return components


def load_positioning(
    bucket: str,
    *,
    as_of: datetime | None = None,
    loader: PositioningLoader | None = None,
) -> dict:
    """读取并合成某桶拥挤度；loader/DB 异常一律 FAIL-OPEN 为中性。"""
    moment = as_of or datetime.now(timezone.utc)
    load = loader or default_positioning_loader
    try:
        components = load(str(bucket), moment)
    except Exception:  # noqa: BLE001 — DAL 不可用不得阻断门禁
        components = None
    if not isinstance(components, Mapping):
        components = {}
    return build_positioning(
        cot=components.get("cot"),
        funding=components.get("funding"),
        etf_share=components.get("etf_share"),
        long_short=components.get("long_short"),
        as_of=moment,
        source=f"19dal:{bucket}",
    )
