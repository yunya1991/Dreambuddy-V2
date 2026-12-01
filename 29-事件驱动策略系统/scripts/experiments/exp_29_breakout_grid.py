#!/usr/bin/env python3
"""突破/跌破确认指标参数寻优（1H，研究口径）。

传统金融常用确认指标（先验网格，非任意堆叠）：
    * Donchian：收盘突破前 N 根最高/最低（N=10/20/55）；
    * Bollinger：收盘突破 MA20 ± k×σ（k=1.5/2.0/2.5）；
    * Keltner：收盘突破 EMA20 ± k×ATR14（k=1.5/2.0/2.5）；
    * EMA 趋势：EMA9/EMA21、EMA12/EMA26 同向；
    * Range Expansion：当根振幅 > k×ATR14 且方向一致；
    * 量能过滤：RVOL = volume / 前20根均量 ≥ v（v=1.0/1.2/1.5/2.0）。

口径：
    * 入场 = 事件后首根 1H bar 收盘；出场 = t0+h 及之前最后一根 bar；
    * 事件方向 = sign(matrix_score)；只在确认成立时 veto；
    * 无小时线/历史不足 FAIL-OPEN。

寻优纪律：
    * 按事件时间 70/30 切分；只在 train 排序，test 一次性评估；
    * train 选参要求确认样本 ≥100、覆盖 ≥15%；
    * 输出 test 命中率、净收益、覆盖，并与“全部事件”规则对比；
    * 网格多重检验，任何“最佳”都只能作为下一轮独立预注册候选，不能直接上线。

用法：
    python3 scripts/experiments/exp_29_breakout_grid.py \
        --samples ml_data/event_samples_365d_ev_micro_1h_next.jsonl
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

KLINE_DIR = BASE_DIR.parent / "11-易经推理系统" / "scripts" / "data" / "klines"
BUCKETS = {"crypto_l1l2": "BTC", "precious_metal": "XAU", "us_stock": "NVDA"}
HORIZONS = (1.0, 2.0, 4.0)
VOL_FILTERS = (1.0, 1.2, 1.5, 2.0)
TRAIN_FRACTION = 0.70
MIN_TRAIN_CONFIRM = 100
MIN_COVERAGE = 0.15


@dataclass
class Series:
    times: list[datetime]
    high: list[float]
    low: list[float]
    close: list[float]
    volume: list[float]


def _rolling_mean(values: Sequence[float], window: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    total = 0.0
    for index, value in enumerate(values):
        total += value
        if index >= window:
            total -= values[index - window]
        if index >= window - 1:
            out[index] = total / window
    return out


def _rolling_std(values: Sequence[float], window: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    for index in range(window - 1, len(values)):
        chunk = values[index - window + 1 : index + 1]
        out[index] = statistics.pstdev(chunk)
    return out


def _ema(values: Sequence[float], window: int) -> list[float]:
    alpha = 2.0 / (window + 1.0)
    out: list[float] = []
    current = values[0] if values else 0.0
    for value in values:
        current = alpha * value + (1 - alpha) * current
        out.append(current)
    return out


def _atr(series: Series, window: int = 14) -> list[float | None]:
    tr: list[float] = []
    for index in range(len(series.close)):
        if index == 0:
            tr.append(series.high[index] - series.low[index])
        else:
            prev = series.close[index - 1]
            tr.append(
                max(
                    series.high[index] - series.low[index],
                    abs(series.high[index] - prev),
                    abs(series.low[index] - prev),
                )
            )
    return _rolling_mean(tr, window)


def load_series(symbol: str) -> Series:
    path = KLINE_DIR / f"{symbol}_1H.csv"
    times: list[datetime] = []
    high: list[float] = []
    low: list[float] = []
    close: list[float] = []
    volume: list[float] = []
    if not path.is_file():
        return Series(times, high, low, close, volume)
    with path.open("r", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                moment = datetime.fromisoformat(str(row["timestamp"]))
                high_price = float(row["high"])
                low_price = float(row["low"])
                close_price = float(row["close"])
                volume_value = float(row.get("volume") or 0.0)
            except (TypeError, ValueError, KeyError):
                continue
            if close_price <= 0:
                continue
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            times.append(moment)
            high.append(high_price)
            low.append(low_price)
            close.append(close_price)
            volume.append(volume_value)
    return Series(times, high, low, close, volume)


def precompute(series: Series) -> dict[str, Any]:
    close = series.close
    out: dict[str, Any] = {
        "ma20": _rolling_mean(close, 20),
        "std20": _rolling_std(close, 20),
        "ema9": _ema(close, 9),
        "ema12": _ema(close, 12),
        "ema20": _ema(close, 20),
        "ema21": _ema(close, 21),
        "ema26": _ema(close, 26),
        "atr14": _atr(series),
        "rvol20": [
            (
                (series.volume[i] / statistics.fmean(series.volume[i - 20 : i]))
                if i >= 20 and statistics.fmean(series.volume[i - 20 : i]) > 0
                else None
            )
            for i in range(len(close))
        ],
    }
    for window in (10, 20, 55):
        out[f"don_hi_{window}"] = [
            max(close[i - window : i]) if i >= window else None for i in range(len(close))
        ]
        out[f"don_lo_{window}"] = [
            min(close[i - window : i]) if i >= window else None for i in range(len(close))
        ]
    return out


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _direction(value: Any) -> int:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0
    return 1 if score > 0 else (-1 if score < 0 else 0)


def _summarize(rows: Sequence[Mapping[str, Any]]) -> dict:
    n = len(rows)
    if n == 0:
        return {"n": 0, "hit_rate": None, "net": 0.0}
    hits = sum(1 for row in rows if row["correct"])
    net = sum(abs(row["ret"]) if row["correct"] else -abs(row["ret"]) for row in rows)
    return {"n": n, "hit_rate": round(hits / n, 4), "net": round(net, 4)}


def _configs() -> list[dict]:
    configs: list[dict] = []
    for horizon in HORIZONS:
        for vol in VOL_FILTERS:
            for window in (10, 20, 55):
                configs.append({"ind": "donchian", "window": window, "vol": vol, "h": horizon})
            for k in (1.5, 2.0, 2.5):
                configs.append({"ind": "bollinger", "k": k, "vol": vol, "h": horizon})
                configs.append({"ind": "keltner", "k": k, "vol": vol, "h": horizon})
            configs.append({"ind": "ema_cross", "window": 9, "vol": vol, "h": horizon})
            configs.append({"ind": "ema_cross", "window": 21, "vol": vol, "h": horizon})
        for k in (1.2, 1.5, 2.0):
            configs.append({"ind": "range_expansion", "k": k, "vol": None, "h": horizon})
        for vol in VOL_FILTERS:
            configs.append({"ind": "vol_only", "vol": vol, "h": horizon})
    return configs


def _confirmed(
    config: Mapping[str, Any],
    direction: int,
    features: Mapping[str, Any],
    series: Series,
    index: int,
) -> bool | None:
    close = series.close[index]
    rvol = features["rvol20"][index]
    if config["ind"] == "vol_only":
        return rvol is not None and rvol >= config["vol"]
    if rvol is None:
        return None
    if config.get("vol") is not None and rvol < config["vol"]:
        return False
    if config["ind"] == "donchian":
        hi = features[f"don_hi_{config['window']}"][index]
        lo = features[f"don_lo_{config['window']}"][index]
        if hi is None or lo is None:
            return None
        return close > hi if direction > 0 else close < lo
    if config["ind"] == "bollinger":
        ma = features["ma20"][index]
        std = features["std20"][index]
        if ma is None or std is None:
            return None
        return close > ma + config["k"] * std if direction > 0 else close < ma - config["k"] * std
    if config["ind"] == "keltner":
        ema = features["ema20"][index]
        atr = features["atr14"][index]
        if ema is None or atr is None:
            return None
        return close > ema + config["k"] * atr if direction > 0 else close < ema - config["k"] * atr
    if config["ind"] == "ema_cross":
        fast = features[f"ema{config['window']}"][index]
        slow = features["ema21" if config["window"] == 9 else "ema26"][index]
        if fast is None or slow is None:
            return None
        return fast > slow if direction > 0 else fast < slow
    if config["ind"] == "range_expansion":
        atr = features["atr14"][index]
        if atr is None or atr <= 0:
            return None
        bar_range = series.high[index] - series.low[index]
        bar_dir = 1 if close > series.close[index - 1] else -1
        return bar_range > config["k"] * atr and bar_dir == direction
    return False


def build_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict]:
    cache: dict[str, tuple[Series, dict]] = {}
    out: list[dict] = []
    for row in rows:
        bucket = str(row.get("asset_class") or "")
        if bucket not in BUCKETS:
            continue
        moment = _parse_ts(row.get("ts"))
        direction = _direction(row.get("matrix_score"))
        if moment is None or direction == 0:
            continue
        if bucket not in cache:
            series = load_series(BUCKETS[bucket])
            cache[bucket] = (series, precompute(series))
        series, features = cache[bucket]
        entry = bisect.bisect_right(series.times, moment)
        if entry < 55 or entry >= len(series.times):
            continue
        out.append(
            {
                "ts": moment,
                "bucket": bucket,
                "direction": direction,
                "entry": entry,
                "series": series,
                "features": features,
            }
        )
    return out


def evaluate(
    rows: Sequence[Mapping[str, Any]], config: Mapping[str, Any]
) -> tuple[list[dict], list[dict]]:
    confirmed_rows: list[dict] = []
    all_rows: list[dict] = []
    horizon = config["h"]
    for row in rows:
        series: Series = row["series"]
        entry = row["entry"]
        exit_index = bisect.bisect_right(series.times, row["ts"] + timedelta(hours=horizon)) - 1
        if exit_index <= entry:
            continue
        ret = series.close[exit_index] / series.close[entry] - 1.0
        correct = (ret > 0) == (row["direction"] > 0)
        item = {"ts": row["ts"], "ret": ret, "correct": correct}
        all_rows.append(item)
        flag = _confirmed(config, row["direction"], row["features"], series, entry)
        if flag:
            confirmed_rows.append(item)
    return all_rows, confirmed_rows


def run(rows: Sequence[Mapping[str, Any]]) -> dict:
    cut_time = sorted(row["ts"] for row in rows)[int(len(rows) * TRAIN_FRACTION)]
    results: list[dict] = []
    for config in _configs():
        all_rows, confirmed = evaluate(rows, config)
        if not all_rows:
            continue
        train_conf = [row for row in confirmed if row["ts"] < cut_time]
        test_conf = [row for row in confirmed if row["ts"] >= cut_time]
        train_all = [row for row in all_rows if row["ts"] < cut_time]
        test_all = [row for row in all_rows if row["ts"] >= cut_time]
        train_stats = _summarize(train_conf)
        test_stats = _summarize(test_conf)
        test_rule = _summarize(test_all)
        coverage = train_stats["n"] / max(1, len(train_all))
        results.append(
            {
                "config": config,
                "train": {**train_stats, "coverage": round(coverage, 4)},
                "test": test_stats,
                "test_rule": test_rule,
            }
        )

    eligible = [
        item
        for item in results
        if item["train"]["n"] >= MIN_TRAIN_CONFIRM and item["train"]["coverage"] >= MIN_COVERAGE
    ]
    eligible.sort(key=lambda item: (item["train"]["hit_rate"], item["train"]["net"]), reverse=True)
    top_train = eligible[:15]
    for item in top_train:
        item["test"]["hit_vs_rule"] = round(
            (item["test"]["hit_rate"] or 0) - (item["test_rule"]["hit_rate"] or 0), 4
        )
        item["test"]["net_vs_rule"] = round(item["test"]["net"] - item["test_rule"]["net"], 4)
        item["test"]["coverage"] = round(item["test"]["n"] / max(1, item["test_rule"]["n"]), 4)
        item["passes_test"] = bool(
            item["test"]["hit_rate"] is not None
            and item["test"]["net"] >= item["test_rule"]["net"]
            and item["test"]["hit_rate"] > (item["test_rule"]["hit_rate"] or 0)
            and item["test"]["coverage"] >= 0.20
        )
    best = max(
        (item for item in results if item["test"]["n"] >= 30),
        key=lambda item: item["test"]["net"],
        default=None,
    )
    return {
        "n_rows": len(rows),
        "cut_time": cut_time.isoformat(),
        "grid_size": len(results),
        "eligible": len(eligible),
        "top_train": top_train,
        "best_test_net": best,
        "any_passes_test": any(item["passes_test"] for item in top_train),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="1H 突破确认指标网格寻优")
    parser.add_argument(
        "--samples",
        default=str(BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_1h_next.jsonl"),
    )
    parser.add_argument(
        "--out",
        default=str(BASE_DIR / "ml_data" / "experiments" / "exp_29_breakout_grid.json"),
    )
    args = parser.parse_args(argv)
    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if text:
                try:
                    item = json.loads(text)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    rows.append(item)
    built = build_rows(rows)
    if not built:
        print("[ERROR] 无可用小时线样本", file=sys.stderr)
        return 1
    report = {"samples": str(path), "buckets": sorted(BUCKETS), **run(built)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"rows={report['n_rows']} grid={report['grid_size']} eligible={report['eligible']}")
    for item in report["top_train"][:8]:
        print(
            item["config"],
            "train",
            item["train"],
            "test",
            item["test"],
            "rule",
            item["test_rule"],
            "pass",
            item["passes_test"],
        )
    print("any_passes_test", report["any_passes_test"], "out", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
