"""cycle_regime — M2 美林四象限、as-of 扩张窗阈值与状态转移。

口径（SPEC §5.1）：
    * INDPRO/CPIAUCSL 为观测月后 1 期可得，3M 动量折年；ICSA 为观测周后
      1 期可得，以「前 4W 均值 / 当前 4W 均值 - 1」使初请下降对应增长向上；
    * 每个分量只使用 ``available_at <= as_of`` 的历史值计算扩张窗 p40/p60，
      历史跨度不足时该分量不参与，全部不足则 regime=unknown；
    * 分量值在阈值间线性映射为 [0,1] 软分数，多分量等权；PMI 缺失显式降级；
    * 四象限概率由增长/通胀软分数相乘得到；硬分类带 2 日确认与滞回；
    * 转移矩阵使用 Laplace/Dirichlet 平滑，逐格报告 n 与 low_n。

本模块只处理传入数据，不访问或修改 18/19 生产表。无 vintage 的宏观值始终
``revised=true``，重放同一输入得到同一输出。
"""

from __future__ import annotations

import calendar
import copy
import math
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

__all__ = [
    "QUADRANTS",
    "CycleRegime",
    "quadrant_probabilities",
    "stabilize_regimes",
    "build_transition_matrix",
    "build_cycle_regime",
    "backfill_case_regimes",
]

QUADRANTS = ("reflation", "recovery", "overheat", "stagflation")
DEFAULT_THRESHOLDS = (0.4, 0.6)
SENSITIVITY_THRESHOLDS = (0.3, 0.7)


def _utc(moment: datetime) -> datetime:
    return (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )


def _month_later(moment: datetime) -> datetime:
    year, month = (moment.year + 1, 1) if moment.month == 12 else (moment.year, moment.month + 1)
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def _quantile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] * (hi - pos) + ordered[hi] * (pos - lo)


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 8)


def quadrant_probabilities(
    growth_up: float | None, inflation_up: float | None
) -> dict[str, float] | None:
    """增长↑通胀↓=recovery；增长↓通胀↓=reflation，其余同理。"""
    if growth_up is None or inflation_up is None:
        return None
    g = min(max(float(growth_up), 0.0), 1.0)
    i = min(max(float(inflation_up), 0.0), 1.0)
    return {
        "reflation": round((1 - g) * (1 - i), 8),
        "recovery": round(g * (1 - i), 8),
        "overheat": round(g * i, 8),
        "stagflation": round((1 - g) * i, 8),
    }


class _Component:
    """一个宏观动量分量及其 as-of 扩张窗分位。"""

    def __init__(
        self,
        rows: Sequence[tuple[datetime, float]],
        *,
        frequency: str,
        mode: str,
    ) -> None:
        # 同一观测时点只保留最后一条，保证重建幂等。
        by_date: dict[datetime, float] = {}
        for ts, value in rows:
            if value is None:
                continue
            try:
                by_date[_utc(ts)] = float(value)
            except (TypeError, ValueError):
                continue
        ordered = sorted(by_date.items())
        entries: list[tuple[datetime, datetime, float]] = []
        if frequency == "weekly":
            lag, lookback = timedelta(days=7), 7
        else:
            lag, lookback = None, 3
        for i in range(lookback, len(ordered)):
            ts, current = ordered[i]
            if mode == "claims_4w":
                current_avg = sum(v for _, v in ordered[i - 3 : i + 1]) / 4.0
                previous_avg = sum(v for _, v in ordered[i - 7 : i - 3]) / 4.0
                value = previous_avg / current_avg - 1.0 if current_avg > 0 else None
            else:
                previous = ordered[i - lookback][1]
                if mode == "annualized":
                    value = (
                        (current / previous) ** 4.0 - 1.0 if current > 0 and previous > 0 else None
                    )
                else:
                    value = current - previous
            if value is None or not math.isfinite(value):
                continue
            available = ts + lag if lag is not None else _month_later(ts)
            entries.append((available, ts, float(value)))
        self.avail = [item[0] for item in entries]
        self.source = [item[1] for item in entries]
        self.values = [item[2] for item in entries]

    def snapshot(
        self, as_of: datetime, thresholds: tuple[float, float], min_history_days: int
    ) -> tuple[float | None, dict[str, Any], bool]:
        idx = bisect_right(self.avail, as_of)
        if idx == 0:
            return None, {"source_date": None, "value": None, "n": 0}, False
        current = self.values[idx - 1]
        enough = (self.avail[idx - 1] - self.avail[0]).days >= min_history_days and idx >= 2
        info: dict[str, Any] = {
            "source_date": self.source[idx - 1].date().isoformat(),
            "available_at": self.avail[idx - 1].isoformat(),
            "value": _round(current),
            "n": idx,
        }
        if not enough:
            return None, info, True
        history = self.values[:idx]
        lower = _quantile(history, thresholds[0])
        upper = _quantile(history, thresholds[1])
        info["thresholds"] = {
            f"p{int(thresholds[0] * 100)}": _round(lower),
            f"p{int(thresholds[1] * 100)}": _round(upper),
        }
        score = 0.5 if upper == lower else min(max((current - lower) / (upper - lower), 0.0), 1.0)
        return score, info, False


