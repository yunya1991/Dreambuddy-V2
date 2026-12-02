#!/usr/bin/env python3
"""离线消融：G-01 事件四要素（``event_tag``）是否给 M1 40 维带来增益。

背景
    现行 M1 只吃 ``matrix_score`` / ``stat`` / 5 个价格特征 / 15 维证据 / 13 维微观。
    ``event_tag.build_event_tag`` 已经能算 surprise / credibility / capacity /
    quality / strength_multiplier / tighten_only 六个标签，但从未进过模型。

做法
    * 样本：``ml_data/event_samples_365d_ev_micro_xasset.jsonl``（40 维基线）；
    * 逐行用 ``build_event_tag`` 计算六要素，注入 ``evidence_features``；
    * 4 个扩张窗口（55%/70%/85%/100%），embargo 5 天，对比 40 维基线；
    * 统计每列相对默认值的非中性覆盖率 / 标准差 / 取值数（判断有无信息量）；
    * 统计每个候选对现有 40 维的最大 |Pearson r|（冗余度）。

两种口径（都写进报告，结论以 structured 为准）
    * strict      —— 只认样本行里的 ``actor`` / ``tags.actor``；归档样本没有该字段，
                     按 event_tag 既有降级口径：actor 缺失 → A=0.4，credibility 落到
                     默认值，capacity 缺失回落 0.4，surprise 缺失只降 quality。
                     **不臆造任何数值。**
    * structured  —— v2：用 39 ``news_taxonomy.classify_event`` 对样本标题做结构化打标，
                     填真实 ``actor`` / ``surprise`` / ``capacity``（缺失仍为 None，
                     走既有降级）。回答「39 补齐打标后四要素是否带来增益」。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_gain_event_tag.py

输出
    ``ml_data/experiments/gain_event_tag.json``（不写模型、不联网）。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根与 scripts 加入 sys.path
import argparse
import copy
import json
import math
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = BASE_DIR / "scripts"
for path in (str(BASE_DIR), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import event_driven.m1_model as m1  # noqa: E402
from eval_cross_asset_features import load_rows  # noqa: E402
from event_driven.event_tag import build_event_tag, strength_multiplier  # noqa: E402
from event_driven.m1_model import EMBARGO_DAYS, _parse_ts, event_level_split, train_m1  # noqa: E402
from event_driven.shadow_replay import _load_news_taxonomy  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "gain_event_tag_v2.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)

TAG_KEYS = (
    "tag_surprise",
    "tag_credibility",
    "tag_capacity",
    "tag_quality",
    "tag_strength_mult",
    "tag_tighten_only",
)
MODES = ("strict", "structured")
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


def _tag_defaults() -> dict[str, float]:
    """actor/surprise/capacity 全缺失时的降级标签值（即"中性值"）。"""
    tag = build_event_tag("monetary_policy", None, actor=None, surprise=None, capacity=None)
    return {
        "tag_surprise": 0.0,  # build_event_tag 缺失 → None，特征层落 0.0
        "tag_credibility": tag.credibility,
        "tag_capacity": tag.capacity,
        "tag_quality": tag.quality,
        "tag_strength_mult": strength_multiplier(tag),
        "tag_tighten_only": 1.0,
    }


TAG_DEFAULTS = _tag_defaults()


def _patch_feature_names(extra: tuple[str, ...]) -> None:
    """把候选特征临时并进特征清单（实验结束恢复）。"""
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


def _row_actor(row: dict) -> str | None:
    tags = row.get("tags") if isinstance(row.get("tags"), dict) else {}
    return row.get("actor") or tags.get("actor") or None


_TAXONOMY_CACHE: dict[str, Any] = {"loaded": False, "mod": None}


def _taxonomy():
    """懒加载 39 news_taxonomy（结构化打标）；失败返回 None。"""
    if not _TAXONOMY_CACHE["loaded"]:
        _TAXONOMY_CACHE["mod"] = _load_news_taxonomy()
        _TAXONOMY_CACHE["loaded"] = True
    return _TAXONOMY_CACHE["mod"]


def _tag_extras(row: dict, mode: str) -> tuple[dict[str, float], dict[str, bool]]:
    """单行 -> 六要素特征值 + 字段可用性标记（供覆盖率统计）。"""
    actor = _row_actor(row)
    surprise = None
    capacity = None
    if mode == "structured":
        tax = _taxonomy()
        if tax is not None:
            tags = tax.classify_event(
                str(row.get("title") or ""), "", legacy_type=str(row.get("event_type") or "")
            )
            actor = tags.get("actor")
            surprise = tags.get("surprise")
            capacity = tags.get("capacity")
    tag = build_event_tag(
        str(row.get("event_type") or ""),
        row.get("sub_type"),
        actor=actor,
        surprise=surprise,
        capacity=capacity,
    )
    values = {
        "tag_surprise": 0.0 if tag.surprise is None else float(tag.surprise),
        "tag_credibility": float(tag.credibility),
        "tag_capacity": float(tag.capacity),
        "tag_quality": float(tag.quality),
        "tag_strength_mult": strength_multiplier(tag),
        "tag_tighten_only": 1.0 if tag.tighten_only else 0.0,
    }
    available = {
        "actor": "actor_missing" not in tag.notes,
        "surprise": "surprise_missing" not in tag.notes,
        "capacity": "capacity_missing" not in tag.notes,
    }
    return values, available


def _enrich(rows: list[dict], mode: str) -> tuple[list[dict], dict, dict]:
    enriched: list[dict] = []
    collected: dict[str, list[float]] = {key: [] for key in TAG_KEYS}
    available_hits = dict.fromkeys(("actor", "surprise", "capacity"), 0)
    for row in rows:
        item = copy.deepcopy(row)
        values, available = _tag_extras(item, mode)
        evidence = dict(item.get("evidence_features") or {})
        evidence.update(values)
        item["evidence_features"] = evidence
        enriched.append(item)
        for key in TAG_KEYS:
            collected[key].append(_to_float(values[key]))
        for key, hit in available.items():
            available_hits[key] += int(bool(hit))
    total = len(enriched) or 1
    return (
        enriched,
        _coverage(collected, total),
        {key: round(count / total, 4) for key, count in available_hits.items()},
    )


def _coverage(collected: dict[str, list[float]], total: int) -> dict[str, dict]:
    """每列的非中性覆盖率 / 均值 / 标准差 / 取值数。"""
    out: dict[str, dict] = {}
    for key, values in collected.items():
        default = TAG_DEFAULTS[key]
        non_default = sum(1 for value in values if abs(value - default) > 1e-9)
        mean = statistics.fmean(values) if values else 0.0
        std = statistics.pstdev(values) if len(values) > 1 else 0.0
        out[key] = {
            "default": round(default, 6),
            "mean": round(mean, 6),
            "std": round(std, 6),
            "distinct": len({round(value, 6) for value in values}),
            "non_default_rate": round(non_default / total, 4),
            "degenerate": bool(std <= 1e-12),
        }
    return out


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


def _redundancy(enriched: list[dict]) -> dict[str, dict]:
    """候选特征与现有 40 维的 Pearson r（用于判断冗余）。"""
    _patch_feature_names(())
    existing = m1.build_feature_rows(enriched)
    _restore_feature_names()
    extras = {
        key: [_to_float((row.get("evidence_features") or {}).get(key)) for row in enriched]
        for key in TAG_KEYS
    }
    names = list(ORIG_FEATURE_NAMES)
    out: dict[str, dict] = {}
    for key, values in extras.items():
        best_name, best_r = None, 0.0
        for name in names:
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


def _run_mode(rows, enriched, fractions, embargo_days, label_horizon) -> dict:
    cutoffs = _event_cutoffs(rows, fractions)
    windows: list[dict] = []
    base_series = {key: [] for key in METRIC_KEYS}
    tag_series = {key: [] for key in METRIC_KEYS}
    delta_improvement: list[float] = []
    delta_brier_cal: list[float] = []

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
        for group, extra in (("base", ()), ("tag", TAG_KEYS)):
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
            target = base_series if group == "base" else tag_series
            for key in METRIC_KEYS:
                target[key].append(metrics.get(key))
        base_imp = entry["groups"]["base"].get("improvement")
        base_cal = entry["groups"]["base"].get("brier_m1_cal")
        tag_imp = entry["groups"]["tag"].get("improvement")
        tag_cal = entry["groups"]["tag"].get("brier_m1_cal")
        if isinstance(base_imp, (int, float)) and isinstance(tag_imp, (int, float)):
            delta_improvement.append(tag_imp - base_imp)
        if isinstance(base_cal, (int, float)) and isinstance(tag_cal, (int, float)):
            delta_brier_cal.append(base_cal - tag_cal)
        entry["delta_improvement"] = round(delta_improvement[-1], 6) if delta_improvement else None
        entry["delta_brier_cal"] = round(delta_brier_cal[-1], 6) if delta_brier_cal else None
        windows.append(entry)

    summary = {"base": {key: _summary(base_series[key]) for key in METRIC_KEYS}}
    summary["tag"] = {key: _summary(tag_series[key]) for key in METRIC_KEYS}
    summary["tag"]["delta_improvement"] = _summary(delta_improvement)
    summary["tag"]["delta_brier_cal"] = _summary(delta_brier_cal)
    summary["tag"]["better_windows"] = sum(
        1
        for window in windows
        if (window["groups"]["tag"].get("improvement") or -1.0)
        > (window["groups"]["base"].get("improvement") or -1.0)
    )
    return {"windows": windows, "summary": summary}


def run(rows: list[dict], fractions: list[float], embargo_days: int, label_horizon: str) -> dict:
    modes: dict[str, dict] = {}
    for mode in MODES:
        enriched, coverage, availability = _enrich(rows, mode)
        redundancy = _redundancy(enriched)
        result = _run_mode(rows, enriched, fractions, embargo_days, label_horizon)
        modes[mode] = {
            "coverage": coverage,
            "field_availability": availability,
            "redundancy": redundancy,
            "degenerate_keys": [key for key, item in coverage.items() if item["degenerate"]],
            **result,
        }

    structured = modes["structured"]["summary"]["tag"]
    structured_degenerate = set(modes["structured"]["degenerate_keys"])
    recommends = (
        not structured_degenerate
        and structured["better_windows"] >= 3
        and (structured["delta_improvement"]["mean"] or 0.0) > 0
    )
    verdict = {
        "rule": "structured 口径下 ≥3/4 窗口 improvement 更优且 Δimprovement 均值>0 才建议纳入",
        "recommend_include": bool(recommends),
        "basis": "structured",
        "delta_improvement_mean": structured["delta_improvement"]["mean"],
        "delta_brier_cal_mean": structured["delta_brier_cal"]["mean"],
        "better_windows": structured["better_windows"],
        "degenerate_keys": sorted(structured_degenerate),
    }
    return {
        "dataset": "xasset",
        "label_horizon": label_horizon,
        "embargo_days": embargo_days,
        "base_feature_count": len(ORIG_FEATURE_NAMES),
        "fractions": fractions,
        "candidate_keys": list(TAG_KEYS),
        "tag_defaults": TAG_DEFAULTS,
        "modes": modes,
        "verdict": verdict,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G-01 事件四要素增益消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--fractions", default=",".join(str(v) for v in DEFAULT_FRACTIONS))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[exp] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[exp] 样本为空：{path}", file=sys.stderr)
        return 2
    fractions = [float(value) for value in str(args.fractions).split(",") if value.strip()]

    report = run(rows, fractions, args.embargo_days, args.label_horizon)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[exp] rows={len(rows)} modes={list(MODES)} → {out}")
    for mode in MODES:
        item = report["modes"][mode]["summary"]["tag"]
        print(
            f"  {mode:11s} Δimp={item['delta_improvement']['mean']:+.6f} "
            f"Δcal={item['delta_brier_cal']['mean']:+.6f} "
            f"better={item['better_windows']}/{len(report['modes'][mode]['windows'])} "
            f"hit={item['hit_rate']['mean']:.4f} shadow={item['shadow_allowed']['mean']:.2f} "
            f"degenerate={report['modes'][mode]['degenerate_keys']}"
        )
    print(f"  verdict: include={report['verdict']['recommend_include']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
