#!/usr/bin/env python3
"""离线消融：19-DAL 点位特征（positioning + fedwatch）是否给 M1 带来增益。

对应 TECHNICAL_DESIGN §7.1 的 P0-1 / P0-2：
    * P0-1 positioning：``funding_rate_pct`` / ``long_short_ratio`` /
      ``derivatives_spot`` OI + 清算，严格 ``as_of <= 事件时点``；
    * P0-2 议息预期差：``fedwatch`` cut/hold/hike 作为市场级代理。

**预注册门禁修订（2026-12-02 用户确认）**：
    positioning 只对 ``crypto_l1l2`` 生效，用「全样本行覆盖率」会结构性不可达；
    故覆盖率改为**适用桶内覆盖率**：
        - positioning：分母 = ``crypto_l1l2`` 行，覆盖率 ≥30% 且 ≥3/4 窗改善；
        - fedwatch：市场级，分母 = 全样本行，覆盖率 ≥30% 且 ≥3/4 窗改善；
        - all：保留旧口径（全样本）仅作参考，不作为准入依据。
    变体独立训练/评估，避免 fedwatch 与 positioning 相互混淆。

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
from typing import Any, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import event_driven.m1_model as m1  # noqa: E402
from event_driven.dal_features import (  # noqa: E402
    DAL_NEUTRAL_VALUES,
    POSITIONING_BUCKETS,
    DalFeatureBuilder,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "dal_feature_gain.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
EMBARGO_DAYS = m1.EMBARGO_DAYS
COVERAGE_GATE = 0.30
BETTER_WINDOWS_GATE = 3

POSITIONING_FEATURES: tuple[str, ...] = (
    "dal_funding_z",
    "dal_long_short_pct",
    "dal_oi_change_7d",
    "dal_liq_imbalance",
)
FEDWATCH_FEATURES: tuple[str, ...] = ("dal_fed_cut", "dal_fed_hold", "dal_fed_hike")
MACRO_FEATURES: tuple[str, ...] = (
    "dal_cpi_surprise",
    "dal_nfp_surprise",
    "dal_ppi_surprise",
)
ALL_FEATURES: tuple[str, ...] = (
    POSITIONING_FEATURES + FEDWATCH_FEATURES + MACRO_FEATURES + ("dal_available_n",)
)

# 变体 → 注入 M1 的特征列（顺序固定）。
VARIANTS: dict[str, tuple[str, ...]] = {
    "positioning": POSITIONING_FEATURES,
    "fedwatch": FEDWATCH_FEATURES,
    "macro": MACRO_FEATURES,
    "all": ALL_FEATURES,
}
# 覆盖率分母口径：positioning 仅适用桶，其余为市场级/全样本。
COVERAGE_SCOPE: dict[str, str] = {
    "positioning": "crypto_l1l2",
    "fedwatch": "all",
    "macro": "all",
    "all": "all",
}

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


def _patch_feature_names(extra: Sequence[str]) -> None:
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


def _is_applicable(row: Mapping[str, Any], scope: str) -> bool:
    if scope == "all":
        return True
    return str(row.get("asset_class") or "") in POSITIONING_BUCKETS


def _has_feature(row: Mapping[str, Any], name: str) -> bool:
    provided = set(row.get("_dal_provided") or ())
    if name in provided:
        return True
    values = row.get("dal_features") if isinstance(row.get("dal_features"), Mapping) else {}
    neutral = DAL_NEUTRAL_VALUES[name]
    return abs(float(values.get(name, neutral)) - neutral) > 1e-12


def enrich_dal(rows: list[dict], builder: DalFeatureBuilder) -> None:
    """现场重算 ``dal_features`` 并记录 provided 集合（确保口径一致）。"""
    for row in rows:
        moment = _parse_ts(row.get("ts"))
        if moment is None:
            row["dal_features"] = dict(DAL_NEUTRAL_VALUES)
            row["_dal_provided"] = []
            continue
        values, provided = builder.features_with_provenance(
            str(row.get("asset_class") or ""), moment
        )
        row["dal_features"] = dict(values)
        row["_dal_provided"] = sorted(provided)


def compute_coverage(rows: Sequence[Mapping[str, Any]]) -> dict:
    """按“适用桶内覆盖率”统计每个特征族与单列覆盖率。"""
    crypto_rows = [row for row in rows if str(row.get("asset_class") or "") in POSITIONING_BUCKETS]

    def _group(names: Sequence[str], scope: str) -> dict:
        denominator = crypto_rows if scope == "crypto_l1l2" else list(rows)
        denominator_n = len(denominator) or 1
        hits = sum(1 for row in denominator if any(_has_feature(row, name) for name in names))
        ratio = hits / denominator_n
        return {
            "scope": scope,
            "denominator_rows": len(denominator),
            "rows_with_feature": hits,
            "coverage_ratio": round(ratio, 4),
            "coverage_gate": COVERAGE_GATE,
            "coverage_gate_passed": ratio >= COVERAGE_GATE,
        }

    per_feature: dict[str, float] = {}
    for name in ALL_FEATURES:
        if name == "dal_available_n":
            continue
        scope = "crypto_l1l2" if name in POSITIONING_FEATURES else "all"
        denominator = crypto_rows if scope == "crypto_l1l2" else list(rows)
        denominator_n = len(denominator) or 1
        hits = sum(1 for row in denominator if _has_feature(row, name))
        per_feature[name] = round(hits / denominator_n, 4)

    return {
        "rows": len(rows),
        "crypto_rows": len(crypto_rows),
        "groups": {name: _group(VARIANTS[name], COVERAGE_SCOPE[name]) for name in VARIANTS},
        "per_feature": per_feature,
        "missing_policy": "缺失写中性值并计入 dal_available_n；不造数",
    }


def _with_features(row: Mapping[str, Any], names: Sequence[str]) -> dict:
    clone = copy.deepcopy(dict(row))
    evidence = dict(clone.get("evidence_features") or {})
    dal = clone.get("dal_features") if isinstance(clone.get("dal_features"), Mapping) else {}
    for name in names:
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


def _summarise_variant(windows: list[dict], name: str) -> dict:
    better = sum(
        1
        for window in windows
        if (window["variants"][name].get("improvement") or -1.0)
        > (window["base"].get("improvement") or -1.0)
    )
    deltas = [
        window["delta_improvement"][name]
        for window in windows
        if window.get("delta_improvement", {}).get(name) is not None
    ]
    return {
        "better_windows": better,
        "total_windows": len(windows),
        "better_windows_gate": BETTER_WINDOWS_GATE,
        "better_windows_passed": better >= BETTER_WINDOWS_GATE,
        "mean_delta_improvement": round(statistics.fmean(deltas), 6) if deltas else None,
        "mean_delta_brier_cal": None,
    }


def run(rows: list[dict], fractions: tuple[float, ...], label_horizon: str) -> dict:
    windows: list[dict] = []
    variant_rows = {
        name: [_with_features(row, names) for row in rows] for name, names in VARIANTS.items()
    }

    for index, (fraction, cutoff) in enumerate(_event_cutoffs(rows, fractions), start=1):
        window_rows = [row for row in rows if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        base = _metrics(
            m1.train_m1(copy.deepcopy(window_rows), model_dir=None, label_horizon=label_horizon)
        )
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "base": base,
            "variants": {},
            "delta_improvement": {},
            "delta_brier_cal": {},
        }
        for name, names in VARIANTS.items():
            window_dal = [
                row for row in variant_rows[name] if (_parse_ts(row.get("ts")) or cutoff) <= cutoff
            ]
            _patch_feature_names(names)
            try:
                result = _metrics(
                    m1.train_m1(window_dal, model_dir=None, label_horizon=label_horizon)
                )
            finally:
                _restore_feature_names()
            entry["variants"][name] = result
            if isinstance(base.get("improvement"), (int, float)) and isinstance(
                result.get("improvement"), (int, float)
            ):
                entry["delta_improvement"][name] = round(
                    result["improvement"] - base["improvement"], 6
                )
            if isinstance(base.get("brier_m1_cal"), (int, float)) and isinstance(
                result.get("brier_m1_cal"), (int, float)
            ):
                entry["delta_brier_cal"][name] = round(
                    base["brier_m1_cal"] - result["brier_m1_cal"], 6
                )
        windows.append(entry)

    summaries = {name: _summarise_variant(windows, name) for name in VARIANTS}
    for name, summary in summaries.items():
        briers = [
            window["delta_brier_cal"][name]
            for window in windows
            if window["delta_brier_cal"].get(name) is not None
        ]
        summary["mean_delta_brier_cal"] = round(statistics.fmean(briers), 6) if briers else None
    return {"windows": windows, "summary": summaries}


def _group_verdict(name: str, coverage: Mapping[str, Any], summary: Mapping[str, Any]) -> dict:
    coverage_ok = bool(coverage["coverage_gate_passed"])
    better_ok = bool(summary["better_windows_passed"])
    return {
        "coverage_scope": coverage["scope"],
        "coverage_ratio": coverage["coverage_ratio"],
        "coverage_gate_passed": coverage_ok,
        "better_windows": summary["better_windows"],
        "total_windows": summary["total_windows"],
        "better_windows_passed": better_ok,
        "passed": coverage_ok and better_ok,
    }


def build_verdict(coverage: dict, ablation: dict) -> dict:
    groups = {
        name: _group_verdict(name, coverage["groups"][name], ablation["summary"][name])
        for name in VARIANTS
    }
    eligible = groups["positioning"]["passed"] or groups["fedwatch"]["passed"]
    passed_names = [name for name, item in groups.items() if item["passed"] and name != "all"]
    if passed_names:
        verdict = f"可进候选：{'/'.join(passed_names)} 过预注册门禁，需再做 veto 级经济验收"
    elif not groups["positioning"]["coverage_gate_passed"]:
        verdict = "不进 M1：positioning 适用桶内覆盖率 <30%（数据缺口，不得用占位补）"
    elif not groups["positioning"]["better_windows_passed"]:
        verdict = "不进 M1：positioning 4 窗改善不足 3 窗，增量落在噪声带"
    else:
        verdict = "不进 M1：fedwatch 覆盖率或 4 窗改善未过门禁"
    return {
        "eligible_for_m1_candidate": eligible,
        "groups": groups,
        "verdict": verdict,
        "note": (
            "覆盖率口径已于 2026-12-02 显式修订：positioning 按 crypto_l1l2 适用桶计分母；"
            "29 仍为 shadow，本实验不改变生产开关。"
        ),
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
    enrich_dal(rows, builder)
    coverage = compute_coverage(rows)
    ablation = run(rows, fractions, args.label_horizon)
    verdict = build_verdict(coverage, ablation)

    payload = {
        "status": "ok",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": str(path),
        "label_horizon": args.label_horizon,
        "fractions": list(fractions),
        "embargo_days": EMBARGO_DAYS,
        "features": {
            "positioning": list(POSITIONING_FEATURES),
            "fedwatch": list(FEDWATCH_FEATURES),
            "all": list(ALL_FEATURES),
        },
        "gate_definition": {
            "positioning": "crypto_l1l2 适用桶内覆盖率 ≥30% 且 ≥3/4 窗改善",
            "fedwatch": "全样本覆盖率 ≥30% 且 ≥3/4 窗改善",
            "all": "全样本覆盖率 ≥30%（旧口径，仅参考）",
            "revised_at": "2026-12-02",
        },
        "coverage": coverage,
        "ablation": ablation,
        "verdict": verdict,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[dal] rows={coverage['rows']} crypto_rows={coverage['crypto_rows']}")
    for name, item in coverage["groups"].items():
        print(
            f"  {name}: scope={item['scope']} coverage={item['coverage_ratio']:.2%} "
            f"gate={'PASS' if item['coverage_gate_passed'] else 'FAIL'}"
        )
    print(f"  per_feature={coverage['per_feature']}")
    for name, summary in ablation["summary"].items():
        print(
            f"  {name}: better_windows={summary['better_windows']}/{summary['total_windows']} "
            f"mean_delta_improvement={summary['mean_delta_improvement']}"
        )
    print(f"  verdict={verdict['verdict']} out={out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
