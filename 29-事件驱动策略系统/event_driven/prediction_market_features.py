"""prediction_market_features — 预测市场时序 / 共识 / 预期差特征（SPEC-29 v0.2 §5）。

定位
----
纯函数、无 I/O、无副作用。输入必须由调用方按 PIT 过滤后注入：
``ts <= as_of`` 的点才允许参与计算；本模块会再兜底丢弃未来点并标 degraded。

硬约束
------
* **F0.5 先校准**：概率先过 ``CalibrationModel``；校准不可用只允许使用变化量，
  水平值标 ``uncalibrated``；
* **不造数**：窗口点数不足 / 缺失输入 → 对应特征不输出 + 记入 ``degraded``，
  调用方自行决定中性映射，本模块绝不写 0 冒充；
* **评测量隔离**：``pm_realized_gap`` 属事后评测，不在本模块输出；
* 特征名 ``PM_FEATURE_NAMES`` 只追加，禁止插入 / 重排。
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Mapping, Sequence

__all__ = [
    "PM_FEATURE_NAMES",
    "CalibrationModel",
    "PMSeriesPoint",
    "PMFeatureResult",
    "compute_features",
    "compute_ladder_features",
    "fit_calibration",
    "attach_features_to_item",
]

HOUR = timedelta(hours=1)
W1_HOURS = 6
W2_HOURS = 24
W3_HOURS = 24 * 7
MIN_POINTS: dict[str, int] = {"6h": 6, "24h": 24, "7d": 84}
EPS = 1e-9
IMPLIED_MOVE_KAPPA = 1.0  # P2 前固定，标 degraded
IMPLIED_MOVE_TAU_HOURS = 24.0

# 特征名（append-only，顺序即矩阵列顺序）。
PM_FEATURE_NAMES: tuple[str, ...] = (
    # F1 level
    "pm_p_mid",
    "pm_p_cal",
    "pm_p_conviction",
    "pm_p_extreme",
    "pm_spread",
    # F2 trend
    "pm_ma_6h",
    "pm_ma_24h",
    "pm_ma_7d",
    "pm_ma_cross",
    "pm_slope_24h",
    "pm_slope_z",
    "pm_mom_1h",
    "pm_mom_6h",
    "pm_mom_24h",
    "pm_mom_7d",
    "pm_accel",
    "pm_vol_24h",
    "pm_z_7d",
    # F3 consensus
    "pm_consensus_shift_24h",
    "pm_consensus_velocity",
    "pm_trend_flip",
    "pm_cross_market_disp",
    "pm_cross_venue_disp",
    # F4 divergence
    "pm_news_divergence",
    "pm_news_align",
    "pm_priced_in_ratio",
    "pm_news_lead",
    "pm_implied_move",
    "pm_expected_reaction",
    # F5 consistency
    "pm_actor_conflict",
    "pm_surprise_conflict",
    # meta
    "pm_cal_available",
    "pm_cal_n",
    "pm_available_n",
)


@dataclass(frozen=True)
class PMSeriesPoint:
    """单个 outcome 的隐含概率点；``p`` 已经按 mid > last > close 口径选定。"""

    ts: datetime
    p: float


@dataclass(frozen=True)
class CalibrationModel:
    """F0.5 校准模型（Frozen，可直接序列化 a/b 或 isotonic 断点）。"""

    method: str  # logit | isotonic | pooled | none
    n: int = 0
    a: float = 0.0
    b: float = 1.0
    iso_x: tuple[float, ...] = ()
    iso_y: tuple[float, ...] = ()
    brier: float | None = None

    def calibrate(self, p: float) -> float:
        p = _clip(p)
        if self.method in {"logit", "pooled"}:
            return _sigmoid(self.a + self.b * _logit(p))
        if self.method == "isotonic" and self.iso_x:
            return _interp(self.iso_x, self.iso_y, p)
        return p

    @property
    def available(self) -> bool:
        return self.method != "none" and self.n > 0


@dataclass(frozen=True)
class PMFeatureResult:
    as_of: datetime
    features: dict[str, float]
    degraded: tuple[str, ...] = ()
    sample_n: dict[str, int] = field(default_factory=dict)

    def to_shadow_fields(self) -> dict[str, object]:
        """转成可并入 shadow item 的附加字段（保持 shadow_only 语义）。"""
        return {
            "pm_features_schema": "prediction_market_shadow.2",
            "pm_features": dict(self.features),
            "pm_features_degraded": list(self.degraded),
            "pm_features_sample_n": dict(self.sample_n),
            "as_of": self.as_of,
        }


# ---------------------------------------------------------------- calibration
def fit_calibration(
    samples: Iterable[tuple[float, float]],
    *,
    pooled: Iterable[tuple[float, float]] | None = None,
    logit_min: int = 200,
    isotonic_min: int = 30,
    pooled_min: int = 10,
) -> CalibrationModel:
    """按 §5.0 分层拟合：cell≥200 logit；30–200 isotonic；<30 回落 pooled；<10 不校准。"""
    cell = [(_clip(p), _clip(y)) for p, y in samples]
    if len(cell) >= logit_min:
        return _model_from(cell, "logit")
    if len(cell) >= isotonic_min:
        return _model_isotonic(cell)
    if pooled is not None:
        pool = [(_clip(p), _clip(y)) for p, y in pooled]
        if len(pool) >= pooled_min:
            return _model_from(pool, "pooled")
    return CalibrationModel(method="none", n=len(cell))


def _model_from(samples: Sequence[tuple[float, float]], method: str) -> CalibrationModel:
    a, b = _fit_logit(samples)
    brier = sum((_sigmoid(a + b * _logit(p)) - y) ** 2 for p, y in samples) / len(samples)
    return CalibrationModel(method=method, n=len(samples), a=a, b=b, brier=brier)


def _model_isotonic(samples: Sequence[tuple[float, float]]) -> CalibrationModel:
    ordered = sorted(samples)
    xs, ys = _pava(ordered)
    brier = sum((_interp(xs, ys, p) - y) ** 2 for p, y in ordered) / len(ordered)
    return CalibrationModel(method="isotonic", n=len(ordered), iso_x=xs, iso_y=ys, brier=brier)


def _fit_logit(samples: Sequence[tuple[float, float]]) -> tuple[float, float]:
    if len({y for _p, y in samples}) < 2:
        rate = _clip(sum(y for _p, y in samples) / len(samples))
        return _logit(rate), 0.0
    a, b = 0.0, 1.0
    current = _loglik(samples, a, b)
    for _ in range(100):
        g0 = g1 = h00 = h01 = h11 = 0.0
        for p, y in samples:
            x = _logit(p)
            q = _sigmoid(a + b * x)
            w = max(q * (1.0 - q), 1e-9)
            r = y - q
            g0 += r
            g1 += r * x
            h00 += w
            h01 += w * x
            h11 += w * x * x
        det = h00 * h11 - h01 * h01
        if abs(det) < 1e-12:
            break
        da = (h11 * g0 - h01 * g1) / det
        db = (-h01 * g0 + h00 * g1) / det
        # 回溯线搜索：Newton 步可能过冲，必须保证 loglik 单调上升
        scale = 1.0
        improved = False
        for _ in range(25):
            next_a = _clip(a + scale * da, -20.0, 20.0)
            next_b = _clip(b + scale * db, -20.0, 20.0)
            trial = _loglik(samples, next_a, next_b)
            if trial > current + 1e-12:
                a, b, current = next_a, next_b, trial
                improved = True
                break
            scale *= 0.5
        if not improved:
            break
        if abs(scale * da) + abs(scale * db) < 1e-9:
            break
    return a, b


def _loglik(samples: Sequence[tuple[float, float]], a: float, b: float) -> float:
    total = 0.0
    for p, y in samples:
        q = _clip(_sigmoid(a + b * _logit(p)), 1e-9, 1.0 - 1e-9)
        total += y * math.log(q) + (1.0 - y) * math.log(1.0 - q)
    return total


def _pava(ordered: Sequence[tuple[float, float]]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Pool Adjacent Violators；输入已按 p 升序，输出单调不减的校准曲线断点。"""
    blocks: list[list[float]] = []  # [weight, sum, min_x, max_x]
    for p, y in ordered:
        blocks.append([1.0, y, p, p])
        while len(blocks) > 1:
            last, prev = blocks[-1], blocks[-2]
            if prev[1] / prev[0] <= last[1] / last[0]:
                break
            blocks[-2:] = [
                [
                    prev[0] + last[0],
                    prev[1] + last[1],
                    prev[2],
                    last[3],
                ]
            ]
    xs: list[float] = []
    ys: list[float] = []
    for weight, total, min_x, max_x in blocks:
        for x in (min_x, max_x):
            if not xs or x > xs[-1]:
                xs.append(x)
                ys.append(total / weight)
    return tuple(xs), tuple(ys)


