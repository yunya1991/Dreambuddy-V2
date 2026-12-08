"""只读宏观证据加载：consensus / fedwatch / live PM 场景概率（19 mm_metrics + pm 表）。

本模块只读取，不写入。所有函数接受 ``sqlite3.Connection``（调用方负责 ``mode=ro``）。

用途（P2 #1，2026-12-09 用户确认）：
  * ``backfill_event_results``：给 event_cases 注入 consensus（cpi/nfp）与 pm_implied_bps（fomc）；
  * ``build_event_scenario_evidence``：给即将到来事件算 ``scenario_probabilities``。

口径硬约束：
  * consensus 仅取与 event_cases actual **同量纲**的 forexfactory forecast：
      cpi → ``us_cpi_yy_forecast``（actual 是同比 %），nfp → ``us_nfp_forecast``（actual 是千人）；
    禁止跨量纲（不得用 cpi_mm 对标 yoy actual）。
  * FOMC 无 forecast：场景概率来自 live PM 决策市场或 fedwatch，映射
      hike/increase → above，no change → in_line，cut/decrease → below。
  * 缺 PM / 薄数据标 ``degraded`` 或缺席（返回 None），严禁合成平坦概率。
"""

from __future__ import annotations

import math
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

SCENARIOS = ("above", "in_line", "below")

# event_type → 与 event_cases actual 同量纲的 forecast metric（量纲硬对齐）
FORECAST_METRIC = {
    "cpi": "us_cpi_yy_forecast",  # actual = 同比 %
    "nfp": "us_nfp_forecast",  # actual = 千人
}
FEDWATCH_METRICS = ("hike_prob", "cut_prob", "hold_prob", "effr")

_FOMC_WINDOW_HOURS = 72
_MACRO_WINDOW_HOURS = 72
_FLOAT_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _day_epoch(moment: datetime) -> int:
    return int(moment.astimezone(timezone.utc).timestamp())


def load_consensus(
    conn: sqlite3.Connection, event_type: str, release_at: datetime
) -> tuple[float | None, str | None, int | None]:
    """返回 ``(forecast, metric_name, source_timestamp)``；未命中全 None。

    命中条件：event_type 在 :data:`FORECAST_METRIC` 且 mm_metrics 有 forexfactory 当日 forecast。
    按发布日 UTC 自然日对齐（mm_metrics timestamp = 发布日 15:00 UTC）。
    """
    metric = FORECAST_METRIC.get(str(event_type or ""))
    if not metric:
        return None, None, None
    day_ts = _day_epoch(release_at)
    row = conn.execute(
        "SELECT metric_value, timestamp FROM mm_metrics "
        "WHERE source='forexfactory' AND metric_name=? "
        "AND date(timestamp, 'unixepoch') = date(?, 'unixepoch') "
        "ORDER BY timestamp DESC LIMIT 1",
        (metric, day_ts),
    ).fetchone()
    if not row:
        return None, None, None
    value = _to_float(row[0])
    if value is None:
        return None, None, None
    return value, metric, int(row[1])


def load_fedwatch(conn: sqlite3.Connection, as_of: datetime) -> dict[str, Any] | None:
    """返回最新 ≤ as_of 的 fedwatch 快照 ``{hike_prob, cut_prob, hold_prob, effr, ts}`` 或 None。"""
    cutoff = _day_epoch(as_of)
    out: dict[str, Any] = {}
    latest = 0
    for name in FEDWATCH_METRICS:
        row = conn.execute(
            "SELECT metric_value, timestamp FROM mm_metrics "
            "WHERE sub_category='fedwatch' AND metric_name=? AND timestamp <= ? "
            "ORDER BY timestamp DESC LIMIT 1",
            (name, cutoff),
        ).fetchone()
        if not row:
            continue
        value = _to_float(row[0])
        if value is None:
            continue
        out[name] = value
        latest = max(latest, int(row[1]))
    if not out:
        return None
    out["ts"] = latest
    return out


