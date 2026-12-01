#!/usr/bin/env python3
"""离线消融：19-DAL 点位特征（positioning + fedwatch）是否给 M1 带来增益。

对应 TECHNICAL_DESIGN §7.1 的 P0-1 / P0-2：
    * P0-1 positioning：``funding_rate_pct`` / ``long_short_ratio`` /
      ``derivatives_spot`` OI + 清算，严格 ``as_of <= 事件时点``；
    * P0-2 议息预期差：``fedwatch`` cut/hold/hike 作为市场级代理。

做法：
    * 样本默认 ``ml_data/event_samples_365d_ev_micro.jsonl``；若行内没有
      ``dal_features``，用 ``DalFeatureBuilder`` 按 ``ts`` 现场补算（只读 19-DAL）；
    * 4 个扩张窗口（55%/70%/85%/100%）+ embargo 5 天；
    * 每个窗口对比：40 维基线 vs 基线 + DAL 特征（临时并入 evidence 列）；
    * 预注册门禁：DAL 行覆盖率 ≥30%，且 4 窗中 ≥3 窗 Brier 改善。

用法：
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_29_dal_feature_gain.py
    python3 scripts/experiments/exp_29_dal_feature_gain.py --samples ml_data/xxx.jsonl
"""

from __future__ import annotations