# --------------------------------------------------------------------- features
def compute_features(
    points: Sequence[PMSeriesPoint],
    *,
    as_of: datetime,
    calibration: CalibrationModel | None = None,
    spread: float | None = None,
    news_signed_strength: float | None = None,
    capacity: float | None = None,
    actor_conflict: bool | None = None,
    surprise_z: float | None = None,
    cross_market_probs: Sequence[float] | None = None,
) -> PMFeatureResult:
    """计算 F1–F5 特征；任何窗口不足 / 输入缺失都只进 degraded，不输出假值。"""
    degraded: set[str] = set()
    features: dict[str, float] = {}
    sample_n: dict[str, int] = {}

    horizon = sorted((pt for pt in points if pt.ts <= as_of), key=lambda pt: pt.ts)
    if len(horizon) != len(points):
        degraded.add("future_point_dropped")
    if not horizon:
        return PMFeatureResult(as_of, {}, ("no_points",), {})

    model = calibration if calibration is not None else CalibrationModel(method="none")
    if not model.available:
        degraded.add("uncalibrated")
    series = [(pt.ts, model.calibrate(pt.p)) for pt in horizon]
    times = [item[0] for item in series]
    calibrated = [item[1] for item in series]

    p_mid = _clip(horizon[-1].p)
    p_cal = _clip(calibrated[-1])
    p_cons = 2.0 * p_cal - 1.0
    features["pm_p_mid"] = p_mid
    features["pm_p_cal"] = p_cal
    features["pm_p_conviction"] = 2.0 * abs(p_cal - 0.5)
    features["pm_p_extreme"] = 1.0 if p_cal < 0.05 or p_cal > 0.95 else 0.0
    features["pm_cal_available"] = 1.0 if model.available else 0.0
    features["pm_cal_n"] = float(model.n)
    features["pm_available_n"] = float(len(horizon))
    sample_n["points"] = len(horizon)
    if spread is not None:
        features["pm_spread"] = float(spread)

    windows = {
        6: _window(series, as_of, W1_HOURS),
        24: _window(series, as_of, W2_HOURS),
        168: _window(series, as_of, W3_HOURS),
    }
    spacing_h = _median_spacing_hours(times)

    def _min_pts(hours: int, label: str) -> int:
        """粗粒度序列（如 Polymarket 历史仅提供 12h）按预期点数的一半放宽门槛。

        1h 数据保持原门槛不变，避免改变已验证口径。
        """
        if spacing_h <= 1.0:
            return MIN_POINTS[label]
        return max(3, int(hours / spacing_h * 0.5))

    for label, hours in (("6h", 6), ("24h", 24), ("7d", 168)):
        count = len(windows[hours])
        sample_n[label] = count
        if count < _min_pts(hours, label):
            degraded.add(f"insufficient_{label}")

    ma = {}
    for hours, name in ((6, "pm_ma_6h"), (24, "pm_ma_24h"), (168, "pm_ma_7d")):
        values = [p for _ts, p in windows[hours]]
        if len(values) >= _min_pts(hours, f"{hours}h" if hours != 168 else "7d"):
            ma[hours] = _mean(values)
            features[name] = ma[hours]
    if 6 in ma and 24 in ma:
        features["pm_ma_cross"] = ma[6] - ma[24]

    slope_24 = _ols_slope(windows[24], as_of) if len(windows[24]) >= _min_pts(24, "24h") else None
    if slope_24 is not None:
        features["pm_slope_24h"] = slope_24
        diffs = _diffs([p for _ts, p in windows[24]])
        stdev = _stdev(diffs)
        if stdev is not None and len(windows[24]) > 0:
            features["pm_slope_z"] = slope_24 / (stdev * math.sqrt(len(windows[24])) + EPS)

    for hours, name in ((1, "pm_mom_1h"), (6, "pm_mom_6h"), (24, "pm_mom_24h"), (168, "pm_mom_7d")):
        value = _value_at_or_before(times, calibrated, as_of - timedelta(hours=hours))
        if value is None:
            degraded.add(f"missing_{name}")
            continue
        features[name] = p_cal - value

    mom6_now = features.get("pm_mom_6h")
    base6 = _value_at_or_before(times, calibrated, as_of - timedelta(hours=6))
    base12 = _value_at_or_before(times, calibrated, as_of - timedelta(hours=12))
    if mom6_now is not None and base6 is not None and base12 is not None:
        features["pm_accel"] = (p_cal - base6) - (base6 - base12)
    else:
        degraded.add("missing_pm_accel")

    vol_24 = (
        _stdev(_diffs([p for _ts, p in windows[24]]))
        if len(windows[24]) >= _min_pts(24, "24h")
        else None
    )
    if vol_24 is None and len(windows[168]) >= _min_pts(168, "7d"):
        # 12h 粒度下 24h 窗口只有 1–2 点，改用 7d 窗口估计并按平方根时间折算到 24h
        stdev_7d = _stdev(_diffs([p for _ts, p in windows[168]]))
        if stdev_7d is not None:
            vol_24 = stdev_7d * math.sqrt(24.0 / max(spacing_h, 1.0))
            degraded.add("vol_24h_from_7d")
    if vol_24 is not None:
        features["pm_vol_24h"] = vol_24

    if 168 in ma:
        values_7d = [p for _ts, p in windows[168]]
        stdev_7d = _stdev(values_7d)
        if stdev_7d is not None:
            features["pm_z_7d"] = (p_cal - ma[168]) / (stdev_7d + EPS)

    mom24 = features.get("pm_mom_24h")
    if mom24 is not None:
        features["pm_consensus_shift_24h"] = mom24
        features["pm_consensus_velocity"] = mom24 / 24.0

    slope_7 = _ols_slope(windows[168], as_of) if len(windows[168]) >= _min_pts(168, "7d") else None
    if slope_24 is not None and slope_7 is not None and slope_24 != 0.0 and slope_7 != 0.0:
        features["pm_trend_flip"] = 1.0 if (slope_24 > 0) != (slope_7 > 0) else 0.0

    if cross_market_probs is not None:
        disp = _stdev([_clip(float(p)) for p in cross_market_probs])
        if disp is not None:
            features["pm_cross_market_disp"] = disp
        else:
            degraded.add("cross_market_disp_needs_two")
    degraded.add("cross_venue_not_implemented")

    if news_signed_strength is None:
        degraded.add("missing_news_strength")
    else:
        s_news = _clip(float(news_signed_strength), -1.0, 1.0)
        divergence = s_news - p_cons
        features["pm_news_divergence"] = abs(divergence)
        features["pm_news_align"] = 1.0 if divergence > 0 else -1.0 if divergence < 0 else 0.0
        if mom24 is not None:
            features["pm_priced_in_ratio"] = min(1.0, abs(mom24) / (abs(s_news) + EPS))
            features["pm_news_lead"] = abs(mom24)
        if capacity is None:
            degraded.add("missing_capacity")
        else:
            features["pm_expected_reaction"] = (
                features["pm_news_divergence"]
                * _clip(float(capacity), 0.0, 1.0)
                * features["pm_p_conviction"]
            )

    if vol_24 is not None:
        features["pm_implied_move"] = (
            IMPLIED_MOVE_KAPPA * vol_24 * math.sqrt(IMPLIED_MOVE_TAU_HOURS / 24.0)
        )
        degraded.add("implied_move_kappa_unfitted")

    if actor_conflict is None:
        degraded.add("missing_actor")
    else:
        features["pm_actor_conflict"] = 1.0 if actor_conflict else 0.0

    if surprise_z is None:
        degraded.add("missing_surprise")
    else:
        sign = 1.0 if surprise_z > 0 else -1.0 if surprise_z < 0 else 0.0
        features["pm_surprise_conflict"] = 1.0 if sign != 0.0 and sign * p_cons < 0 else 0.0

    return PMFeatureResult(as_of, features, tuple(sorted(degraded)), sample_n)