class CycleRegime:
    """可重放的 regime 计算器；所有分位均为截至 as_of 的扩张窗。"""

    def __init__(
        self,
        *,
        indpro: Sequence[tuple[datetime, float]],
        cpi: Sequence[tuple[datetime, float]],
        icsa: Sequence[tuple[datetime, float]] = (),
        pmi: Sequence[tuple[datetime, float]] = (),
        thresholds: tuple[float, float] = DEFAULT_THRESHOLDS,
        min_history_days: int = 1095,
    ) -> None:
        self.indpro = _Component(indpro, frequency="monthly", mode="annualized")
        self.cpi = _Component(cpi, frequency="monthly", mode="annualized")
        self.icsa = _Component(icsa, frequency="weekly", mode="claims_4w")
        self.pmi = _Component(pmi, frequency="monthly", mode="change")
        self.thresholds = thresholds
        self.min_history_days = min_history_days

    def snapshot(self, as_of: datetime) -> dict[str, Any]:
        as_of = _utc(as_of)
        components: dict[str, Any] = {}
        degraded: set[str] = set()
        growth_scores: list[float] = []
        short = False
        for name, component in (("indpro", self.indpro), ("icsa", self.icsa), ("pmi", self.pmi)):
            score, info, was_short = component.snapshot(
                as_of, self.thresholds, self.min_history_days
            )
            components[name] = info
            if score is not None:
                growth_scores.append(score)
            short = short or was_short
        inflation_score, cpi_info, cpi_short = self.cpi.snapshot(
            as_of, self.thresholds, self.min_history_days
        )
        components["cpi"] = cpi_info
        short = short or cpi_short
        if not self.pmi.values:
            degraded.add("pmi_missing")
        if not self.icsa.values:
            degraded.add("icsa_missing")
        if not self.indpro.values:
            degraded.add("indpro_missing")
        if not self.cpi.values:
            degraded.add("cpi_missing")
        if short:
            degraded.add("short_history")
        growth_score = sum(growth_scores) / len(growth_scores) if growth_scores else None
        prob = quadrant_probabilities(growth_score, inflation_score)
        if prob is None:
            quadrant, growth, inflation = "unknown", None, None
            degraded.add("regime_unknown")
        else:
            growth = "up" if growth_score is not None and growth_score >= 0.5 else "down"
            inflation = "up" if inflation_score is not None and inflation_score >= 0.5 else "down"
            quadrant = {
                ("down", "down"): "reflation",
                ("up", "down"): "recovery",
                ("up", "up"): "overheat",
                ("down", "up"): "stagflation",
            }[(growth, inflation)]
        return {
            "trade_date": as_of.date().isoformat(),
            "growth": growth,
            "inflation": inflation,
            "quadrant": quadrant,
            "growth_score": _round(growth_score),
            "inflation_score": _round(inflation_score),
            "prob": prob,
            "components": components,
            "thresholds": {"lower": self.thresholds[0], "upper": self.thresholds[1]},
            "revised": True,
            "degraded": sorted(degraded),
        }


def stabilize_regimes(
    snapshots: Iterable[dict[str, Any]], *, confirmation_days: int = 2
) -> list[dict[str, Any]]:
    """硬象限连续 N 日确认；未确认期间滞回上一已确认状态。"""
    output: list[dict[str, Any]] = []
    committed: dict[str, Any] | None = None
    pending: str | None = None
    pending_days = 0
    duration = 0
    for source in snapshots:
        raw = copy.deepcopy(source)
        candidate = str(raw.get("quadrant") or "unknown")
        if candidate == "unknown":
            committed, pending, pending_days, duration = None, None, 0, 0
            row = raw
        else:
            if committed is None:
                if pending == candidate:
                    pending_days += 1
                else:
                    pending, pending_days = candidate, 1
                if pending_days >= confirmation_days:
                    committed, duration = raw, 1
                    pending, pending_days = None, 0
                else:
                    row = dict(
                        raw,
                        quadrant="unknown",
                        growth=None,
                        inflation=None,
                        prob=None,
                        duration_days=0,
                    )
                    output.append(row)
                    continue
            elif candidate == str(committed.get("quadrant")):
                committed, duration = raw, duration + 1
                pending, pending_days = None, 0
            else:
                if pending == candidate:
                    pending_days += 1
                else:
                    pending, pending_days = candidate, 1
                if pending_days >= confirmation_days:
                    committed, duration = raw, 1
                    pending, pending_days = None, 0
                else:
                    duration += 1
            row = dict(raw)
            row["growth"] = committed.get("growth")
            row["inflation"] = committed.get("inflation")
            row["quadrant"] = committed.get("quadrant")
            row["prob"] = copy.deepcopy(committed.get("prob"))
        row["duration_days"] = duration
        output.append(row)
    return output


