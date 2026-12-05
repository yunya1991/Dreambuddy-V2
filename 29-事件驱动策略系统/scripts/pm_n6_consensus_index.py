#!/usr/bin/env python3
"""N6 多场加权市场共识评测（SPEC-29 PM 多场加权共识 v0.1 / P1）。

只读、离线（默认只读本地缓存，不发请求）、shadow。

流程：
1. 把 Polymarket / Kalshi 市场都抽成同命题 key
   ``(entity, action, value, period, kind, value_hi)``；
2. 事件时间 ``T = min(各场 close_time)``（作为官方公布时间的代理）；
3. 预注册快照：E1 = T−24h（主口径），E1' = T−1h（敏感性）。每个市场取
   ``t ≤ snapshot`` 的最后一条报价，剔除 ``t ≥ T``、``p ∈ {0,1}``、
   报价距 snapshot > 24h、``close_time ≤ snapshot``；
4. 权重 W0 等权 / W1 线性 / W2 sqrt / W3 sqrt+封顶（cap 默认 0.7）。
   规模必须是**事件时点**的 PIT 快照（Kalshi 蜡烛的 24h 量或未平仓），
   Polymarket 缓存缺规模 → 等权 + ``degraded=size_missing``，禁止用当前总量回填；
5. expanding 样本外 Brier 对照 + G-PMI 门禁；未全过写 ``shadow_only``。

PM 仍 shadow：不生成方向、不定仓、不 live、不接 M1。

    python3 scripts/pm_n6_consensus_index.py
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DAL_ROOT = BASE_DIR.parent / "19-数据访问层"
for _path in (BASE_DIR, DAL_ROOT, BASE_DIR / "scripts"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven import pm_dal_source  # noqa: E402
from event_driven.pm_consensus_index import weighted_consensus  # noqa: E402
from event_driven.pm_proposition import extract_market_proposition  # noqa: E402
from pm_n2_cross_venue import (  # noqa: E402
    _hourly_prices,
    _parse_time,
    _poly_yes_token,
    load_json,
)

SCHEME_ORDER = ("W0", "W1", "W2", "W3")
DEFAULT_CAP = 0.7
PRIMARY_SNAPSHOT_SEC = 24 * 3600
SENSITIVITY_SNAPSHOT_SEC = 3600
MAX_QUOTE_AGE_SEC = 24 * 3600
FORWARD_HORIZON_SEC = 24 * 3600


def _to_float(value) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()


def proposition_key(prop) -> tuple:
    """同命题对齐键；``value_hi`` 参与区分区间命题。"""
    value_hi = None if prop.value_hi is None else round(float(prop.value_hi), 4)
    return (
        prop.entity,
        prop.action,
        round(float(prop.value), 4),
        prop.period,
        prop.kind,
        value_hi,
    )


def scheme_specs(cap: float = DEFAULT_CAP) -> dict[str, tuple[str, float]]:
    """预注册权重方案；W2 不封顶，W3 = W2 + 单场封顶。"""
    return {
        "W0": ("equal", 1.0),
        "W1": ("linear", 1.0),
        "W2": ("sqrt", 1.0),
        "W3": ("sqrt", float(cap)),
    }


def merge_cached_points(cache: dict, prefix: str) -> list[dict]:
    """把缓存里 ``<prefix>:<start>:<end>`` 的所有窗口合并，按时间去重排序。"""
    merged: dict[int, dict] = {}
    needle = f"{prefix}:"
    for key, points in cache.items():
        if not key.startswith(needle):
            continue
        for point in points or []:
            raw_ts = point.get("t")
            if raw_ts is None:
                raw_ts = point.get("end_period_ts")
            if raw_ts is None:
                continue
            merged.setdefault(int(raw_ts), point)
    return [merged[ts] for ts in sorted(merged)]


def _poly_outcome(detail: dict) -> int | None:
    """仅已结算市场取 YES 结算价（0/1）；未结算返回 None。"""
    if not detail or not detail.get("closed"):
        return None
    raw = detail.get("outcomePrices")
    try:
        prices = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return None
    if not prices:
        return None
    first = _to_float(prices[0])
    if first not in (0.0, 1.0):
        return None
    return int(first)


def _kalshi_outcome(market: dict) -> int | None:
    result = str(market.get("result") or "").lower()
    if result == "yes":
        return 1
    if result == "no":
        return 0
    return None


def _market_text(market: dict, fields: tuple[str, ...]) -> str:
    return " ".join(str(market.get(key) or "") for key in fields)


def build_poly_venues(
    poly_markets: list[dict],
    detail_cache: dict,
    price_cache: dict,
    size_series: dict | None = None,
) -> dict[tuple, list[dict]]:
    out: dict[tuple, list[dict]] = {}
    for market in poly_markets:
        uid = market.get("market_uid")
        close = _parse_time(market.get("close_time"))
        if not uid or close is None:
            continue
        text = _market_text(market, ("question", "event_title", "group_item_title"))
        props = extract_market_proposition(text, close_time=close)
        if not props or not props[0].period:
            continue
        key = proposition_key(props[0])
        if key in out:
            continue
        detail = detail_cache.get(uid) or {}
        token = _poly_yes_token(detail)
        points = merge_cached_points(price_cache, token) if token else []
        out.setdefault(key, []).append(
            {
                "venue": "polymarket",
                "uid": uid,
                "close_ts": int(close.timestamp()),
                "hourly": _hourly_prices(points, venue="polymarket") if points else {},
                "candles": [],
                "size_series": (size_series or {}).get(uid, []),
                "outcome": _poly_outcome(detail),
            }
        )
    return out


def build_poly_venues_dal(
    poly_markets: list[dict],
    *,
    db_path: str | None = None,
    repo=None,
    lookback_days: int = 30,
) -> dict[tuple, list[dict]]:
    """从 18→19 DAL 的 1h K 线构建 Poly 场次；价格按 ``as_of=close_time`` PIT。"""
    out: dict[tuple, list[dict]] = {}
    for market in poly_markets:
        uid = market.get("market_uid")
        close = _parse_time(market.get("close_time"))
        if not uid or close is None:
            continue
        text = _market_text(market, ("question", "event_title", "group_item_title"))
        props = extract_market_proposition(text, close_time=close)
        if not props or not props[0].period:
            continue
        key = proposition_key(props[0])
        if key in out:
            continue
        hourly, _ = pm_dal_source.load_hourly_prices(
            db_path,
            market_uid=str(uid),
            close_ts=close,
            lookback_days=lookback_days,
            repo=repo,
        )
        out.setdefault(key, []).append(
            {
                "venue": "polymarket",
                "uid": uid,
                "close_ts": int(close.timestamp()),
                "hourly": hourly,
                "candles": [],
                "size_series": [],
                "outcome": None,
            }
        )
    return out


def attach_dal_sizes(
    venues_by_key: dict[tuple, list[dict]],
    *,
    db_path: str | None = None,
    repo=None,
) -> None:
    """给每个 Poly 场次补 DAL PIT 规模：as_of 分别取 T−24h 与 T−1h。"""
    for venues in venues_by_key.values():
        event_ts = min(int(venue["close_ts"]) for venue in venues)
        for snapshot_sec in (PRIMARY_SNAPSHOT_SEC, SENSITIVITY_SNAPSHOT_SEC):
            snapshot_ts = event_ts - snapshot_sec
            as_of = datetime.fromtimestamp(snapshot_ts, tz=timezone.utc)
            fields_by_uid, _ = pm_dal_source.load_snapshot_fields(
                db_path,
                uids=[str(venue["uid"]) for venue in venues],
                as_of=as_of,
                repo=repo,
            )
            for venue in venues:
                entry = fields_by_uid.get(str(venue["uid"]))
                if not entry:
                    continue
                selected = pm_dal_source.select_size_from_fields(entry.get("fields") or {})
                if not selected:
                    continue
                venue["size_series"].append(
                    {
                        "as_of_ts": snapshot_ts,
                        "size": selected["size"],
                        "source": selected["source"],
                        "source_kind": "dal_snapshot",
                        "available_at": entry.get("available_at"),
                    }
                )


def build_kalshi_venues(kalshi_markets: list[dict], candle_cache: dict) -> dict[tuple, list[dict]]:
    out: dict[tuple, list[dict]] = {}
    for market in kalshi_markets:
        ticker = str(market.get("ticker") or "")
        close = _parse_time(market.get("close_time") or market.get("expiration_time"))
        if not ticker or close is None:
            continue
        props = extract_market_proposition(str(market.get("title") or ""), close_time=close)
        if not props or not props[0].period:
            continue
        key = proposition_key(props[0])
        if key in out:
            continue
        candles = merge_cached_points(candle_cache, ticker)
        out.setdefault(key, []).append(
            {
                "venue": "kalshi",
                "uid": ticker,
                "close_ts": int(close.timestamp()),
                "hourly": _hourly_prices(candles, venue="kalshi") if candles else {},
                "candles": candles,
                "outcome": _kalshi_outcome(market),
            }
        )
    return out


def latest_quote(hourly: dict[int, float], snapshot_ts: int) -> dict | None:
    """取 ``t ≤ snapshot`` 的最后一条有效报价；过期/结算价返回 None。"""
    best: tuple[int, float] | None = None
    for hour, price in hourly.items():
        ts = int(hour) * 3600
        if ts > snapshot_ts:
            continue
        if best is None or ts > best[0]:
            best = (ts, float(price))
    if best is None:
        return None
    ts, price = best
    if snapshot_ts - ts > MAX_QUOTE_AGE_SEC:
        return None
    if price <= 0.0 or price >= 1.0:
        return None
    return {"quote_ts": ts, "price": price, "age_sec": snapshot_ts - ts}


def size_at_snapshot(candles: list[dict], snapshot_ts: int) -> dict | None:
    """PIT 规模：只用 ``end_period_ts ≤ snapshot`` 的蜡烛，禁止前视。

    优先级：近 24h 成交量 > 未平仓（OI）。没有可用规模返回 None（调用方降级等权）。
    """
    past = [
        candle
        for candle in candles
        if candle.get("end_period_ts") is not None and int(candle["end_period_ts"]) <= snapshot_ts
    ]
    if not past:
        return None
    past.sort(key=lambda candle: int(candle["end_period_ts"]))
    window_start = snapshot_ts - 24 * 3600
    volume_24h = 0.0
    for candle in past:
        if int(candle["end_period_ts"]) <= window_start:
            continue
        volume = _to_float(candle.get("volume_fp"))
        if volume is not None and volume > 0:
            volume_24h += volume
    size_ts = int(past[-1]["end_period_ts"])
    if volume_24h > 0:
        return {"size": volume_24h, "source": "volume_24h", "snapshot_ts": size_ts}
    open_interest = _to_float(past[-1].get("open_interest_fp"))
    if open_interest is not None and open_interest > 0:
        return {"size": open_interest, "source": "open_interest", "snapshot_ts": size_ts}
    return None


def forward_vol(
    hourly: dict[int, float], snapshot_ts: int, horizon_sec: int = FORWARD_HORIZON_SEC
) -> float | None:
    """快照后 24h 内逐小时价格差分的标准差；样本不足返回 None。"""
    hours = sorted(
        int(hour) for hour in hourly if snapshot_ts < int(hour) * 3600 <= snapshot_ts + horizon_sec
    )
    diffs = [hourly[b] - hourly[a] for a, b in zip(hours, hours[1:], strict=False) if b == a + 1]
    if len(diffs) < 2:
        return None
    mean = sum(diffs) / len(diffs)
    return math.sqrt(sum((diff - mean) ** 2 for diff in diffs) / len(diffs))


def _pit_size_entry(series: list[dict], snapshot_ts: int) -> dict | None:
    """取 ``as_of_ts ≤ snapshot`` 的最近一条规模快照；晚于事件的一律拒绝（PIT）。"""
    eligible = [
        entry
        for entry in series
        if entry.get("as_of_ts") is not None
        and int(entry["as_of_ts"]) <= snapshot_ts
        and entry.get("size") is not None
        and float(entry["size"]) > 0
    ]
    if not eligible:
        return None
    return max(eligible, key=lambda entry: int(entry["as_of_ts"]))


def consensus_for_key(
    key: tuple,
    event_ts: int,
    venues: list[dict],
    *,
    snapshot_sec: int,
    cap: float = DEFAULT_CAP,
) -> dict:
    """同命题多场在同一个 snapshot 上做加权共识。"""
    snapshot_ts = int(event_ts) - int(snapshot_sec)
    valid: list[dict] = []
    valid_sources: list[dict] = []
    skipped: list[dict] = []
    for venue in venues:
        close_ts = venue.get("close_ts")
        if close_ts is not None and int(close_ts) <= snapshot_ts:
            skipped.append({"venue": venue["venue"], "reason": "closed_at_snapshot"})
            continue
        quote = latest_quote(venue.get("hourly") or {}, snapshot_ts)
        if quote is None:
            skipped.append({"venue": venue["venue"], "reason": "no_valid_quote"})
            continue
        size = None
        size_source = None
        size_ts = None
        size_note = None
        candles = venue.get("candles") or []
        if candles:
            sized = size_at_snapshot(candles, snapshot_ts)
            if sized:
                size = sized["size"]
                size_source = sized["source"]
                size_ts = sized["snapshot_ts"]
        series = venue.get("size_series") or []
        if size is None:
            entry = _pit_size_entry(series, snapshot_ts)
            if entry is not None:
                size = float(entry["size"])
                size_source = entry.get("source")
                size_ts = int(entry["as_of_ts"])
            elif series:
                size_note = "size_snapshot_after_event"
        valid.append(
            {
                "venue": venue["venue"],
                "uid": venue.get("uid"),
                "price": quote["price"],
                "age_sec": quote["age_sec"],
                "size": size,
                "size_source": size_source,
                "size_ts": size_ts,
                "size_note": size_note,
            }
        )
        valid_sources.append({"venue": venue["venue"], "hourly": venue.get("hourly") or {}})

    base = {
        "key": list(key),
        "event_ts": int(event_ts),
        "snapshot_ts": snapshot_ts,
        "snapshot": _iso(snapshot_ts),
        "skipped": skipped,
    }
    if len(valid) < 2:
        return {**base, "status": "insufficient_venues", "valid_venues": len(valid)}

    prices = [item["price"] for item in valid]
    sizes = [item["size"] for item in valid]
    sizes_used = all(size is not None and size > 0 for size in sizes)
    consensus = {
        name: weighted_consensus(prices, sizes if sizes_used else None, scheme=scheme, cap=cap_n)
        for name, (scheme, cap_n) in scheme_specs(cap).items()
    }
    default = consensus["W3"]
    ordered = sorted(valid_sources, key=lambda item: item["venue"] != "polymarket")
    forward = None
    for candidate in ordered:
        forward = forward_vol(candidate.get("hourly") or {}, snapshot_ts)
        if forward is not None:
            break
    outcomes = [
        item_outcome for item_outcome in _venue_outcomes(venues) if item_outcome is not None
    ]
    outcome_conflict = len(set(outcomes)) > 1
    return {
        **base,
        "status": "ok",
        "n_venues": len(valid),
        "venues": valid,
        "sizes_used": sizes_used,
        "consensus": consensus,
        "p_mkt": default["p_mkt"],
        "disp": default["disp"],
        "confidence": default["confidence"],
        "degraded": default["degraded"],
        "fwd_vol": forward,
        "outcome": outcomes[0] if outcomes and not outcome_conflict else None,
        "outcome_conflict": outcome_conflict,
    }


def _venue_outcomes(venues: list[dict]) -> list[int | None]:
    return [venue.get("outcome") for venue in venues]


def _brier_sq(record: dict, scheme: str) -> float:
    return (record["consensus"][scheme]["p_mkt"] - record["outcome"]) ** 2


def expanding_brier(records: list[dict], *, warmup: int | None = None) -> dict:
    """样本外 Brier：静态方案 + 仅用历史的 expanding 选择（无前视）。"""
    ordered = sorted(records, key=lambda record: record["event_ts"])
    count = len(ordered)
    if warmup is None:
        warmup = max(5, (count + 1) // 2)
    if count <= warmup:
        return {"status": "insufficient_sample", "n": count, "warmup": warmup}

    schemes = list(SCHEME_ORDER)
    oos = ordered[warmup:]
    static = {
        scheme: sum(_brier_sq(record, scheme) for record in oos) / len(oos) for scheme in schemes
    }

    adaptive_total = 0.0
    picks: list[str] = []
    for index in range(warmup, count):
        history = ordered[:index]
        cumulative = {
            scheme: sum(_brier_sq(record, scheme) for record in history) / len(history)
            for scheme in schemes
        }
        best = min(schemes, key=lambda scheme: (cumulative[scheme], schemes.index(scheme)))
        picks.append(best)
        adaptive_total += _brier_sq(ordered[index], best)

    single: dict[str, float] = {}
    for name in ("polymarket", "kalshi"):
        squares = [
            (venue["price"] - record["outcome"]) ** 2
            for record in oos
            for venue in record["venues"]
            if venue["venue"] == name
        ]
        if squares:
            single[name] = sum(squares) / len(squares)
    best_single_venue = min(single, key=single.get) if single else None

    return {
        "status": "ok",
        "n": count,
        "warmup": warmup,
        "oos": len(oos),
        "static": static,
        "adaptive": adaptive_total / len(oos),
        "adaptive_picks": picks,
        "adaptive_counts": {scheme: picks.count(scheme) for scheme in schemes},
        "single_venue": single,
        "best_single_venue": best_single_venue,
        "best_single_brier": single.get(best_single_venue) if best_single_venue else None,
    }


def weighting_gate(brier: dict, *, eps: float = 1e-12) -> dict:
    """G-PMI-2：默认 W3 的样本外 Brier ≤ 等权 W0，且 ≤ 最佳单场。"""
    if brier.get("status") != "ok":
        return {
            "id": "G-PMI-2",
            "pass": False,
            "reason": "insufficient_sample",
            "flag": "weighting_no_gain",
        }
    weighted = brier["static"]["W3"]
    equal = brier["static"]["W0"]
    best_single = brier.get("best_single_brier")
    cond_equal = weighted <= equal + eps
    cond_single = best_single is None or weighted <= best_single + eps
    return {
        "id": "G-PMI-2",
        "pass": bool(cond_equal and cond_single),
        "weighted_brier": weighted,
        "equal_brier": equal,
        "best_single_brier": best_single,
        "flag": "weighting_no_gain",
    }


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = (position + end) / 2.0 + 1.0
        for index in range(position, end + 1):
            ranks[order[index]] = average
        position = end + 1
    return ranks


def rank_ic(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    count = len(rx)
    mean_x, mean_y = sum(rx) / count, sum(ry) / count
    cov = sum((a - mean_x) * (b - mean_y) for a, b in zip(rx, ry, strict=True))
    var_x = sum((a - mean_x) ** 2 for a in rx)
    var_y = sum((b - mean_y) ** 2 for b in ry)
    if var_x <= 0 or var_y <= 0:
        return None
    return cov / math.sqrt(var_x * var_y)


def spearman_p(ic: float | None, count: int) -> float | None:
    """正态近似双侧 p 值；仅用于 BH 粗筛，不替代精确检验。"""
    if ic is None or count < 4:
        return None
    clipped = max(-0.999999, min(0.999999, float(ic)))
    t_stat = clipped * math.sqrt((count - 2) / (1.0 - clipped * clipped))
    return math.erfc(abs(t_stat) / math.sqrt(2.0))


def bh_any(p_values: list[float], *, alpha: float = 0.05) -> bool:
    total = len(p_values)
    if total == 0:
        return False
    for position, p_value in enumerate(sorted(p_values), start=1):
        if p_value <= alpha * position / total:
            return True
    return False


def dispersion_gate(
    records: list[dict], *, min_n: int = 30, ic_min: float = 0.05, windows: int = 4
) -> dict:
    """G-PMI-3：`disp` 对随后 24h 波动有稳定正 IC。"""
    samples = [
        record
        for record in records
        if record.get("disp") is not None and record.get("fwd_vol") is not None
    ]
    samples.sort(key=lambda record: record["event_ts"])
    if len(samples) < min_n:
        return {
            "id": "G-PMI-3",
            "pass": False,
            "reason": "insufficient_sample",
            "n": len(samples),
            "flag": "dispersion_not_predictive",
        }
    ic = rank_ic(
        [record["disp"] for record in samples],
        [record["fwd_vol"] for record in samples],
    )
    chunk_ics: list[float] = []
    chunk_ps: list[float] = []
    for window in range(windows):
        start = int(window * len(samples) / windows)
        end = int((window + 1) * len(samples) / windows)
        chunk = samples[start:end]
        chunk_ic = rank_ic(
            [record["disp"] for record in chunk],
            [record["fwd_vol"] for record in chunk],
        )
        if chunk_ic is None:
            continue
        chunk_ics.append(chunk_ic)
        p_value = spearman_p(chunk_ic, len(chunk))
        if p_value is not None:
            chunk_ps.append(p_value)
    positive = sum(1 for value in chunk_ics if value > 0)
    stable = positive >= 3 and len(chunk_ics) >= 3
    significant = bh_any(chunk_ps)
    passed = bool(ic is not None and ic >= ic_min and stable and significant)
    return {
        "id": "G-PMI-3",
        "pass": passed,
        "n": len(samples),
        "ic": ic,
        "window_ics": chunk_ics,
        "positive_windows": positive,
        "bh_significant": significant,
        "flag": "dispersion_not_predictive",
    }


def pit_gate(records: list[dict]) -> dict:
    """G-PMI-4：规模快照必须 PIT；缺规模只标 degraded，不算违规。"""
    violations: list[dict] = []
    missing = 0
    for record in records:
        snapshot_ts = record["snapshot_ts"]
        for venue in record["venues"]:
            if venue.get("size") is None:
                missing += 1
                continue
            size_ts = venue.get("size_ts")
            if size_ts is not None and int(size_ts) > snapshot_ts:
                violations.append(
                    {
                        "key": record["key"],
                        "venue": venue["venue"],
                        "size_ts": int(size_ts),
                        "snapshot_ts": snapshot_ts,
                    }
                )
    return {
        "id": "G-PMI-4",
        "pass": not violations,
        "violations": violations,
        "size_missing_venues": missing,
        "flag": "pit_violation",
    }


def _coverage_gate(multi_venue: int, min_coverage: int) -> dict:
    return {
        "id": "G-PMI-1",
        "pass": multi_venue >= min_coverage,
        "value": multi_venue,
        "threshold": min_coverage,
        "flag": "insufficient_multi_venue",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="N6 多场加权市场共识评测（只读/shadow）")
    parser.add_argument(
        "--poly-cache",
        default=str(BASE_DIR / "ml_data/experiments/pm_markets_n0_cache_local.json"),
    )
    parser.add_argument(
        "--poly-detail-cache",
        default=str(BASE_DIR / "ml_data/experiments/pm_n1_market_cache_local.json"),
    )
    parser.add_argument(
        "--poly-price-cache",
        default=str(BASE_DIR / "ml_data/experiments/pm_n2_poly_prices_local.json"),
    )
    parser.add_argument(
        "--kalshi-markets",
        default=str(BASE_DIR / "ml_data/experiments/pm_n2_kalshi_markets_local.json"),
    )
    parser.add_argument(
        "--kalshi-candle-cache",
        default=str(BASE_DIR / "ml_data/experiments/pm_n2_kalshi_candles_local.json"),
    )
    parser.add_argument("--min-coverage", type=int, default=100)
    parser.add_argument("--cap", type=float, default=DEFAULT_CAP)
    parser.add_argument(
        "--source",
        choices=("local", "dal"),
        default="local",
        help="价格/规模来源：local 读本地缓存；dal 读 18→19 DAL pm_outcome_quotes/pm_market_snapshots",
    )
    parser.add_argument("--dal-db", default="", help="19 DAL 路径；默认 dreambuddy_core.db")
    parser.add_argument(
        "--poly-size-cache",
        default=str(BASE_DIR / "ml_data/experiments/pm_poly_size_snapshot_local.json"),
        help="Polymarket 规模快照（as_of_ts ≤ snapshot 才可用，PIT）",
    )
    parser.add_argument(
        "--out",
        default=str(BASE_DIR / "ml_data/experiments/pm_n6_consensus_index_local.json"),
    )
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    poly_markets = load_json(Path(args.poly_cache), [])
    kalshi_markets = load_json(Path(args.kalshi_markets), [])
    detail_cache = load_json(Path(args.poly_detail_cache), {})
    price_cache = load_json(Path(args.poly_price_cache), {})
    candle_cache = load_json(Path(args.kalshi_candle_cache), {})
    size_cache = load_json(Path(args.poly_size_cache), {})
    size_series = size_cache.get("series") or {}

    poly_venues = (
        build_poly_venues_dal(poly_markets, db_path=args.dal_db or None)
        if args.source == "dal"
        else build_poly_venues(poly_markets, detail_cache, price_cache, size_series)
    )
    if args.source == "dal":
        attach_dal_sizes(poly_venues, db_path=args.dal_db or None)
    kalshi_venues = build_kalshi_venues(kalshi_markets, candle_cache)
    shared_keys = sorted(set(poly_venues) & set(kalshi_venues))

    records: list[dict] = []
    sensitivity: list[dict] = []
    insufficient: list[dict] = []
    for key in shared_keys:
        venues = poly_venues[key] + kalshi_venues[key]
        event_ts = min(int(venue["close_ts"]) for venue in venues)
        primary = consensus_for_key(
            key,
            event_ts,
            venues,
            snapshot_sec=PRIMARY_SNAPSHOT_SEC,
            cap=args.cap,
        )
        if primary["status"] == "ok":
            records.append(primary)
        else:
            insufficient.append(primary)
        sens = consensus_for_key(
            key,
            event_ts,
            venues,
            snapshot_sec=SENSITIVITY_SNAPSHOT_SEC,
            cap=args.cap,
        )
        if sens["status"] == "ok":
            sensitivity.append(sens)

    evaluable = [record for record in records if record.get("outcome") is not None]
    brier = expanding_brier(evaluable)
    brier_sensitivity = expanding_brier(
        [record for record in sensitivity if record.get("outcome") is not None]
    )
    gates = [
        _coverage_gate(len(records), args.min_coverage),
        weighting_gate(brier),
        dispersion_gate(records),
        pit_gate(records),
    ]
    verdict = (
        "pm_consensus_index_pass"
        if all(gate["pass"] for gate in gates)
        else "pm_consensus_index_shadow_only"
    )

    report = {
        "as_of": now.isoformat(),
        "spec": "SPEC-29 PM 多场加权共识 v0.1 / P1（E1=T−24h；E1'=T−1h）",
        "mode": "shadow_readonly",
        "inputs": {
            "source": args.source,
            "poly_propositions": len(poly_venues),
            "kalshi_propositions": len(kalshi_venues),
            "two_venue_keys": len(shared_keys),
        },
        "coverage": {
            "multi_venue_consensus": len(records),
            "with_outcome": len(evaluable),
            "insufficient_venues": len(insufficient),
        },
        "snapshots": {
            "primary_sec": PRIMARY_SNAPSHOT_SEC,
            "sensitivity_sec": SENSITIVITY_SNAPSHOT_SEC,
            "max_quote_age_sec": MAX_QUOTE_AGE_SEC,
        },
        "poly_size_snapshot": {
            "path": args.poly_size_cache,
            "as_of": size_cache.get("as_of"),
            "uids": len(size_series),
        },
        "schemes": {
            name: f"{scheme}(cap={cap_n})"
            for name, (scheme, cap_n) in scheme_specs(args.cap).items()
        },
        "records": records,
        "insufficient_venues": insufficient,
        "sensitivity": {
            "count": len(sensitivity),
            "records": sensitivity,
        },
        "brier_primary": brier,
        "brier_sensitivity": brier_sensitivity,
        "gates": gates,
        "verdict": verdict,
        "note": "PM 仍 shadow：不生成方向、不定仓、不 live、不接 M1",
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[n6] poly_props={len(poly_venues)} kalshi_props={len(kalshi_venues)} "
        f"shared={len(shared_keys)} consensus={len(records)} with_outcome={len(evaluable)}"
    )
    for gate in gates:
        reason = gate.get("reason") or gate.get("flag")
        print(f"[n6] {gate['id']} pass={gate['pass']} ({reason})")
    print(f"[n6] verdict={verdict} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