def compute_ladder_features(
    buckets: Sequence[tuple[float, float]],
) -> PMFeatureResult:
    """F7：把阈值/区间市场的分桶概率还原成隐含分布。

    ``buckets`` 为 ``(代表值, 概率)``；概率会归一化。少于 2 桶无法形成分布 → degraded。
    """
    if len(buckets) < 2:
        return PMFeatureResult(datetime.now(), {}, ("ladder_needs_two_buckets",), {})
    cleaned = [(float(v), _clip(float(p))) for v, p in buckets]
    total = sum(p for _v, p in cleaned)
    degraded = set()
    if total <= 0:
        return PMFeatureResult(datetime.now(), {}, ("ladder_prob_sum_zero",), {})
    if abs(total - 1.0) > 0.05:
        degraded.add("ladder_prob_sum_off")
    weights = [p / total for _v, p in cleaned]
    mean = sum(v * w for (v, _p), w in zip(cleaned, weights, strict=False))
    variance = sum(w * (v - mean) ** 2 for (v, _p), w in zip(cleaned, weights, strict=False))
    stdev = math.sqrt(variance)
    features = {"pm_implied_mean": mean, "pm_ladder_buckets": float(len(cleaned))}
    for quantile, name in (
        (0.10, "pm_implied_p10"),
        (0.50, "pm_implied_p50"),
        (0.90, "pm_implied_p90"),
    ):
        features[name] = _quantile(cleaned, weights, quantile)
    if stdev > EPS:
        features["pm_implied_skew"] = sum(
            w * ((v - mean) / stdev) ** 3 for (v, _p), w in zip(cleaned, weights, strict=False)
        )
    else:
        degraded.add("ladder_zero_variance")
    return PMFeatureResult(
        datetime.now(), features, tuple(sorted(degraded)), {"buckets": len(cleaned)}
    )