def _date(row: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(row["trade_date"])).replace(tzinfo=timezone.utc)
    except (KeyError, ValueError):
        return None


def build_transition_matrix(
    history: Iterable[dict[str, Any]], *, alpha: float = 1.0
) -> dict[str, Any]:
    """相邻已知日频状态计数；unknown/日期断档会阻断转移，禁止跨洞拼接。"""
    counts = {a: dict.fromkeys(QUADRANTS, 0) for a in QUADRANTS}
    ordered = sorted(
        (row for row in history if _date(row) is not None), key=lambda row: str(row["trade_date"])
    )
    previous: dict[str, Any] | None = None
    for row in ordered:
        current_date = _date(row)
        current = str(row.get("quadrant") or "unknown")
        if previous is not None:
            previous_date = _date(previous)
            previous_q = str(previous.get("quadrant") or "unknown")
            adjacent = (
                previous_date is not None
                and current_date is not None
                and (current_date - previous_date).days == 1
            )
            if adjacent and previous_q in QUADRANTS and current in QUADRANTS:
                counts[previous_q][current] += 1
        previous = row
    prob: dict[str, dict[str, float]] = {}
    low_n: dict[str, list[str]] = {}
    row_n: dict[str, int] = {}
    for source in QUADRANTS:
        total = sum(counts[source].values())
        row_n[source] = total
        prob[source] = {
            target: round((counts[source][target] + alpha) / (total + alpha * len(QUADRANTS)), 8)
            for target in QUADRANTS
        }
        low_n[source] = [target for target in QUADRANTS if counts[source][target] < 5]
    return {
        "order": list(QUADRANTS),
        "alpha": alpha,
        "counts": counts,
        "row_n": row_n,
        "prob": prob,
        "low_n": low_n,
    }


def build_cycle_regime(
    *,
    indpro: Sequence[tuple[datetime, float]],
    cpi: Sequence[tuple[datetime, float]],
    icsa: Sequence[tuple[datetime, float]] = (),
    pmi: Sequence[tuple[datetime, float]] = (),
    dates: Sequence[datetime],
    min_history_days: int = 1095,
) -> dict[str, Any]:
    """构建基准 p40/p60 与敏感性 p30/p70 两套日频快照及转移矩阵。"""
    common = {
        "indpro": indpro,
        "cpi": cpi,
        "icsa": icsa,
        "pmi": pmi,
        "min_history_days": min_history_days,
    }
    baseline_engine = CycleRegime(**common, thresholds=DEFAULT_THRESHOLDS)
    alternate_engine = CycleRegime(**common, thresholds=SENSITIVITY_THRESHOLDS)
    baseline_raw = [baseline_engine.snapshot(day) for day in dates]
    alternate_raw = [alternate_engine.snapshot(day) for day in dates]
    baseline = stabilize_regimes(baseline_raw)
    alternate = stabilize_regimes(alternate_raw)
    for row, alt in zip(baseline, alternate, strict=False):
        row["sensitivity"] = {
            "p30_p70": {
                key: copy.deepcopy(alt.get(key))
                for key in ("growth", "inflation", "quadrant", "prob")
            }
        }
    return {
        "daily": baseline,
        "transitions": {
            "p40_p60": build_transition_matrix(baseline),
            "p30_p70": build_transition_matrix(alternate),
        },
    }


def backfill_case_regimes(
    cases: Iterable[dict[str, Any]], history: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """将 release_at 当日已知的 regime 幂等写入案例副本，不修改输入。"""
    ordered = sorted(history, key=lambda row: str(row.get("trade_date") or ""))
    dates = [str(row.get("trade_date") or "") for row in ordered]
    output = copy.deepcopy(list(cases))
    for case in output:
        try:
            release = datetime.fromisoformat(str(case["release_at"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        idx = bisect_right(dates, release.date().isoformat()) - 1
        meta = case.setdefault("meta", {})
        degraded = set(meta.get("degraded") or [])
        degraded.discard("regime_pending_m2")
        if idx < 0:
            case["regime"] = None
            degraded.add("regime_unknown")
        else:
            source = ordered[idx]
            case["regime"] = {
                key: copy.deepcopy(source.get(key))
                for key in ("growth", "inflation", "quadrant", "prob")
            }
            if source.get("quadrant") == "unknown":
                degraded.add("regime_unknown")
            else:
                degraded.discard("regime_unknown")
        meta["degraded"] = sorted(degraded)
    return output
