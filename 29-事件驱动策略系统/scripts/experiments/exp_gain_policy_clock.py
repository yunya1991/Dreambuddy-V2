#!/usr/bin/env python3
"""离线增益实验：G-04 政策冷却钟（policy_clock）作为 M1 证据特征是否有增益。

背景
    ``event_gate_runner._advance_policy_clock`` 已实现「政策底→市场底」冷却钟
    （10 个交易日冷却、60 个交易日重新武装、方向切换重开），但该状态只用于
    门禁保持，尚未进入 M1 特征。本脚本只做离线消融，不改生产模块、不落盘模型。

做法
    * 样本：``ml_data/event_samples_365d_ev_micro_xasset.jsonl``（40 维基线）；
    * 历史政策事件：``18-数据获取中心/backfill/newsflash_history.archive.jsonl.gz``
      逐行 ``shadow_replay.adapt_archive_row`` 适配，再按
      ``event_asset_matrix.canonical_event_type`` 归一为 canonical 类型，筛出
      ``policy_support`` / ``policy_tightening``；严格只用 ts ≤ t0 的事件；
    * 逐样本 t0 复算冷却钟（与 ``_advance_policy_clock`` 同口径）：
        - ``pc_in_cooldown``：是否处于 10 个交易日冷却期（0/1）；
        - ``pc_days_since``：距钟起点交易日数 log1p；
        - ``pc_remaining``：冷却剩余交易日 / 60（无冷却为 0）；
        - ``pc_repeat_60d``：60 个交易日内同向政策事件数（含起点事件）；
    * 4 个扩张窗口（55%/70%/85%/100%），embargo 5 天，对比 40 维基线；
    * 额外报告非零覆盖率与对现有 40 维的最大 |Pearson r|（冗余度）。

两种政策事件口径（都如实报告，判定以 structured 为准）
    * official  ：完全走 ``adapt_archive_row`` + ``canonical_event_type``（旧路径）；
    * structured：v2 用 39 ``news_taxonomy.classify_event`` 对标题/正文做结构化打标，
      仅当 event_class=macro 且叶子属政策/财政/货币类时，再用流动性语义定向为
      ``policy_support`` / ``policy_tightening``（无法定向即 None，不硬猜）。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_gain_policy_clock.py

输出
    ``ml_data/experiments/gain_policy_clock.json``（不写模型、不联网）。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根/scripts/experiments 加入 sys.path
import argparse
import copy
import gzip
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = BASE_DIR / "scripts"
EXPERIMENTS_DIR = SCRIPTS_DIR / "experiments"
for path in (str(BASE_DIR), str(SCRIPTS_DIR), str(EXPERIMENTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import event_driven.m1_model as m1  # noqa: E402
import exp_29_signal_gain as template  # noqa: E402
from eval_cross_asset_features import load_rows  # noqa: E402
from event_driven.event_asset_matrix import (  # noqa: E402
    _is_liquidity_relief,
    _is_liquidity_tightening,
    canonical_event_type,
)
from event_driven.event_gate_runner import (  # noqa: E402
    POLICY_COOLDOWN_DAYS,
    SECOND_BOTTOM_REARM_DAYS,
    _trading_days_between,
)
from event_driven.m1_model import EMBARGO_DAYS, _parse_ts, train_m1  # noqa: E402
from event_driven.shadow_replay import _load_news_taxonomy, adapt_archive_row  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset.jsonl"
DEFAULT_ARCHIVE = (
    BASE_DIR.parent / "18-数据获取中心" / "backfill" / "newsflash_history.archive.jsonl.gz"
)
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "gain_policy_clock_v2.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)

POLICY_KEYS = ("pc_in_cooldown", "pc_days_since", "pc_remaining", "pc_repeat_60d")
POLICY_TYPES = ("policy_support", "policy_tightening")
METRIC_KEYS = template.METRIC_KEYS
MODES = ("official", "structured")
MIN_COVERAGE = 0.05
REPEAT_WINDOW_DAYS = 60  # pc_repeat_60d 的统计窗口（交易日）
_POLICY_LEAF_PREFIXES = ("macro.policy", "macro.fiscal", "macro.monetary")
_TAXONOMY_CACHE: dict[str, Any] = {"loaded": False, "mod": None}


def _taxonomy():
    if not _TAXONOMY_CACHE["loaded"]:
        _TAXONOMY_CACHE["mod"] = _load_news_taxonomy()
        _TAXONOMY_CACHE["loaded"] = True
    return _TAXONOMY_CACHE["mod"]


def _structured_policy_kind(title: str, description: str, legacy_type: str) -> str | None:
    """v2：用 39 结构化打标判定政策方向；无法定向返回 None（不硬猜）。"""
    tax = _taxonomy()
    if tax is None:
        return None
    tags = tax.classify_event(title, description, legacy_type=legacy_type)
    leaf = str(tags.get("event_type") or "")
    kind = canonical_event_type(leaf, title=title)
    if kind in POLICY_TYPES:
        return kind
    # 结构化门控：仅宏观政策/财政/货币类，再用流动性语义定向（避免泛语境误命中）
    if tags.get("event_class") != "macro" or not leaf.startswith(_POLICY_LEAF_PREFIXES):
        return None
    if _is_liquidity_relief(title):
        return "policy_support"
    if _is_liquidity_tightening(title):
        return "policy_tightening"
    return None


# ── 政策事件抽取 ────────────────────────────────────────────────


def load_policy_events(archive_path: Path) -> tuple[dict[str, list[dict]], dict]:
    """归档 → 两种口径的政策事件列表（只读，不改口径、不造数）。"""
    events: dict[str, list[dict]] = {mode: [] for mode in MODES}
    stats = {"archive_rows": 0, "adapted": 0, "official": 0, "structured": 0}
    by_day: dict[str, dict[tuple[str, str], dict]] = {mode: {} for mode in MODES}
    with gzip.open(archive_path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except ValueError:
                continue
            stats["archive_rows"] += 1
            adapted = adapt_archive_row(row)
            if adapted is None:
                continue
            stats["adapted"] += 1
            title = str(adapted.get("title") or "")
            description = str(row.get("description") or "")
            raw_type = str(row.get("od_event_type") or "")
            kinds = {
                "official": canonical_event_type(str(adapted.get("event_type") or ""), title=title),
                "structured": _structured_policy_kind(title, description, raw_type),
            }
            for mode, kind in kinds.items():
                if kind not in POLICY_TYPES:
                    continue
                moment = _parse_ts(adapted.get("ts"))
                if moment is None:
                    continue
                day = moment.date().isoformat()
                key = (day, kind)
                # 同日同向只留一条（与 backtest_policy_events 的聚类口径一致）
                by_day[mode].setdefault(key, {"ts": adapted["ts"], "kind": kind, "title": title})
    for mode in MODES:
        events[mode] = sorted(
            by_day[mode].values(), key=lambda item: (_parse_ts(item["ts"]), item["kind"])
        )
        stats[mode] = len(events[mode])
    stats["structured_events"] = [
        {
            "ts": item["ts"],
            "kind": item["kind"],
            "title": str(item["title"])[:80],
        }
        for item in events["structured"]
    ]
    return events, stats


# ── 冷却钟复算（与 _advance_policy_clock 同口径） ────────────────


def _zero_features() -> dict[str, float]:
    return dict.fromkeys(POLICY_KEYS, 0.0)


def clock_features(events: list[dict], t0: datetime | None) -> dict[str, float]:
    """按 ts ≤ t0 的历史事件复算冷却钟；无钟/已重新武装 → 全 0。"""
    if t0 is None:
        return _zero_features()
    clock: dict[str, Any] | None = None
    stamps: list[tuple[datetime, str]] = []
    for event in events:
        moment = _parse_ts(event.get("ts"))
        if moment is None:
            continue
        if moment > t0:
            break
        kind = str(event.get("kind"))
        if clock is not None:
            days = _trading_days_between(clock["since"], moment)
            if days >= SECOND_BOTTOM_REARM_DAYS or kind != clock.get("kind"):
                clock = {"kind": kind, "since": event["ts"]}
            else:
                clock["events"] = int(clock.get("events") or 0) + 1
        else:
            clock = {"kind": kind, "since": event["ts"], "events": 1}
        stamps.append((moment, kind))
    if clock is None:
        return _zero_features()
    days = _trading_days_between(clock["since"], t0)
    if days >= SECOND_BOTTOM_REARM_DAYS:
        return _zero_features()
    repeat = sum(
        1
        for moment, kind in stamps
        if kind == clock.get("kind") and _trading_days_between(moment, t0) <= REPEAT_WINDOW_DAYS
    )
    return {
        "pc_in_cooldown": 1.0 if days < POLICY_COOLDOWN_DAYS else 0.0,
        "pc_days_since": round(math.log1p(days), 6),
        "pc_remaining": round(
            max(0, POLICY_COOLDOWN_DAYS - days) / float(SECOND_BOTTOM_REARM_DAYS), 6
        ),
        "pc_repeat_60d": float(repeat),
    }


def _enrich(rows: list[dict], events: list[dict]) -> tuple[list[dict], dict]:
    enriched: list[dict] = []
    coverage = dict.fromkeys(POLICY_KEYS, 0)
    active = 0
    for row in rows:
        item = copy.deepcopy(row)
        features = clock_features(events, _parse_ts(item.get("ts")))
        evidence = dict(item.get("evidence_features") or {})
        evidence.update(features)
        item["evidence_features"] = evidence
        enriched.append(item)
        if any(abs(value) > 1e-12 for value in features.values()):
            active += 1
        for key, value in features.items():
            if abs(float(value)) > 1e-12:
                coverage[key] += 1
    total = len(enriched) or 1
    return enriched, {
        "feature_nonzero_ratio": {key: round(count / total, 4) for key, count in coverage.items()},
        "clock_active_rows": active,
        "clock_active_ratio": round(active / total, 4),
    }


def _redundancy(rows: list[dict]) -> dict[str, dict]:
    """候选特征与现有 40 维的 Pearson r（含 event_type_code / zscore 定点报告）。"""
    template._patch_feature_names(())
    existing = m1.build_feature_rows(rows)
    template._restore_feature_names()
    names = list(template.ORIG_FEATURE_NAMES)
    extras = {
        key: [template._to_float((row.get("evidence_features") or {}).get(key)) for row in rows]
        for key in POLICY_KEYS
    }
    columns = {name: [template._to_float(row.get(name)) for row in existing] for name in names}
    out: dict[str, dict] = {}
    for key, values in extras.items():
        best_name, best_r = None, 0.0
        for name in names:
            r = template._pearson(values, columns[name])
            if abs(r) > abs(best_r):
                best_name, best_r = name, r
        out[key] = {
            "max_abs_r": round(best_r, 4),
            "closest": best_name,
            "r_event_type_code": round(template._pearson(values, columns["event_type_code"]), 4),
            "r_zscore": round(template._pearson(values, columns["zscore"]), 4),
        }
    return out


# ── 4 窗口对比 ──────────────────────────────────────────────────


def _run_mode(
    rows: list[dict],
    events: list[dict],
    fractions: list[float],
    embargo_days: int,
    label_horizon: str,
    cutoffs: list[tuple[float, datetime]],
    baseline: dict[int, dict],
) -> dict:
    enriched, coverage = _enrich(rows, events)
    redundancy = _redundancy(enriched)

    windows: list[dict] = []
    series = {key: [] for key in METRIC_KEYS}
    delta_imp: list[float] = []
    delta_cal: list[float] = []

    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in enriched if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        template._patch_feature_names(POLICY_KEYS)
        try:
            result = train_m1(
                copy.deepcopy(window_rows),
                model_dir=None,
                embargo_days=embargo_days,
                label_horizon=label_horizon,
            )
        finally:
            template._restore_feature_names()
        metrics = template._metrics(result)
        base = baseline[index]
        if isinstance(base.get("improvement"), (int, float)) and isinstance(
            metrics.get("improvement"), (int, float)
        ):
            delta_imp.append(metrics["improvement"] - base["improvement"])
        if isinstance(base.get("brier_m1_cal"), (int, float)) and isinstance(
            metrics.get("brier_m1_cal"), (int, float)
        ):
            delta_cal.append(base["brier_m1_cal"] - metrics["brier_m1_cal"])
        windows.append(
            {
                "window": index,
                "fraction": fraction,
                "cutoff_ts": cutoff.isoformat(),
                "rows": len(window_rows),
                "policy": metrics,
                "base": base,
                "delta_improvement": round(
                    (metrics.get("improvement") or 0.0) - (base.get("improvement") or 0.0), 6
                ),
                "delta_brier_cal": round(
                    (base.get("brier_m1_cal") or 0.0) - (metrics.get("brier_m1_cal") or 0.0), 6
                ),
            }
        )
        for key in METRIC_KEYS:
            series[key].append(metrics.get(key))

    summary = {key: template._summary(series[key]) for key in METRIC_KEYS}
    summary["delta_improvement"] = template._summary(delta_imp)
    summary["delta_brier_cal"] = template._summary(delta_cal)
    better = sum(
        1
        for window in windows
        if (window["policy"].get("improvement") or -1.0)
        > (window["base"].get("improvement") or -1.0)
    )
    summary["better_windows"] = better
    return {
        "event_count": len(events),
        "coverage": coverage,
        "redundancy": redundancy,
        "windows": windows,
        "summary": summary,
    }


def run(
    rows: list[dict],
    events_by_mode: dict[str, list[dict]],
    event_stats: dict,
    fractions: list[float],
    embargo_days: int,
    label_horizon: str,
) -> dict:
    cutoffs = template._event_cutoffs(rows, fractions)

    baseline: dict[int, dict] = {}
    base_windows: list[dict] = []
    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in rows if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        template._patch_feature_names(())
        try:
            result = train_m1(
                copy.deepcopy(window_rows),
                model_dir=None,
                embargo_days=embargo_days,
                label_horizon=label_horizon,
            )
        finally:
            template._restore_feature_names()
        baseline[index] = template._metrics(result)
        base_windows.append(
            {
                "window": index,
                "fraction": fraction,
                "cutoff_ts": cutoff.isoformat(),
                "rows": len(window_rows),
                "base": baseline[index],
            }
        )

    modes: dict[str, Any] = {}
    for mode in MODES:
        payload = _run_mode(
            rows, events_by_mode[mode], fractions, embargo_days, label_horizon, cutoffs, baseline
        )
        summary = payload["summary"]
        thresholds = {
            "better_windows_ge_3": summary["better_windows"] >= 3,
            "mean_delta_improvement_pos": (summary["delta_improvement"]["mean"] or 0.0) > 0,
            "min_feature_coverage_ge_5pct": min(
                payload["coverage"]["feature_nonzero_ratio"].values() or [0.0]
            )
            >= MIN_COVERAGE,
        }
        payload["thresholds"] = thresholds
        payload["verdict"] = "include" if all(thresholds.values()) else "exclude"
        payload["decisive"] = mode == "structured"
        modes[mode] = payload

    structured = modes["structured"]
    min_coverage = min(structured["coverage"]["feature_nonzero_ratio"].values() or [0.0])
    decision = {
        "verdict": structured["verdict"],
        "basis": "structured",
        "better_windows": structured["summary"]["better_windows"],
        "mean_delta_improvement": structured["summary"]["delta_improvement"]["mean"],
        "min_feature_coverage": min_coverage,
        "reason": (
            "policy_events_zero_or_coverage_below_5pct:不能训练出差异"
            if min_coverage < MIN_COVERAGE
            else "4_window_rule_not_met"
        ),
    }

    return {
        "dataset": "xasset",
        "label_horizon": label_horizon,
        "embargo_days": embargo_days,
        "base_feature_count": len(template.ORIG_FEATURE_NAMES),
        "fractions": fractions,
        "candidate_keys": list(POLICY_KEYS),
        "policy_types": list(POLICY_TYPES),
        "policy_clock": {
            "cooldown_trading_days": POLICY_COOLDOWN_DAYS,
            "rearm_trading_days": SECOND_BOTTOM_REARM_DAYS,
        },
        "event_stats": event_stats,
        "sample_window": {
            "first": min(r.get("ts") for r in rows),
            "last": max(r.get("ts") for r in rows),
        },
        "baseline_windows": base_windows,
        "modes": modes,
        "decision": decision,
        "decision_basis": "structured",
        "notes": (
            "official 口径完全走 adapt_archive_row + canonical_event_type（旧路径）；"
            "structured 口径用 39 classify_event 结构化打标（event_class=macro 且叶子属"
            "政策/财政/货币）再用流动性语义定向为 policy_support/policy_tightening。"
            "判定以 structured 为准；若事件数或覆盖率不足 5% → 无法训练出差异，判 exclude。"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G-04 政策冷却钟特征增益消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--archive", default=str(DEFAULT_ARCHIVE))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--fractions", default=",".join(str(v) for v in DEFAULT_FRACTIONS))
    args = parser.parse_args(argv)

    samples = Path(args.samples)
    archive = Path(args.archive)
    if not samples.is_file():
        print(f"[exp] 样本缺失：{samples}", file=sys.stderr)
        return 2
    if not archive.is_file():
        print(f"[exp] 归档缺失：{archive}", file=sys.stderr)
        return 2
    rows = load_rows(samples)
    if not rows:
        print(f"[exp] 样本为空：{samples}", file=sys.stderr)
        return 2

    events_by_mode, event_stats = load_policy_events(archive)
    fractions = [float(value) for value in str(args.fractions).split(",") if value.strip()]
    report = run(
        rows, events_by_mode, event_stats, fractions, args.embargo_days, args.label_horizon
    )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[exp] rows={len(rows)} base={report['base_feature_count']}d → {out}")
    print(
        f"[exp] policy events: official={event_stats['official']} structured={event_stats['structured']} "
        f"(archive_rows={event_stats['archive_rows']}, adapted={event_stats['adapted']})"
    )
    print(f"[exp] decision={report['decision']['verdict']} reason={report['decision']['reason']}")
    for mode in MODES:
        payload = report["modes"][mode]
        summary = payload["summary"]
        cov = payload["coverage"]["feature_nonzero_ratio"]
        print(
            f"  {mode:8s} Δimp={summary['delta_improvement']['mean']:+.6f} "
            f"Δcal={summary['delta_brier_cal']['mean']:+.6f} "
            f"better={summary['better_windows']}/{len(payload['windows'])} "
            f"cov={cov} → {payload['verdict']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