def attach_features_to_item(
    item: Mapping[str, object], result: PMFeatureResult
) -> dict[str, object]:
    """把特征并入既有 shadow item（保持 shadow_only / eligible_for_stat 不变）。"""
    merged = dict(item)
    for key, value in result.to_shadow_fields().items():
        merged[key] = value
    return merged


# ------------------------------------------------------------------------ utils
def _window(series: Sequence[tuple[datetime, float]], as_of: datetime, hours: int):
    start = as_of - timedelta(hours=hours)
    return [(ts, p) for ts, p in series if start <= ts <= as_of]


def _value_at_or_before(times: Sequence[datetime], values: Sequence[float], target: datetime):
    index = bisect.bisect_right(times, target)
    return values[index - 1] if index > 0 else None


def _ols_slope(points: Sequence[tuple[datetime, float]], as_of: datetime) -> float | None:
    if len(points) < 2:
        return None
    xs = [(ts - as_of).total_seconds() / 3600.0 for ts, _p in points]
    ys = [p for _ts, p in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    var = sum((x - mean_x) ** 2 for x in xs)
    if var <= EPS:
        return None
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=False)) / var


def _median_spacing_hours(times: Sequence[datetime]) -> float:
    """相邻点间隔的中位数（小时）；单点/空序列按 1h 处理。"""
    if len(times) < 2:
        return 1.0
    gaps = sorted((b - a).total_seconds() / 3600.0 for a, b in zip(times, times[1:], strict=False))
    return gaps[len(gaps) // 2] or 1.0


def _diffs(values: Sequence[float]) -> list[float]:
    return [b - a for a, b in zip(values, values[1:], strict=False)]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _stdev(values: Sequence[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = _mean(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def _quantile(buckets, weights, q: float) -> float:
    target = 0.0
    for (value, _p), weight in zip(buckets, weights, strict=False):
        target += weight
        if target >= q:
            return value
    return buckets[-1][0]


def _interp(xs: Sequence[float], ys: Sequence[float], x: float) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    index = bisect.bisect_right(xs, x)
    x0, x1 = xs[index - 1], xs[index]
    y0, y1 = ys[index - 1], ys[index]
    if x1 - x0 <= EPS:
        return y1
    return _clip(y0 + (y1 - y0) * (x - x0) / (x1 - x0))


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


def _logit(p: float) -> float:
    p = _clip(p, 1e-6, 1 - 1e-6)
    return math.log(p / (1.0 - p))


def _clip(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))