# ruff: noqa: E402 — 先把 29 根目录加入 sys.path 才能导入 event_driven
import argparse
import copy
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import event_driven.m1_model as m1  # noqa: E402
from event_driven.dal_features import (  # noqa: E402
    DAL_FEATURE_NAMES,
    DAL_NEUTRAL_VALUES,
    DalFeatureBuilder,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "dal_feature_gain.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
EMBARGO_DAYS = m1.EMBARGO_DAYS
COVERAGE_GATE = 0.30
BETTER_WINDOWS_GATE = 3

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

# 特征清单切片：base15 + evidence + micro（与 m1_model 当前结构一致）。
_BASE_NAMES = m1.FEATURE_NAMES[
    : len(m1.FEATURE_NAMES) - len(m1.MICRO_FEATURE_NAMES) - len(m1.EVIDENCE_FEATURE_NAMES)
]
_ORIG_EVIDENCE = m1.EVIDENCE_FEATURE_NAMES
_ORIG_FEATURE_NAMES = m1.FEATURE_NAMES


def _patch_feature_names(extra: tuple[str, ...]) -> None:
    evidence = _ORIG_EVIDENCE + tuple(extra)
    m1.EVIDENCE_FEATURE_NAMES = evidence
    m1.FEATURE_NAMES = tuple(_BASE_NAMES) + evidence + tuple(m1.MICRO_FEATURE_NAMES)


def _restore_feature_names() -> None:
    m1.EVIDENCE_FEATURE_NAMES = _ORIG_EVIDENCE
    m1.FEATURE_NAMES = _ORIG_FEATURE_NAMES


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def enrich_dal(rows: list[dict], builder: DalFeatureBuilder) -> dict:
    """补齐 ``dal_features`` 并统计覆盖率（不覆盖已有值）。"""
    counts = dict.fromkeys(DAL_FEATURE_NAMES, 0)
    rows_with_dal = 0
    for row in rows:
        features = row.get("dal_features")
        if not isinstance(features, Mapping):
            moment = _parse_ts(row.get("ts"))
            if moment is None:
                features = {}
            else:
                values, provided = builder.features_with_provenance(
                    str(row.get("asset_class") or ""), moment
                )
                features = values
                row["_dal_provided"] = sorted(provided)
            row["dal_features"] = dict(features)
        values = row.get("dal_features") or {}
        if float(values.get("dal_available_n") or 0.0) > 0:
            rows_with_dal += 1
        provided = set(row.get("_dal_provided") or ())
        for name in DAL_FEATURE_NAMES:
            if name == "dal_available_n":
                continue
            neutral = DAL_NEUTRAL_VALUES[name]
            if name in provided or abs(float(values.get(name, neutral)) - neutral) > 1e-12:
                counts[name] += 1
    total = len(rows) or 1
    return {
        "rows": len(rows),
        "rows_with_dal": rows_with_dal,
        "coverage_ratio": round(rows_with_dal / total, 4),
        "feature_coverage_ratio": {name: round(count / total, 4) for name, count in counts.items()},
        "coverage_gate": COVERAGE_GATE,
        "coverage_gate_passed": rows_with_dal / total >= COVERAGE_GATE,
        "missing_policy": "缺失写中性值并计入 dal_available_n；不造数",
    }


def _with_dal(row: Mapping[str, Any]) -> dict:
    clone = copy.deepcopy(dict(row))
    evidence = dict(clone.get("evidence_features") or {})
    dal = clone.get("dal_features") if isinstance(clone.get("dal_features"), Mapping) else {}
    for name in DAL_FEATURE_NAMES:
        evidence[name] = float(dal.get(name, DAL_NEUTRAL_VALUES[name]))
    clone["evidence_features"] = evidence
    return clone


def _metrics(result: Mapping[str, Any]) -> dict:
    metrics = (result.get("manifest") or {}).get("metrics") or {}
    out = {key: metrics.get(key) for key in METRIC_KEYS}
    out["trained"] = bool(result.get("trained"))
    out["reason"] = result.get("reason")
    return out


def _event_cutoffs(rows: list[dict], fractions: tuple[float, ...]) -> list[tuple[float, datetime]]:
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


def run(rows: list[dict], fractions: tuple[float, ...], label_horizon: str) -> dict:
    windows: list[dict] = []
    delta_improvement: list[float] = []
    delta_brier: list[float] = []
    dal_rows_all = [_with_dal(row) for row in rows]

    for index, (fraction, cutoff) in enumerate(_event_cutoffs(rows, fractions), start=1):
        window_rows = [row for row in rows if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        window_dal = [row for row in dal_rows_all if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        base = _metrics(
            m1.train_m1(copy.deepcopy(window_rows), model_dir=None, label_horizon=label_horizon)
        )
        _patch_feature_names(DAL_FEATURE_NAMES)
        try:
            plus = _metrics(m1.train_m1(window_dal, model_dir=None, label_horizon=label_horizon))
        finally:
            _restore_feature_names()

        entry = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "base": base,
            "plus_dal": plus,
        }
        if isinstance(base.get("improvement"), (int, float)) and isinstance(
            plus.get("improvement"), (int, float)
        ):
            delta_improvement.append(plus["improvement"] - base["improvement"])
            entry["delta_improvement"] = round(delta_improvement[-1], 6)
        if isinstance(base.get("brier_m1_cal"), (int, float)) and isinstance(
            plus.get("brier_m1_cal"), (int, float)
        ):
            delta_brier.append(base["brier_m1_cal"] - plus["brier_m1_cal"])
            entry["delta_brier_cal"] = round(delta_brier[-1], 6)
        windows.append(entry)

    better = sum(
        1
        for window in windows
        if (window["plus_dal"].get("improvement") or -1.0)
        > (window["base"].get("improvement") or -1.0)
    )
    return {
        "windows": windows,
        "summary": {
            "better_windows": better,
            "total_windows": len(windows),
            "better_windows_gate": BETTER_WINDOWS_GATE,
            "better_windows_passed": better >= BETTER_WINDOWS_GATE,
            "mean_delta_improvement": (
                round(statistics.fmean(delta_improvement), 6) if delta_improvement else None
            ),
            "mean_delta_brier_cal": (
                round(statistics.fmean(delta_brier), 6) if delta_brier else None
            ),
        },
    }


def build_verdict(coverage: dict, ablation: dict) -> dict:
    passed = bool(coverage["coverage_gate_passed"] and ablation["summary"]["better_windows_passed"])
    if not coverage["coverage_gate_passed"]:
        verdict = "不进 M1：DAL 行覆盖率低于 30%（数据缺口，不得用占位补）"
    elif not ablation["summary"]["better_windows_passed"]:
        verdict = "不进 M1：4 窗中改善不足 3 窗，增量落在噪声带"
    else:
        verdict = "可进候选：覆盖率与 4 窗改善均过预注册门禁，需再走 veto 级经济验收"
    return {
        "passes_pre_registered_gate": passed,
        "verdict": verdict,
        "note": "29 仍为 shadow；本实验只回答问题『是否值得进入 M1 候选』，不改变生产开关。",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="19-DAL 点位特征消融（P0-1/P0-2）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument(
        "--fractions",
        default=",".join(str(value) for value in DEFAULT_FRACTIONS),
        help="扩张窗口比例（逗号分隔）",
    )
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2

    fractions = tuple(float(part) for part in args.fractions.split(",") if part.strip())
    builder = DalFeatureBuilder()
    coverage = enrich_dal(rows, builder)
    ablation = run(rows, fractions, args.label_horizon)
    verdict = build_verdict(coverage, ablation)

    payload = {
        "status": "ok",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": str(path),
        "label_horizon": args.label_horizon,
        "fractions": list(fractions),
        "embargo_days": EMBARGO_DAYS,
        "features": list(DAL_FEATURE_NAMES),
        "coverage": coverage,
        "ablation": ablation,
        "verdict": verdict,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = ablation["summary"]
    print(
        f"[dal] rows={coverage['rows']} with_dal={coverage['rows_with_dal']} "
        f"coverage={coverage['coverage_ratio']:.2%} gate="
        f"{'PASS' if coverage['coverage_gate_passed'] else 'FAIL'}({COVERAGE_GATE:.0%})"
    )
    print(f"  feature_coverage={coverage['feature_coverage_ratio']}")
    print(
        f"  better_windows={summary['better_windows']}/{summary['total_windows']} "
        f"mean_delta_improvement={summary['mean_delta_improvement']}"
    )
    print(f"  verdict={verdict['verdict']} out={out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
