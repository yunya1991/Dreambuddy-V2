#!/usr/bin/env python3
"""29 影子回放报告生成器（P0-5 / SPEC §7.2 S1）。

近 N 天新闻回放：统计 gate 会「否决多少反向开仓 / 平掉多少反向持仓 / 事后是否正确」。

数据源：
    新闻：39-金融语义蒸馏系统/news_digest.json（30 天窗口，去重）
    价格：本地 klines（11-易经推理系统/scripts/data/klines）优先，其次
          19-数据访问层/data/dreambuddy_core.db 的 mm_metrics
    真实决策覆盖（可选）：50-NN主矛盾评估器/runtime/decisions.jsonl

用法:
    python3 scripts/shadow_replay.py
    python3 scripts/shadow_replay.py --days 30 --forward-h 24
    python3 scripts/shadow_replay.py --out-json runtime/shadow_replay.json \
        --out-md runtime/SHADOW-REPLAY.md

只读脚本，不写任何生产状态；价格缺失的桶跳过并在报告中标注。
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from event_driven.event_asset_matrix import bucket_of  # noqa: E402
from event_driven.shadow_replay import (  # noqa: E402
    BUCKET_LEADER,
    DEFAULT_OFF,
    DEFAULT_ON,
    SHADOW_MIN_CORROBORATION,
    SHADOW_MIN_IMPORTANCE,
    adapt_archive_row,
    build_report,
    evaluate_gate_signals,
    group_items_by_day,
    render_markdown,
    replay_gate,
    simulate_decisions,
)

DIGEST_PATH = PROJECT_ROOT / "39-金融语义蒸馏系统" / "news_digest.json"
ARCHIVE_PATH = PROJECT_ROOT / "18-数据获取中心" / "backfill" / "newsflash_history.archive.jsonl.gz"
KLINE_DIR = PROJECT_ROOT / "11-易经推理系统" / "scripts" / "data" / "klines"
DB_PATH = PROJECT_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DECISIONS_PATH = PROJECT_ROOT / "50-NN主矛盾评估器" / "runtime" / "decisions.jsonl"
DEFAULT_OUT_JSON = BASE_DIR / "runtime" / "shadow_replay.json"
DEFAULT_OUT_MD = BASE_DIR / "runtime" / "SHADOW-REPLAY.md"

HALF_LIFE_H = 24.0

# 桶 → (子类别, 指标名)，优先 klines 文件同名 symbol
BUCKET_DB_SOURCES: dict[str, tuple[str, str]] = {
    "us_index": ("SP500", "value"),
    "us_stock": ("NVDA", "close_usd"),
    "us_etf": ("SPY", "close_usd"),
    "fx": ("DTWEXBGS", "value"),
    "precious_metal": ("XAU", "close_usd"),
    "energy": ("DCOILWTICO", "value"),
    "industrial_metal": ("XCU", "close_usd"),
    "crypto_l1l2": ("BTC/USDT", "close_1d"),
    "crypto_l3l4": ("DOGE", "close_usd"),
}
# 本地明确无价格源的桶（rates_credit/apac_index）
NO_PRICE_BUCKETS = {"rates_credit", "apac_index"}


def _parse_dt(value) -> datetime | None:
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            sec = float(value) / 1000.0 if float(value) > 1e11 else float(value)
            return datetime.fromtimestamp(sec, timezone.utc)
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def load_news_items(path: Path) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload
    return [i for i in (items or []) if isinstance(i, dict)]


def load_archive_items(path: Path) -> list[dict]:
    """读取并适配 newsflash_history 归档（gz jsonl）；无方向映射的类型自动跳过。"""
    items: list[dict] = []
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            adapted = adapt_archive_row(row)
            if adapted is not None:
                items.append(adapted)
    return items


def _load_kline(symbol: str) -> list[tuple[datetime, float]]:
    for suffix in ("_1H.csv", "_1D.csv"):
        path = KLINE_DIR / f"{symbol}{suffix}"
        if not path.exists():
            continue
        rows: list[tuple[datetime, float]] = []
        with path.open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                moment = _parse_dt(row.get("timestamp"))
                try:
                    close = float(row["close"])
                except (KeyError, TypeError, ValueError):
                    continue
                if moment is not None:
                    rows.append((moment, close))
        if rows:
            rows.sort(key=lambda x: x[0])
            return rows
    return []


def _load_db_series(sub_category: str, metric_name: str) -> list[tuple[datetime, float]]:
    if not DB_PATH.exists():
        return []
    rows: list[tuple[datetime, float]] = []
    with sqlite3.connect(DB_PATH) as conn:
        try:
            data = conn.execute(
                "select timestamp, metric_value from mm_metrics "
                "where sub_category=? and metric_name=? and metric_value is not null "
                "order by timestamp",
                (sub_category, metric_name),
            ).fetchall()
        except sqlite3.Error:
            return []
    for ts, value in data:
        moment = _parse_dt(ts)
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if moment is not None:
            rows.append((moment, numeric))
    return rows


def _load_kline_at(symbol: str, suffix: str) -> list[tuple[datetime, float]]:
    """读**指定分辨率**的 klines 收盘价序列（不跨分辨率回退）。"""
    path = KLINE_DIR / f"{symbol}{suffix}"
    if not path.exists():
        return []
    rows: list[tuple[datetime, float]] = []
    with path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            moment = _parse_dt(row.get("timestamp"))
            try:
                close = float(row["close"])
            except (KeyError, TypeError, ValueError):
                continue
            if moment is not None:
                rows.append((moment, close))
    rows.sort(key=lambda x: x[0])
    return rows


def _stitch(base: list[tuple[datetime, float]], others: list[list]) -> list[tuple[datetime, float]]:
    """头段（早于 base 起点）+ base + 尾段（晚于 base 终点）；重叠区一律以 base 为准。"""
    if not base:
        return base
    start, end = base[0][0], base[-1][0]
    head: dict[datetime, float] = {}
    tail: dict[datetime, float] = {}
    for series in others:
        if series is base:
            continue
        for moment, close in series:
            if moment < start:
                head[moment] = close
            elif moment > end:
                tail[moment] = close
    prefix = sorted(head.items())
    suffix = sorted(tail.items())
    return prefix + base + suffix if (prefix or suffix) else base


# 尾段取「结束更晚」的源时允许的落后窗口：细粒度源只要落后不超过该窗口，
# 仍以它为尾段（分辨率优先），窗口外才退回粗粒度源，避免用陈旧小时线冒充最新。
FRESH_TOL = timedelta(days=3)


def load_price_series() -> tuple[dict[str, list], list[str]]:
    """返回 ({bucket: series}, [缺价桶])。

    尾段选择：在「结束时间不落后最新源超过 FRESH_TOL」的候选里，**分辨率优先**
    （1H > 日线 klines / 19 DB）；落后超窗才退回最新粗粒度源，防止陈旧小时线冒充
    最新。其余更早/更晚的点分别拼成头段与尾段 —— 回填 1H 后桶内拿到小时级分辨率，
    同时不把 1H 覆盖起点之前的早期样本变成「无价」而丢弃（头部更粗、尾部更细）。
    """
    series: dict[str, list] = {}
    missing: list[str] = []
    for bucket, leader in BUCKET_LEADER.items():
        if bucket in NO_PRICE_BUCKETS:
            missing.append(bucket)
            continue
        candidates: list[tuple[list[tuple[datetime, float]], int]] = []
        hourly = _load_kline_at(leader, "_1H.csv")
        if hourly:
            candidates.append((hourly, 2))
        daily = _load_kline_at(leader, "_1D.csv")
        if daily:
            candidates.append((daily, 1))
        if bucket in BUCKET_DB_SOURCES:
            sub, metric = BUCKET_DB_SOURCES[bucket]
            db_series = _load_db_series(sub, metric)
            if db_series:
                candidates.append((db_series, 1))
        if not candidates:
            missing.append(bucket)
            continue
        latest = max(item[0][-1][0] for item in candidates)
        fresh = [item for item in candidates if item[0][-1][0] >= latest - FRESH_TOL]
        best, _ = max(fresh, key=lambda item: (item[1], item[0][-1][0]))
        series[bucket] = _stitch(best, [item[0] for item in candidates])
    return series, missing


# 19 DAL 中可作 OHLCV 兜底的指标名（与 BUCKET_DB_SOURCES 的 close 指标并用）。
_DB_OHLC_METRICS = ("open_1d", "high_1d", "low_1d", "close_1d", "volume_1d")
_DB_VOLUME_METRICS = ("volume", "volume_usd")


def _float_or_none(value) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _load_kline_ohlcv(
    symbol: str,
) -> list[tuple[datetime, float, float, float, float, float | None]]:
    """klines → 日线 OHLCV。

    优先 ``_1D.csv``；只有 ``_1H.csv`` 时按 UTC 日聚合（open 首、high 最大、
    low 最小、close 末、volume 求和），保证微观特征与日线趋势同粒度。
    """
    daily = KLINE_DIR / f"{symbol}_1D.csv"
    if daily.exists():
        bars: list[tuple[datetime, float, float, float, float, float | None]] = []
        with daily.open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                moment = _parse_dt(row.get("timestamp"))
                close = _float_or_none(row.get("close"))
                if moment is None or close is None or close <= 0:
                    continue
                open_ = _float_or_none(row.get("open")) or close
                high = _float_or_none(row.get("high")) or close
                low = _float_or_none(row.get("low")) or close
                bars.append((moment, open_, high, low, close, _float_or_none(row.get("volume"))))
        if bars:
            bars.sort(key=lambda bar: bar[0])
            return bars
        return []

    hourly = KLINE_DIR / f"{symbol}_1H.csv"
    if not hourly.exists():
        return []
    by_day: dict[object, list] = {}
    order: list[object] = []
    with hourly.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            moment = _parse_dt(row.get("timestamp"))
            close = _float_or_none(row.get("close"))
            if moment is None or close is None or close <= 0:
                continue
            day = moment.date()
            open_ = _float_or_none(row.get("open")) or close
            high = _float_or_none(row.get("high")) or close
            low = _float_or_none(row.get("low")) or close
            volume = _float_or_none(row.get("volume"))
            if day not in by_day:
                order.append(day)
                by_day[day] = [moment, open_, high, low, close, volume]
            else:
                item = by_day[day]
                item[0] = moment
                item[2] = max(item[2], high)
                item[3] = min(item[3], low)
                item[4] = close
                if volume is not None:
                    item[5] = volume if item[5] is None else item[5] + volume
    return [tuple(by_day[day]) for day in order]  # type: ignore[misc]


def _load_db_ohlcv(
    sub_category: str,
    close_metric: str,
    volume_metric: str | None = None,
) -> list[tuple[datetime, float, float, float, float, float | None]]:
    """19 DAL mm_metrics → 日线 OHLCV（缺 high/low → 用 close 兜底）。"""
    if not DB_PATH.exists():
        return []
    metric_names = {close_metric, *_DB_OHLC_METRICS, *_DB_VOLUME_METRICS}
    if volume_metric:
        metric_names.add(volume_metric)
    placeholders = ",".join("?" for _ in metric_names)
    try:
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                f"select timestamp, metric_name, metric_value from mm_metrics "
                f"where sub_category=? and metric_name in ({placeholders}) "
                f"and metric_value is not null order by timestamp",
                (sub_category, *sorted(metric_names)),
            ).fetchall()
    except sqlite3.Error:
        return []
    grouped: dict[object, dict[str, float]] = {}
    for stamp, name, value in rows:
        moment = _parse_dt(stamp)
        number = _float_or_none(value)
        if moment is None or number is None:
            continue
        grouped.setdefault(moment, {})[str(name)] = number

    bars: list[tuple[datetime, float, float, float, float, float | None]] = []
    for moment in sorted(grouped):
        values = grouped[moment]
        close = values.get(close_metric)
        if close is None or close <= 0:
            continue
        open_ = values.get("open_1d", close)
        high = values.get("high_1d", close)
        low = values.get("low_1d", close)
        volume = values.get("volume_1d")
        if volume is None and volume_metric:
            volume = values.get(volume_metric)
        if volume is None:
            for key in _DB_VOLUME_METRICS:
                if key in values:
                    volume = values[key]
                    break
        bars.append((moment, open_, high, low, close, volume))
    return bars


def load_ohlcv_series() -> tuple[dict[str, list], list[str]]:
    """返回 ({bucket: 日线 OHLCV bar 列表}, [缺价桶])，与 ``load_price_series`` 同源策略。

    bar = ``(ts, open, high, low, close, volume)``，volume 允许 None（仅收盘价兜底）。
    """
    series: dict[str, list] = {}
    missing: list[str] = []
    for bucket, leader in BUCKET_LEADER.items():
        if bucket in NO_PRICE_BUCKETS:
            missing.append(bucket)
            continue
        candidates = [_load_kline_ohlcv(leader)]
        if bucket in BUCKET_DB_SOURCES:
            sub, metric = BUCKET_DB_SOURCES[bucket]
            candidates.append(_load_db_ohlcv(sub, metric))
        candidates = [candidate for candidate in candidates if candidate]
        if not candidates:
            missing.append(bucket)
            continue
        series[bucket] = max(candidates, key=lambda candidate: candidate[-1][0])
    return series, missing


def load_real_decisions(
    days_by_day: dict[str, object], *, path: Path = DECISIONS_PATH
) -> dict | None:
    """50-NN 真实决策覆盖：统计窗口内反向被拦数量（只读、尽力而为）。"""
    if not path.exists():
        return None
    total = 0
    contrary = 0
    for line in path.open(encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        moment = _parse_dt(row.get("ts"))
        if moment is None:
            continue
        day = moment.astimezone(timezone.utc).strftime("%Y-%m-%d")
        gate_day = days_by_day.get(day)
        if gate_day is None:
            continue
        symbol = str(row.get("symbol") or "")
        for token in ("-USDT-SWAP", "/USDT", "USDT"):
            symbol = symbol.replace(token, "")
        bucket = bucket_of(symbol) if symbol else None
        if bucket is None:
            continue
        total += 1
        gate_dir = None
        if gate_day.state in {"active", "hold"}:
            for cls in gate_day.classes:
                if cls["asset_class"] == bucket:
                    gate_dir = str(cls["direction"])
        if gate_dir and str(row.get("direction")) != gate_dir:
            contrary += 1
    return {
        "count": total,
        "contrary": contrary,
        "note": "50-NN 真实决策仅覆盖本地 runtime 留存窗口；作为覆盖度参考，不并入主统计。",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="29 影子回放报告（P0-5）")
    parser.add_argument(
        "--days", type=int, default=None, help="回放窗口天数；缺省 30（叠加归档时缺省 1200）"
    )
    parser.add_argument("--forward-h", type=float, default=24.0)
    parser.add_argument("--on", type=float, default=DEFAULT_ON)
    parser.add_argument("--off", type=float, default=DEFAULT_OFF)
    parser.add_argument("--min-importance", type=float, default=SHADOW_MIN_IMPORTANCE)
    parser.add_argument("--min-corroboration", type=float, default=SHADOW_MIN_CORROBORATION)
    parser.add_argument("--digest", default=str(DIGEST_PATH))
    parser.add_argument(
        "--archive",
        nargs="?",
        const=str(ARCHIVE_PATH),
        default=None,
        help="叠加历史快讯归档（默认 18/.../newsflash_history.archive.jsonl.gz）",
    )
    parser.add_argument("--out-json", default=str(DEFAULT_OUT_JSON))
    parser.add_argument("--out-md", default=str(DEFAULT_OUT_MD))
    args = parser.parse_args()

    window_days = args.days if args.days else (1200 if args.archive else 30)

    items = load_news_items(Path(args.digest))
    if args.archive:
        seen = {str(i.get("id")) for i in items if i.get("id")}
        archive_items = load_archive_items(Path(args.archive))
        merged = [i for i in archive_items if str(i.get("id")) not in seen]
        items.extend(merged)
        print(f"archive: {len(merged)} 条并入（总 {len(items)}）")

    all_days = group_items_by_day(items)
    if not all_days:
        raise SystemExit("无可用新闻条目（检查 news_digest.json）")

    # 以最新日为锚，截取近 N 天
    last_day = max(all_days)
    cutoff = (
        datetime.fromisoformat(f"{last_day}T00:00:00+00:00") - timedelta(days=window_days - 1)
    ).strftime("%Y-%m-%d")
    window = {d: v for d, v in all_days.items() if d >= cutoff}

    days = replay_gate(
        window,
        on=args.on,
        off=args.off,
        half_life_h=HALF_LIFE_H,
        min_importance=args.min_importance,
        min_corroboration=args.min_corroboration,
    )
    price_series, missing = load_price_series()
    decisions = simulate_decisions(days, price_series, forward_h=args.forward_h)
    signals = evaluate_gate_signals(days, price_series, forward_h=args.forward_h)

    by_day = {gate_day.day: gate_day for gate_day in days}
    real = load_real_decisions(by_day)

    report = build_report(
        days=days,
        decisions=decisions,
        requested_days=window_days,
        news_items=sum(len(v) for v in window.values()),
        price_buckets=list(price_series),
        missing_buckets=missing,
        config={
            "requested_days": window_days,
            "on": args.on,
            "off": args.off,
            "half_life_h": HALF_LIFE_H,
            "forward_h": args.forward_h,
            "min_importance": args.min_importance,
            "min_corroboration": args.min_corroboration,
        },
        real_decisions=real,
        signal_evals=signals,
    )

    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    out_md = Path(args.out_md)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(report), encoding="utf-8")

    dec = report["decisions"]
    sig = report["gate_signal"]["total"]
    print(
        f"window: {report['coverage']['first_day']} → {report['coverage']['last_day']} "
        f"({report['coverage']['observed_days']}d / {window_days}d)"
    )
    print(
        f"veto={dec['veto']['count']} close={dec['close']['count']} "
        f"decisions_accuracy={dec['total']['accuracy']}"
    )
    print(
        f"gate_signals={sig['signals']} evaluated={sig['evaluated']} "
        f"signal_accuracy={sig['accuracy']}"
    )
    print(f"missing price buckets: {missing}")
    print(f"written: {out_json} / {out_md}")


if __name__ == "__main__":
    main()