def fomc_question_to_scenario(question: str) -> str | None:
    """FOMC 决策市场问题 → above(increase/hike) / in_line(no change) / below(decrease/cut)。"""
    text = (question or "").lower()
    if "fed" not in text and "interest rate" not in text and "rates" not in text:
        return None
    if "no change" in text:
        return "in_line"
    if "increase" in text or "hike" in text or "raise" in text:
        return "above"
    if "decrease" in text or "cut" in text or "lower" in text or "reduce" in text:
        return "below"
    return None


def _yes_probability(
    conn: sqlite3.Connection, market_uid: str, as_of: datetime
) -> tuple[float | None, str | None]:
    """返回 (yes_probability, latest_received_at)；无报价返回 (None, None)。

    优先 Yes outcome 的 mid；只有 No 时用 1 - mid(No)。mid = (bid+ask)/2。
    """
    as_of_iso = as_of.astimezone(timezone.utc).isoformat()
    # pm_outcomes 按市场版本保留重复 outcome；直接 join 会把每段报价历史放大数千倍。
    outcomes = conn.execute(
        "SELECT DISTINCT outcome_uid, label FROM pm_outcomes WHERE market_uid = ?",
        (market_uid,),
    ).fetchall()
    yes_mid: float | None = None
    no_mid: float | None = None
    latest: str | None = None
    for outcome_uid, label in outcomes:
        rows = conn.execute(
            "SELECT bid, ask, received_at FROM pm_outcome_quotes "
            "WHERE outcome_uid = ? AND market_uid = ? AND received_at <= ? "
            "ORDER BY received_at DESC",
            (outcome_uid, market_uid, as_of_iso),
        )
        for bid, ask, received_at in rows:
            if latest is None or received_at > latest:
                latest = received_at
            mid_bid, mid_ask = _to_float(bid), _to_float(ask)
            if mid_bid is None or mid_ask is None:
                continue
            mid = (mid_bid + mid_ask) / 2.0
            if label == "Yes":
                yes_mid = mid
            elif label == "No":
                no_mid = mid
            break
    if yes_mid is not None:
        return yes_mid, latest
    if no_mid is not None:
        prob = 1.0 - no_mid
        return max(0.0, min(1.0, prob)), latest
    return None, None


def _normalize(probabilities: dict[str, float]) -> tuple[dict[str, float], bool]:
    total = sum(probabilities.values())
    if total <= 0:
        return dict.fromkeys(SCENARIOS, 0.0), True
    normalized = {s: probabilities[s] / total for s in SCENARIOS}
    return normalized, not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-6)


def load_fomc_live_scenario(
    conn: sqlite3.Connection,
    *,
    release_at: datetime,
    as_of: datetime,
    window_hours: int = _FOMC_WINDOW_HOURS,
) -> dict[str, Any] | None:
    """聚合 live PM FOMC 决策市场 → 三场景概率。无市场返回 None。"""
    start = (release_at - timedelta(hours=window_hours)).isoformat()
    end = (release_at + timedelta(hours=window_hours)).isoformat()
    rows = conn.execute(
        "SELECT market_uid, question, close_time FROM pm_market_versions "
        "WHERE close_time BETWEEN ? AND ? ORDER BY close_time DESC",
        (start, end),
    ).fetchall()
    buckets: dict[str, float] = dict.fromkeys(SCENARIOS, 0.0)
    markets: list[str] = []
    seen: set[str] = set()
    degraded: list[str] = []
    for market_uid, question, _close in rows:
        scenario = fomc_question_to_scenario(question or "")
        if scenario is None or market_uid in seen:
            continue
        seen.add(market_uid)
        prob, _received = _yes_probability(conn, market_uid, as_of)
        if prob is None:
            degraded.append(f"pm_no_quote:{market_uid}")
            continue
        buckets[scenario] += prob
        markets.append(market_uid)
    if not markets:
        return None
    raw_total = sum(buckets.values())
    probabilities, normalized = _normalize(buckets)
    if normalized:
        degraded.append("scenario_probability_normalized")
    if raw_total < 0.5 or raw_total > 1.5:
        degraded.append("pm_probability_sum_out_of_range")
    if any(buckets[s] <= 0 for s in SCENARIOS):
        degraded.append("scenario_uncovered")
    return {
        "scenario_probabilities": probabilities,
        "source": "prediction_market",
        "markets": markets,
        "degraded": degraded,
        "as_of": as_of.astimezone(timezone.utc).isoformat(),
    }


