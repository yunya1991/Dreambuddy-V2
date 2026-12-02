#!/usr/bin/env python3
"""离线增益实验：新闻强度连续化（news_strength 等）是否给 M1 带来增益。

背景
    现行 M1 为 40 维（12 维基础 + 15 维证据 + 13 维微观）。29 域在运行链路里
    用 ``NewsEventSource`` 把新闻聚合成「每敞口桶一个方向 + 强度」，但 M1 只看到
    离散的 ``matrix_score``。本实验回放历史新闻，把连续强度注入 evidence_features，
    用与 ``exp_29_signal_gain.py`` 完全同口径的 4 窗口 walk-forward 对比。

数据与口径
    * 样本：``ml_data/event_samples_365d_ev_micro_xasset.jsonl``；
    * 新闻：``18-数据获取中心/backfill/newsflash_history.archive.jsonl.gz``，
      经 ``event_driven.shadow_replay.adapt_archive_row`` 适配（不伪造字段）；
    * 回放：真 ``NewsEventSource.aggregate``，窗口 ``(t0-24h, t0]``，严格无未来数据；
    * 特征：news_strength / news_score / news_heat / news_sentiment / news_hits /
      news_corroboration；聚合失败或缺失 → 0（sentiment 记 0.5 中性不写 0，见 options）。

Proxy 说明（重要）
    归档行没有 ``importance`` 分值、``source_count``/``parts.corroboration``、
    ``scope``/``symbols``。``adapt_archive_row`` 只用 ``is_important`` 映射 80/40、
    按 MACRO 广播处理且不写印证数。因此：
      1. ``NewsEventSource`` 默认 ``min_corroboration=0.815`` 会把**所有**归档行滤掉
         （``_corroboration`` 缺省回退 0.5），故本次显式放宽为 0.5；
      2. ``news_corroboration`` 无来源数可用，按任务书口径取 ``log1p(news_hits)``；
      3. ``news_hits`` = 窗口内 ``importance>=60``（即 is_important）的新闻条数；
      4. 只有宏观广播粒度，无个股 symbol 级方向。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_gain_news_strength.py

输出
    ``ml_data/experiments/gain_news_strength.json``（不写模型、不联网、不落训练产物）。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根与 scripts 加入 sys.path
import argparse
import bisect
import copy
import gzip
import json
import math
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = BASE_DIR / "scripts"
for path in (str(BASE_DIR), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import event_driven.m1_model as m1  # noqa: E402
from eval_cross_asset_features import load_rows  # noqa: E402
from event_driven.m1_model import EMBARGO_DAYS, _parse_ts, event_level_split, train_m1  # noqa: E402
from event_driven.news_event_source import (  # noqa: E402
    MIN_CORROBORATION,
    NewsEventSource,
    _corroboration,
)
from event_driven.shadow_replay import adapt_archive_rows  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset.jsonl"
DEFAULT_ARCHIVE = (
    BASE_DIR.parent / "18-数据获取中心" / "backfill" / "newsflash_history.archive.jsonl.gz"
)
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "gain_news_strength_v2.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
WINDOW_H = 24.0
IMPORTANCE_GATE = 60.0  # 与 NewsEventSource.min_importance 默认一致

NEWS_KEYS = (
    "news_strength",
    "news_score",
    "news_heat",
    "news_sentiment",
    "news_hits",
    "news_corroboration",
)
NEUTRAL = {"news_sentiment": 0.5}  # 其余默认 0.0
METRIC_KEYS = (
    "brier_m1_raw",
    "brier_m1_cal",
    "brier_base",
    "improvement",
    "edge_vs_base",
    "hit_rate",
    "balanced_acc_test",
    "shadow_allowed",
)

BASE_NAMES = m1.FEATURE_NAMES[
    : len(m1.FEATURE_NAMES) - len(m1.MICRO_FEATURE_NAMES) - len(m1.EVIDENCE_FEATURE_NAMES)
]
MICRO_NAMES = m1.MICRO_FEATURE_NAMES
ORIG_EVIDENCE = m1.EVIDENCE_FEATURE_NAMES
ORIG_FEATURE_NAMES = m1.FEATURE_NAMES


def _patch_feature_names(extra: tuple[str, ...]) -> None:
    evidence = ORIG_EVIDENCE + tuple(extra)
    m1.EVIDENCE_FEATURE_NAMES = evidence
    m1.FEATURE_NAMES = tuple(BASE_NAMES) + evidence + tuple(MICRO_NAMES)


def _restore_feature_names() -> None:
    m1.EVIDENCE_FEATURE_NAMES = ORIG_EVIDENCE
    m1.FEATURE_NAMES = ORIG_FEATURE_NAMES


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


# ── 归档加载与回放 ────────────────────────────────────────────────


def load_archive(path: Path) -> tuple[list[dict], dict]:
    """读归档并批量适配为 news 条目（v2：派生 source_count，保留结构化字段）。"""
    total = 0
    raw_rows: list[dict] = []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            total += 1
            try:
                raw = json.loads(text)
            except ValueError:
                continue
            if isinstance(raw, dict):
                raw_rows.append(raw)
    adapted = adapt_archive_rows(raw_rows, derive_sources=True)
    adapted.sort(key=lambda item: item["published_at"])
    source_counts: dict[str, int] = {}
    for item in adapted:
        key = str(int(item.get("source_count", 1)))
        source_counts[key] = source_counts.get(key, 0) + 1
    stats = {
        "archive_rows_total": total,
        "archive_rows_adapted": len(adapted),
        "archive_rows_important": sum(
            1 for item in adapted if _to_float(item.get("importance")) >= IMPORTANCE_GATE
        ),
        "source_count_dist": dict(sorted(source_counts.items(), key=lambda kv: int(kv[0]))[:8]),
        "archive_first_ts": adapted[0]["published_at"] if adapted else None,
        "archive_last_ts": adapted[-1]["published_at"] if adapted else None,
    }
    return adapted, stats


def _window_slice(items: list[dict], times: list[datetime], t0: datetime) -> list[dict]:
    """窗口 ``(t0-WINDOW_H, t0]``，只取 ts ≤ t0 的条目。"""
    hi = bisect.bisect_right(times, t0)
    lo = bisect.bisect_left(times, t0 - timedelta(hours=WINDOW_H))
    return items[lo:hi]


def _news_features(
    source: NewsEventSource,
    window: list[dict],
    bucket: str,
    t0: datetime,
) -> dict[str, float]:
    """单行回放：聚合器产出桶级目标 + 全局情绪 + 真实印证度；缺失一律中性。"""
    hits = sum(1 for item in window if _to_float(item.get("importance")) >= IMPORTANCE_GATE)
    features = dict.fromkeys(NEWS_KEYS, 0.0)
    features["news_hits"] = float(hits)
    # v2：印证度改用真实 source_count（派生值）映射，而非 log1p(hits) 的全局代理。
    features["news_corroboration"] = 0.5
    if window:
        corroborations = [_corroboration(item) for item in window]
        features["news_corroboration"] = round(sum(corroborations) / len(corroborations), 6)
    features["news_sentiment"] = 0.5
    if not window:
        return features
    track = source.aggregate(window, now=t0)
    features["news_sentiment"] = round(float(track.sentiment_score), 6)
    target = track.targets.get(bucket)
    if target is not None:
        features["news_strength"] = round(float(target.strength), 6)
        features["news_score"] = round(float(target.score), 6)
        features["news_heat"] = round(float(target.heat), 6)
    return features


def _blocked_check(
    rows: list[dict], items: list[dict], times: list[datetime], sample: int = 20
) -> dict:
    """用默认 min_corroboration 回放一小批，验证是否会被印证门全量滤空。"""
    default_source = NewsEventSource()
    relaxed_source = NewsEventSource(min_corroboration=0.5)
    checked = 0
    default_targets = 0
    relaxed_targets = 0
    for row in rows[:sample]:
        t0 = _parse_ts(row.get("ts"))
        if t0 is None:
            continue
        window = _window_slice(items, times, t0)
        if not window:
            continue
        checked += 1
        default_targets += len(default_source.aggregate(window, now=t0).targets)
        relaxed_targets += len(relaxed_source.aggregate(window, now=t0).targets)
    return {
        "rows_checked": checked,
        "default_min_corroboration": MIN_CORROBORATION,
        "targets_with_default": default_targets,
        "targets_with_relaxed_0.5": relaxed_targets,
    }


def enrich(
    rows: list[dict], items: list[dict], min_corroboration: float = MIN_CORROBORATION
) -> tuple[list[dict], dict]:
    times = [datetime.fromisoformat(item["published_at"]) for item in items]
    source = NewsEventSource(min_corroboration=min_corroboration)
    enriched: list[dict] = []
    coverage = dict.fromkeys(NEWS_KEYS, 0)
    missing_ts = 0
    empty_window = 0
    no_target = 0
    failures = 0
    for row in rows:
        item = copy.deepcopy(row)
        bucket = str(item.get("asset_class") or "")
        t0 = _parse_ts(item.get("ts"))
        if t0 is None:
            missing_ts += 1
            features = {key: NEUTRAL.get(key, 0.0) for key in NEWS_KEYS}
        else:
            window = _window_slice(items, times, t0)
            if not window:
                empty_window += 1
            try:
                features = _news_features(source, window, bucket, t0)
            except Exception as exc:  # noqa: BLE001 — 单行聚合失败 FAIL-OPEN 为中性
                failures += 1
                print(f"[warn] news replay fail {bucket} {t0}: {exc}", file=sys.stderr)
                features = {key: NEUTRAL.get(key, 0.0) for key in NEWS_KEYS}
            if not features["news_strength"] and not features["news_score"]:
                no_target += 1
        evidence = dict(item.get("evidence_features") or {})
        evidence.update(features)
        item["evidence_features"] = evidence
        enriched.append(item)
        for key, value in features.items():
            if abs(float(value) - NEUTRAL.get(key, 0.0)) > 1e-9:
                coverage[key] += 1
    total = len(enriched) or 1
    audit = {
        "rows": len(enriched),
        "missing_ts": missing_ts,
        "empty_window": empty_window,
        "bucket_target_missing": no_target,
        "aggregate_failures": failures,
    }
    return enriched, {
        "coverage": {key: round(count / total, 4) for key, count in coverage.items()},
        **audit,
    }


# ── 冗余度与训练 ──────────────────────────────────────────────────


def _pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 1e-15 or syy <= 1e-15:
        return 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    return sxy / math.sqrt(sxx * syy)


def redundancy(rows: list[dict]) -> dict[str, dict]:
    _patch_feature_names(())
    existing = m1.build_feature_rows(rows)
    _restore_feature_names()
    extra_values = {
        key: [
            _to_float((row.get("evidence_features") or {}).get(key), NEUTRAL.get(key, 0.0))
            for row in rows
        ]
        for key in NEWS_KEYS
    }
    out: dict[str, dict] = {}
    for key, values in extra_values.items():
        best_name, best_r = None, 0.0
        for name in ORIG_FEATURE_NAMES:
            column = [_to_float(row.get(name)) for row in existing]
            r = _pearson(values, column)
            if abs(r) > abs(best_r):
                best_name, best_r = name, r
        out[key] = {"max_abs_r": round(best_r, 4), "closest": best_name}
    return out


def _metrics(result: dict) -> dict:
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    out = {key: metrics.get(key) for key in METRIC_KEYS}
    out["balanced_acc_test"] = metrics.get("balanced_accuracy")
    out["shadow_allowed"] = bool((manifest.get("gate") or {}).get("shadow_allowed", False))
    out["trained"] = bool(result.get("trained"))
    return out


def _event_cutoffs(rows: list[dict], fractions: list[float]) -> list[tuple[float, datetime]]:
    times: dict[str, datetime] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if not event_id or moment is None:
            continue
        if event_id not in times or moment < times[event_id]:
            times[event_id] = moment
    ordered = sorted(times, key=lambda eid: (times[eid], eid))
    total = len(ordered)
    cutoffs: list[tuple[float, datetime]] = []
    for fraction in fractions:
        index = min(total, max(1, int(round(total * fraction))))
        cutoffs.append((fraction, times[ordered[index - 1]]))
    return cutoffs


def _summary(values: list[float | None]) -> dict:
    clean = [float(v) for v in values if isinstance(v, (int, float))]
    if not clean:
        return {"mean": None, "std": None, "n": 0}
    return {
        "mean": round(statistics.fmean(clean), 6),
        "std": round(statistics.pstdev(clean), 6) if len(clean) > 1 else 0.0,
        "n": len(clean),
    }


def run(
    rows: list[dict],
    archive: tuple[list[dict], dict],
    fractions: list[float],
    embargo_days: int,
    label_horizon: str,
    min_corroboration: float = MIN_CORROBORATION,
) -> dict:
    items, archive_stats = archive
    enriched, replay = enrich(rows, items, min_corroboration)
    red = redundancy(enriched)
    blocked = _blocked_check(
        rows, items, [datetime.fromisoformat(item["published_at"]) for item in items]
    )
    cutoffs = _event_cutoffs(rows, fractions)

    groups = {"base": (), "news": NEWS_KEYS}
    windows: list[dict] = []
    series = {group: {key: [] for key in METRIC_KEYS} for group in groups}
    deltas: dict[str, list[float]] = {
        "delta_improvement": [],
        "delta_brier_cal": [],
        "delta_hit_rate": [],
    }

    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in enriched if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        split = event_level_split(window_rows, embargo_days=embargo_days)
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "events": len(split.get("train", []))
            + len(split.get("valid", []))
            + len(split.get("test", [])),
            "groups": {},
        }
        for group, extra in groups.items():
            _patch_feature_names(extra)
            try:
                result = train_m1(
                    copy.deepcopy(window_rows),
                    model_dir=None,
                    embargo_days=embargo_days,
                    label_horizon=label_horizon,
                )
            finally:
                _restore_feature_names()
            metrics = _metrics(result)
            entry["groups"][group] = metrics
            for key in METRIC_KEYS:
                series[group][key].append(metrics.get(key))
            if group == "news":
                base = entry["groups"]["base"]
                for delta_key, metric_key, sign in (
                    ("delta_improvement", "improvement", 1.0),
                    ("delta_brier_cal", "brier_m1_cal", -1.0),
                    ("delta_hit_rate", "hit_rate", 1.0),
                ):
                    base_value = base.get(metric_key)
                    value = metrics.get(metric_key)
                    if isinstance(base_value, (int, float)) and isinstance(value, (int, float)):
                        deltas[delta_key].append(round(sign * (value - base_value), 6))
        windows.append(entry)

    summary: dict[str, Any] = {
        group: {key: _summary(series[group][key]) for key in METRIC_KEYS} for group in groups
    }
    for key, values in deltas.items():
        summary["news"][key] = _summary(values)
    better = sum(
        1
        for window in windows
        if (window["groups"]["news"].get("improvement") or -1.0)
        > (window["groups"]["base"].get("improvement") or -1.0)
    )
    summary["news"]["better_windows"] = better
    mean_delta = summary["news"]["delta_improvement"]["mean"]
    accepted = bool(better >= 3 and isinstance(mean_delta, (int, float)) and mean_delta > 0)

    return {
        "dataset": "xasset",
        "label_horizon": label_horizon,
        "embargo_days": embargo_days,
        "base_feature_count": len(ORIG_FEATURE_NAMES),
        "fractions": fractions,
        "candidate_keys": {"news": list(NEWS_KEYS)},
        "min_corroboration": min_corroboration,
        "coverage": replay["coverage"],
        "replay_audit": {key: value for key, value in replay.items() if key != "coverage"},
        "archive": archive_stats,
        "blocked_check": blocked,
        "redundancy": red,
        "windows": windows,
        "summary": summary,
        "verdict": {
            "accepted": accepted,
            "rule": "better_windows>=3 且 Δimprovement 均值>0",
            "better_windows": better,
            "mean_delta_improvement": mean_delta,
        },
        "proxy_notes": [
            "archive 行无 importance 分值/source_count；v2 用 adapt_archive_rows(derive_sources=True) 按 ±10min+同类型+标题相似度派生 source_count",
            "印证门 v2 使用 NewsEventSource 默认 min_corroboration（不再统一放宽到 0.5）；单报 source_count=1→0.5、双报 0.815、≥3→1.0",
            "news_corroboration 改为窗口内真实 _corroboration(source_count) 均值，替代旧 log1p(news_hits)",
            "news_hits = 24h 窗口内 importance>=60（is_important）的归档新闻条数",
            "news_sentiment 取 NewsTrack.sentiment_score（0.5 中性）；覆盖率为偏离中性的比例",
            "只有桶级（宏观广播）方向，无个股 symbol 级信号",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="新闻强度连续化增益消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--archive", default=str(DEFAULT_ARCHIVE))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--fractions", default=",".join(str(v) for v in DEFAULT_FRACTIONS))
    parser.add_argument(
        "--min-corroboration",
        type=float,
        default=MIN_CORROBORATION,
        help="印证门；v2 默认 0.815（不再放宽到 0.5）",
    )
    args = parser.parse_args(argv)

    samples_path = Path(args.samples)
    archive_path = Path(args.archive)
    for path in (samples_path, archive_path):
        if not path.is_file():
            print(f"[exp] 输入缺失：{path}", file=sys.stderr)
            return 2
    rows = load_rows(samples_path)
    if not rows:
        print(f"[exp] 样本为空：{samples_path}", file=sys.stderr)
        return 2
    archive = load_archive(archive_path)
    fractions = [float(value) for value in str(args.fractions).split(",") if value.strip()]

    report = run(
        rows, archive, fractions, args.embargo_days, args.label_horizon, args.min_corroboration
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    news = report["summary"]["news"]
    print(
        f"[exp] rows={len(rows)} archive={report['archive']['archive_rows_adapted']} gate={report['min_corroboration']} → {out}"
    )
    print(
        f"  news Δimp={news['delta_improvement']['mean']:+.6f} "
        f"Δcal={news['delta_brier_cal']['mean']:+.6f} "
        f"better={news['better_windows']}/{len(report['windows'])} "
        f"hit={news['hit_rate']['mean']:.4f} shadow={news['shadow_allowed']['mean']:.2f} "
        f"accepted={report['verdict']['accepted']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
