#!/usr/bin/env python3
"""N2 跨场同命题评测（SPEC-29 §17.9）：Polymarket × Kalshi 同题市场分歧 `pm_cross_venue_disp`。

流程：Poly 市场缓存抽命题 → Kalshi 宏观系列抽命题 → 严格同命题匹配
（entity+action+value+period+kind 全等）→ 双场价格按小时对齐 →
`disp_t = |p_poly − p_kalshi|` → 按「场 × UTC 日」计算 disp 与随后 24h
实现波动（Poly 1h 价格差分标准差）的 Spearman IC。

门禁：同命题覆盖 ≥50 场且 disp 与后续波动 IC ≥0.05。
不足 50 场输出 `insufficient_coverage`，不得视为通过。PM 仍 shadow。

    python3 scripts/pm_n2_cross_venue.py \
        --poly-cache ml_data/experiments/pm_markets_n0_cache_v10.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DAL_ROOT = BASE_DIR.parent / "19-数据访问层"
for _path in (BASE_DIR, DAL_ROOT, BASE_DIR / "scripts"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_proposition import extract_market_proposition  # noqa: E402
from pm_n1_evaluate import _http_json, spearman_ic  # noqa: E402

GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"
KALSHI_API = "https://api.elections.kalshi.com/trade-api/v2"
DEFAULT_SERIES = ("KXCPI", "KXCPICORE", "KXCPIYOY", "KXFED", "KXU3")
MIN_POINTS_PER_DAY = 3
HISTORY_DAYS = 45


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _poly_propositions(markets: list[dict]) -> dict[tuple, dict]:
    """Poly 命题表：key=(entity,action,value,period,kind) → 市场（同 key 去重取首个）。"""
    out: dict[tuple, dict] = {}
    for market in markets:
        close = _parse_time(market.get("close_time"))
        text = " ".join(
            str(market.get(key) or "") for key in ("question", "event_title", "group_item_title")
        )
        for prop in extract_market_proposition(text, close_time=close):
            if not prop.period:
                continue
            key = (
                prop.entity,
                prop.action,
                round(prop.value, 4),
                prop.period,
                prop.kind,
            )
            if key not in out:
                out[key] = {**market, "prop": prop}
    return out


def _kalshi_markets(series: tuple[str, ...], statuses: tuple[str, ...]) -> list[dict]:
    out: list[dict] = []
    for name in series:
        for status in statuses:
            cursor = ""
            for _ in range(10):
                path = f"/markets?series_ticker={name}&status={status}&limit=200"
                if cursor:
                    path += f"&cursor={cursor}"
                try:
                    payload = _http_json(KALSHI_API + path)
                except Exception as exc:
                    print(f"[n2] Kalshi {name}/{status} 拉取失败: {exc}", file=sys.stderr)
                    break
                out.extend(payload.get("markets") or [])
                cursor = payload.get("cursor") or ""
                if not cursor:
                    break
    unique = {market["ticker"]: market for market in out if market.get("ticker")}
    return list(unique.values())


def _kalshi_propositions(markets: list[dict]) -> dict[tuple, dict]:
    out: dict[tuple, dict] = {}
    for market in markets:
        close = _parse_time(market.get("close_time") or market.get("expiration_time"))
        series = (
            market.get("series_ticker") or str(market.get("event_ticker") or "").partition("-")[0]
        )
        for prop in extract_market_proposition(str(market.get("title") or ""), close_time=close):
            if not prop.period:
                continue
            key = (
                prop.entity,
                prop.action,
                round(prop.value, 4),
                prop.period,
                prop.kind,
            )
            if key not in out:
                out[key] = {**market, "series_ticker": series, "prop": prop}
    return out


def _poly_yes_token(detail: dict) -> str | None:
    raw = detail.get("clobTokenIds")
    try:
        tokens = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except json.JSONDecodeError:
        tokens = []
    return str(tokens[0]) if tokens else None


def _poly_detail(uid: str, cache: dict) -> dict:
    if uid in cache:
        return cache[uid]
    market_id = str(uid).partition(":")[2]
    data = _http_json(f"{GAMMA_API}/markets/{market_id}")
    cache[uid] = {key: data.get(key) for key in ("id", "clobTokenIds", "endDate", "closed")}
    return cache[uid]


def _poly_prices(token: str, start_ts: int, end_ts: int, cache: dict) -> list:
    """按 14 天分窗拉取；Poly 单请求超过 15 天会返回 400。"""
    points = []
    for window_start in range(start_ts, end_ts, 14 * 86400):
        window_end = min(window_start + 14 * 86400, end_ts)
        key = f"{token}:{window_start}:{window_end}"
        if key not in cache:
            url = (
                f"{CLOB_API}/prices-history?market={token}"
                f"&startTs={window_start}&endTs={window_end}&fidelity=60"
            )
            try:
                cache[key] = (_http_json(url).get("history")) or []
            except Exception as exc:
                print(f"[n2] Poly 价格历史失败 {token[:12]}…: {exc}", file=sys.stderr)
                cache[key] = []
        points.extend(cache[key])
    unique = {int(point["t"]): point for point in points if point.get("t") is not None}
    return [unique[ts] for ts in sorted(unique)]


def _kalshi_candles(series: str, ticker: str, start_ts: int, end_ts: int, cache: dict) -> list:
    key = f"{ticker}:{start_ts}:{end_ts}"
    if key in cache:
        return cache[key]
    url = (
        f"{KALSHI_API}/series/{series}/markets/{ticker}/candlesticks"
        f"?start_ts={start_ts}&end_ts={end_ts}&period_interval=60"
    )
    try:
        points = (_http_json(url).get("candlesticks")) or []
    except Exception as exc:
        print(f"[n2] Kalshi 蜡烛失败 {ticker}: {exc}", file=sys.stderr)
        points = []
    cache[key] = points
    return points


def _kalshi_mid(candle: dict) -> float | None:
    """Kalshi 1h 蜡烛 YES 中间价：bid/ask 均值，缺则 price.close。单位自动识别。"""
    units = "dollars" if (candle.get("yes_bid") or {}).get("close_dollars") is not None else ""
    bid = candle.get("yes_bid") or {}
    ask = candle.get("yes_ask") or {}
    bid_value = bid.get(f"close_{units}" if units else "close")
    ask_value = ask.get(f"close_{units}" if units else "close")
    try:
        if bid_value is not None and ask_value is not None:
            mid = (float(bid_value) + float(ask_value)) / 2.0
        else:
            close = (candle.get("price") or {}).get(f"close_{units}" if units else "close")
            if close is None:
                return None
            mid = float(close)
    except (TypeError, ValueError):
        return None
    if not units:  # cents → 概率
        mid /= 100.0
    return mid


def _hourly_prices(points: list, *, venue: str) -> dict[int, float]:
    """按小时桶对齐价格：Poly 用 p，Kalshi 用 YES mid；同小时取最后一点。"""
    out: dict[int, float] = {}
    for point in points:
        if venue == "polymarket":
            ts, price = point.get("t"), point.get("p")
            value = float(price) if price is not None else None
        else:
            ts, value = point.get("end_period_ts"), _kalshi_mid(point)
        if ts is None or value is None:
            continue
        out[int(ts) // 3600] = value
    return out


def _daily_samples(poly: dict[int, float], kalshi: dict[int, float]) -> list[dict]:
    """场 × UTC 日样本：disp=当日对齐点均值；fwd_vol=次日 Poly 1h 差分标准差。"""
    common = sorted(set(poly) & set(kalshi))
    if not common:
        return []
    by_day: dict[int, list[int]] = defaultdict(list)
    for hour in common:
        by_day[hour // 24].append(hour)
    samples = []
    for day, hours in sorted(by_day.items()):
        if len(hours) < MIN_POINTS_PER_DAY:
            continue
        disp = sum(abs(poly[h] - kalshi[h]) for h in hours) / len(hours)
        next_hours = sorted(h for h in poly if day * 24 + 24 <= h < day * 24 + 48)
        if len(next_hours) < MIN_POINTS_PER_DAY:
            continue
        diffs = [
            poly[b] - poly[a]
            for a, b in zip(next_hours, next_hours[1:], strict=False)
            if b == a + 1
        ]
        if len(diffs) < 2:
            continue
        mean = sum(diffs) / len(diffs)
        var = sum((d - mean) ** 2 for d in diffs) / len(diffs)
        samples.append(
            {
                "day": day,
                "pm_cross_venue_disp": round(disp, 6),
                "fwd_vol": round(var**0.5, 6),
                "n_aligned": len(hours),
                "n_fwd": len(next_hours),
            }
        )
    return samples


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="N2 跨场同命题分歧评测")
    parser.add_argument("--poly-cache", required=True, help="N0 Poly 市场缓存")
    parser.add_argument("--series", default=",".join(DEFAULT_SERIES))
    parser.add_argument("--statuses", default="settled,open")
    parser.add_argument("--min-coverage", type=int, default=50)
    parser.add_argument("--ic-min", type=float, default=0.05)
    parser.add_argument("--out", default=str(BASE_DIR / "ml_data/experiments/pm_n2_disp.json"))
    parser.add_argument(
        "--kalshi-cache", default=str(BASE_DIR / "ml_data/experiments/pm_n2_kalshi_markets.json")
    )
    parser.add_argument(
        "--poly-detail-cache",
        default=str(BASE_DIR / "ml_data/experiments/pm_n1_market_cache_v10.json"),
        help="复用 N1 市场详情缓存（含 clobTokenIds），避免重复触网",
    )
    parser.add_argument(
        "--poly-price-cache", default=str(BASE_DIR / "ml_data/experiments/pm_n2_poly_prices.json")
    )
    parser.add_argument(
        "--kalshi-candle-cache",
        default=str(BASE_DIR / "ml_data/experiments/pm_n2_kalshi_candles.json"),
    )
    parser.add_argument("--max-matches", type=int, default=0, help="最多评估多少同题场（0=全部）")
    parser.add_argument("--refresh-kalshi", action="store_true")
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    poly_markets = json.loads(Path(args.poly_cache).read_text(encoding="utf-8"))
    kalshi_cache_path = Path(args.kalshi_cache)
    series = tuple(s.strip() for s in args.series.split(",") if s.strip())
    statuses = tuple(s.strip() for s in args.statuses.split(",") if s.strip())
    if kalshi_cache_path.exists() and not args.refresh_kalshi:
        kalshi_markets = load_json(kalshi_cache_path, [])
    else:
        kalshi_markets = _kalshi_markets(series, statuses)
        kalshi_cache_path.write_text(
            json.dumps(kalshi_markets, ensure_ascii=False), encoding="utf-8"
        )

    poly_props = _poly_propositions(poly_markets)
    kalshi_props = _kalshi_propositions(kalshi_markets)
    matched_keys = sorted(set(poly_props) & set(kalshi_props))
    if args.max_matches:
        matched_keys = matched_keys[: args.max_matches]
    print(
        f"[n2] poly_props={len(poly_props)} kalshi_props={len(kalshi_props)} "
        f"matched={len(matched_keys)} kalshi_markets={len(kalshi_markets)}"
    )

    detail_cache_path = Path(args.poly_detail_cache)
    price_cache_path = Path(args.poly_price_cache)
    candle_cache_path = Path(args.kalshi_candle_cache)
    detail_cache: dict = load_json(detail_cache_path, {})
    price_cache: dict = load_json(price_cache_path, {})
    candle_cache: dict = load_json(candle_cache_path, {})

    matches = []
    all_samples: list[dict] = []
    for key in matched_keys:
        poly = poly_props[key]
        kalshi = kalshi_props[key]
        close = _parse_time(poly.get("close_time")) or _parse_time(kalshi.get("close_time"))
        end_dt = min(close, now) if close else now
        end_ts = int(end_dt.timestamp())
        start_ts = end_ts - HISTORY_DAYS * 86400
        record = {
            "key": list(key),
            "poly_uid": poly["market_uid"],
            "kalshi_ticker": kalshi.get("ticker"),
            "series": kalshi.get("series_ticker"),
            "close_time": end_dt.isoformat(),
        }
        try:
            detail = _poly_detail(poly["market_uid"], detail_cache)
            token = _poly_yes_token(detail)
        except Exception as exc:
            record["error"] = f"poly_detail: {exc}"
            matches.append(record)
            continue
        if not token:
            record["error"] = "no_token"
            matches.append(record)
            continue
        poly_points = _poly_prices(token, start_ts, end_ts, price_cache)
        kalshi_points = _kalshi_candles(
            str(kalshi.get("series_ticker")),
            str(kalshi.get("ticker")),
            start_ts,
            end_ts,
            candle_cache,
        )
        poly_hourly = _hourly_prices(poly_points, venue="polymarket")
        kalshi_hourly = _hourly_prices(kalshi_points, venue="kalshi")
        samples = _daily_samples(poly_hourly, kalshi_hourly)
        for sample in samples:
            sample["match_key"] = "|".join(str(part) for part in key)
        record["poly_points"] = len(poly_points)
        record["kalshi_points"] = len(kalshi_points)
        record["aligned_hours"] = len(set(poly_hourly) & set(kalshi_hourly))
        record["samples"] = len(samples)
        record["pm_cross_venue_disp_mean"] = (
            round(sum(s["pm_cross_venue_disp"] for s in samples) / len(samples), 6)
            if samples
            else None
        )
        matches.append(record)
        all_samples.extend(samples)

    ic = spearman_ic(
        [s["pm_cross_venue_disp"] for s in all_samples], [s["fwd_vol"] for s in all_samples]
    )
    by_entity = {}
    for key in matched_keys:
        by_entity.setdefault(key[0], 0)
        by_entity[key[0]] += 1
    coverage_ok = len(matched_keys) >= args.min_coverage
    if not coverage_ok:
        verdict = "insufficient_coverage"
    elif ic is None:
        verdict = "insufficient_sample"
    elif ic >= args.ic_min:
        verdict = "pass"
    else:
        verdict = "fail"
    report = {
        "as_of": now.isoformat(),
        "spec": "SPEC-29 §17.9 N2：同命题覆盖 ≥50 场且 disp 与后续波动 IC ≥0.05",
        "series": list(series),
        "statuses": list(statuses),
        "poly_propositions": len(poly_props),
        "kalshi_markets": len(kalshi_markets),
        "kalshi_propositions": len(kalshi_props),
        "matched_markets": len(matched_keys),
        "matched_by_entity": by_entity,
        "samples": len(all_samples),
        "ic_disp_fwd_vol": None if ic is None else round(ic, 4),
        "verdict": verdict,
        "matches": matches,
        "daily_samples": all_samples,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    detail_cache_path.write_text(json.dumps(detail_cache, ensure_ascii=False), encoding="utf-8")
    price_cache_path.write_text(json.dumps(price_cache, ensure_ascii=False), encoding="utf-8")
    candle_cache_path.write_text(json.dumps(candle_cache, ensure_ascii=False), encoding="utf-8")
    print(
        json.dumps(
            {
                key: value
                for key, value in report.items()
                if key not in ("matches", "daily_samples")
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