def fedwatch_to_scenario(fedwatch: dict[str, Any]) -> dict[str, float]:
    """fedwalk hike/cut/hold → above/in_line/below（归一化）。"""
    raw = {
        "above": float(fedwatch.get("hike_prob") or 0.0),
        "in_line": float(fedwatch.get("hold_prob") or 0.0),
        "below": float(fedwatch.get("cut_prob") or 0.0),
    }
    probabilities, _ = _normalize(raw)
    return probabilities


def _macro_range_from_question(question: str) -> tuple[float, float] | None:
    """从区间市场问题解析 [lo, hi]，如 'between 100 and 150 jobs' → (100.0, 150.0)。"""
    text = question or ""
    if "between" not in text.lower():
        return None
    numbers = [float(x) for x in _FLOAT_RE.findall(text)]
    if len(numbers) < 2:
        return None
    lo, hi = sorted(numbers[:2])
    return lo, hi


def _macro_question_is_range(question: str, entity_keywords: tuple[str, ...]) -> bool:
    text = (question or "").lower()
    return any(k in text for k in entity_keywords) and "between" in text


def load_macro_live_scenario(
    conn: sqlite3.Connection,
    *,
    event_type: str,
    release_at: datetime,
    consensus: float | None,
    as_of: datetime,
    window_hours: int = _MACRO_WINDOW_HOURS,
) -> dict[str, Any] | None:
    """聚合 live PM 区间市场（CPI/NFP）相对 consensus → 三场景概率。

    区间全部在 consensus 之下 → below；全部之上 → above；含 consensus → in_line。
    无 consensus 或无 live 市场返回 None（不伪造）。
    """
    if consensus is None:
        return None
    keywords = (
        ("cpi",) if event_type == "cpi" else ("jobs", "nonfarm", "payroll", "nfp", "employment")
    )
    start = (release_at - timedelta(hours=window_hours)).isoformat()
    end = (release_at + timedelta(hours=window_hours)).isoformat()
    rows = conn.execute(
        "SELECT market_uid, question, close_time FROM pm_market_versions "
        "WHERE close_time BETWEEN ? AND ? ORDER BY close_time DESC",
        (start, end),
    ).fetchall()
    buckets: dict[str, float] = dict.fromkeys(SCENARIOS, 0.0)
    markets: list[str] = []
    degraded: list[str] = []
    seen: set[str] = set()
    for market_uid, question, _close in rows:
        if not _macro_question_is_range(question, keywords) or market_uid in seen:
            continue
        seen.add(market_uid)
        rng = _macro_range_from_question(question)
        if rng is None:
            degraded.append(f"pm_range_unparseable:{market_uid}")
            continue
        lo, hi = rng
        if hi < consensus:
            scenario = "below"
        elif lo > consensus:
            scenario = "above"
        else:
            scenario = "in_line"
        prob, _received = _yes_probability(conn, market_uid, as_of)
        if prob is None:
            degraded.append(f"pm_no_quote:{market_uid}")
            continue
        buckets[scenario] += prob
        markets.append(market_uid)
    if not markets:
        return None
    raw_total = sum(buckets.values())
    probabilities, normalized = _normalize(buckets)
    if normalized:
        degraded.append("scenario_probability_normalized")
    if raw_total < 0.5 or raw_total > 1.5:
        degraded.append("pm_probability_sum_out_of_range")
    if any(buckets[s] <= 0 for s in SCENARIOS):
        degraded.append("scenario_uncovered")
    return {
        "scenario_probabilities": probabilities,
        "source": "prediction_market",
        "markets": markets,
        "degraded": degraded,
        "as_of": as_of.astimezone(timezone.utc).isoformat(),
    }
