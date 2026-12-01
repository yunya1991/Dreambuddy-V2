"""P2 消融：赛道叙事特征对 M1 与 direction_fusion 的增量（SPEC-29 赛道层 D12）。

门禁（预注册，2026-12-01 用户确认）
    * M1：样本外 Brier **相对改善 ≥5%**，且 4 个扩张窗中 ≥3 窗不劣于基线；
    * direction_fusion：叙事分数与 matrix / stat 的最大 |r| **< 0.30**，且增量 Brier > 0；
    * 叙事覆盖率 <5% 或覆盖样本 <100 → ``insufficient_coverage``，**不训练、不造数**。

口径
    * 叙事特征只由样本自身 ``title`` 推导（PIT 安全，不读未来新闻）；
    * 复用 ``exp_29_signal_gain`` 的 4 扩张窗 / embargo / 特征注入与指标；
    * fusion 为正交增益的**研究代理**：0.5·matrix + 0.5·stat 为三路基线（历史样本
      ``llm`` 为空，LLM 路不可用），叙事按固定 0.15 权重叠加，仅用于门禁判定。

用法
    cd 29-事件驱动策略系统
    python3 scripts/experiments/exp_29_sector_narrative_gain.py
    python3 scripts/experiments/exp_29_sector_narrative_gain.py --samples ml_data/event_samples_365d.jsonl

输出
    ``ml_data/experiments/exp_29_sector_narrative_gain.json``（不写模型、不联网）。
"""

from __future__ import annotations

# ruff: noqa: E402 — 先补齐 sys.path
import argparse
import copy
import json
import statistics
import sys
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = BASE_DIR / "scripts"
for path in (str(BASE_DIR), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import event_driven.m1_model as m1  # noqa: E402
import exp_29_signal_gain as base_exp  # noqa: E402
from eval_cross_asset_features import load_rows  # noqa: E402
from event_driven.m1_model import train_m1  # noqa: E402
from event_driven.sector_map import NARRATIVE_RULES, SECTOR_DEFS  # noqa: E402

DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "exp_29_sector_narrative_gain.json"
DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d.jsonl"

MIN_COVERAGE = 0.05
MIN_COVERED_ROWS = 100
MIN_BRIER_GAIN = 0.05
MIN_BETTER_WINDOWS = 3
MAX_ABS_CORR = 0.30
FUSION_NARR_WEIGHT = 0.15

_SECTOR_TAG = {
    "semiconductor.ai_memory": "ai_memory",
    "semiconductor.foundry": "foundry",
    "semiconductor.equipment": "equipment",
    "semiconductor.analog_mcu": "analog_mcu",
    "semiconductor.eda_ip": "eda_ip",
}
RULE_IDS = tuple(rule.rule_id for rule in NARRATIVE_RULES)
SECTOR_IDS = tuple(_SECTOR_TAG.values())
FEATURE_NAMES = (
    ("narr_any",)
    + tuple(f"narr_{sid}_hit" for sid in SECTOR_IDS)
    + tuple(f"narr_{sid}_dir" for sid in SECTOR_IDS)
    + tuple(f"narr_{rid}" for rid in RULE_IDS)
)
GROUPS: dict[str, tuple[str, ...]] = {
    "narr_flag": ("narr_any",) + tuple(f"narr_{sid}_hit" for sid in SECTOR_IDS),
    "narr_dir": tuple(f"narr_{sid}_dir" for sid in SECTOR_IDS),
    "narr_rule": tuple(f"narr_{rid}" for rid in RULE_IDS),
}
GROUPS["narr_all"] = FEATURE_NAMES


def _hit(text: str, upper: str, keyword: str) -> bool:
    return keyword.upper() in upper if keyword.isascii() else keyword in text


def narrative_features(title: str) -> dict[str, float]:
    """标题 → 赛道叙事特征（只依赖标题本身，PIT 安全）。"""
    text = title or ""
    upper = text.upper()
    out: dict[str, float] = dict.fromkeys(FEATURE_NAMES, 0.0)
    for sector_id, definition in SECTOR_DEFS.items():
        tag = _SECTOR_TAG[sector_id]
        product = [kw for kw in definition.keywords if _hit(text, upper, kw)]
        if not product:
            continue
        rules = [
            rule
            for rule in NARRATIVE_RULES
            if sector_id in rule.sectors and any(_hit(text, upper, kw) for kw in rule.keywords)
        ]
        if not rules:
            continue
        out[f"narr_{tag}_hit"] = 1.0
        directions = {rule.direction for rule in rules}
        if len(directions) == 1:
            out[f"narr_{tag}_dir"] = 1.0 if next(iter(directions)) == "long" else -1.0
        for rule in rules:
            out[f"narr_{rule.rule_id}"] = 1.0
        out["narr_any"] = 1.0
    return out


def attach_features(rows: list[dict]) -> list[dict]:
    """把叙事特征并入 ``evidence_features``（不改原始行）。"""
    enriched: list[dict] = []
    for row in rows:
        item = dict(row)
        evidence = dict(item.get("evidence_features") or {})
        evidence.update(narrative_features(str(item.get("title") or "")))
        item["evidence_features"] = evidence
        enriched.append(item)
    return enriched


def coverage(rows: list[dict]) -> tuple[float, int]:
    covered = sum(
        1 for row in rows if (row.get("evidence_features") or {}).get("narr_any", 0.0) >= 1.0
    )
    total = len(rows)
    return (covered / total if total else 0.0), covered


def m1_gate(windows: list[dict], group: str = "narr_all") -> dict:
    """按 4 窗结果判定 M1 消融是否保留叙事特征。"""
    pairs = [
        (
            (window.get("groups", {}).get("base") or {}).get("brier_m1_cal"),
            (window.get("groups", {}).get(group) or {}).get("brier_m1_cal"),
        )
        for window in windows
    ]
    pairs = [
        (b, g)
        for b, g in pairs
        if isinstance(b, (int, float)) and b and isinstance(g, (int, float))
    ]
    if not pairs:
        return {"verdict": "insufficient_sample", "windows": 0}
    relative = [(b - g) / b for b, g in pairs]
    better = sum(1 for b, g in pairs if g <= b)
    mean_gain = statistics.mean(relative)
    accepted = mean_gain >= MIN_BRIER_GAIN and better >= MIN_BETTER_WINDOWS
    return {
        "verdict": "pass" if accepted else "fail",
        "rule": f"mean_brier_gain>={MIN_BRIER_GAIN} 且 better_windows>={MIN_BETTER_WINDOWS}",
        "mean_relative_brier_gain": round(mean_gain, 6),
        "better_windows": better,
        "windows": len(pairs),
        "per_window_gain": [round(value, 6) for value in relative],
    }


def _narrative_score(row: dict) -> float:
    evidence = row.get("evidence_features") or {}
    values = [float(evidence.get(f"narr_{sid}_dir", 0.0)) for sid in SECTOR_IDS]
    values = [value for value in values if value != 0.0]
    return statistics.mean(values) if values else 0.0


def _pearson(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 3 or len(xs) != len(ys):
        return 0.0
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=False))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x <= 0 or var_y <= 0:
        return 0.0
    return cov / (var_x**0.5 * var_y**0.5)


def fusion_gate(rows: list[dict]) -> dict:
    """叙事分数与 matrix/stat 的正交性与增量 Brier（研究代理）。"""
    ratio, covered = coverage(rows)
    payload: dict[str, Any] = {
        "coverage": round(ratio, 4),
        "covered_rows": covered,
        "rule": f"max_abs_r<{MAX_ABS_CORR} 且 incremental_brier>0",
    }
    if ratio < MIN_COVERAGE or covered < MIN_COVERED_ROWS:
        payload["verdict"] = "insufficient_coverage"
        return payload

    narr: list[float] = []
    matrix: list[float] = []
    stat: list[float] = []
    incremental: list[float] = []
    for row in rows:
        score = _narrative_score(row)
        forward = row.get("forward_return_24h")
        if score == 0.0 or not isinstance(forward, (int, float)):
            continue
        matrix_score = float(row.get("matrix_score") or 0.0)
        stat_score = float((row.get("stat") or {}).get("score") or 0.0)
        label = 1.0 if float(forward) > 0 else 0.0
        base_score = max(-1.0, min(1.0, 0.5 * matrix_score + 0.5 * stat_score))
        fused_score = max(
            -1.0, min(1.0, (1.0 - FUSION_NARR_WEIGHT) * base_score + FUSION_NARR_WEIGHT * score)
        )
        p_base = 0.5 * (1.0 + base_score)
        p_fused = 0.5 * (1.0 + fused_score)
        narr.append(score)
        matrix.append(matrix_score)
        stat.append(stat_score)
        incremental.append((p_base - label) ** 2 - (p_fused - label) ** 2)
    if len(narr) < MIN_COVERED_ROWS:
        payload["verdict"] = "insufficient_coverage"
        payload["evaluable_rows"] = len(narr)
        return payload

    corr_matrix = _pearson(narr, matrix)
    corr_stat = _pearson(narr, stat)
    max_abs = max(abs(corr_matrix), abs(corr_stat))
    gain = statistics.mean(incremental)
    payload.update(
        {
            "evaluable_rows": len(narr),
            "corr_with_matrix": round(corr_matrix, 4),
            "corr_with_stat": round(corr_stat, 4),
            "max_abs_corr": round(max_abs, 4),
            "incremental_brier": round(gain, 6),
            "llm_route": "unavailable_in_historical_samples",
            "verdict": "pass" if max_abs < MAX_ABS_CORR and gain > 0 else "fail",
        }
    )
    return payload


def run(rows: list[dict], fractions: list[float], embargo_days: int, label_horizon: str) -> dict:
    ratio, covered = coverage(rows)
    report: dict[str, Any] = {
        "dataset": "xasset",
        "label_horizon": label_horizon,
        "rows": len(rows),
        "coverage": round(ratio, 4),
        "covered_rows": covered,
        "fractions": fractions,
        "feature_names": list(FEATURE_NAMES),
        "fusion_gate": fusion_gate(rows),
    }
    if ratio < MIN_COVERAGE or covered < MIN_COVERED_ROWS:
        report["m1_gate"] = {
            "verdict": "insufficient_coverage",
            "rule": f"coverage>={MIN_COVERAGE} 且 covered_rows>={MIN_COVERED_ROWS}",
        }
        report["verdict"] = {
            "m1": "insufficient_coverage",
            "direction_fusion": report["fusion_gate"]["verdict"],
            "enter_m1": False,
            "enter_direction_fusion": False,
        }
        return report

    cutoffs = base_exp._event_cutoffs(rows, fractions)
    windows: list[dict] = []
    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in rows if (m1._parse_ts(row.get("ts")) or cutoff) <= cutoff]
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "groups": {},
        }
        for name, extra in (("base", ()), ("narr_all", FEATURE_NAMES)):
            base_exp._patch_feature_names(extra)
            try:
                result = train_m1(
                    copy.deepcopy(window_rows),
                    model_dir=None,
                    embargo_days=embargo_days,
                    label_horizon=label_horizon,
                )
            finally:
                base_exp._restore_feature_names()
            entry["groups"][name] = base_exp._metrics(result)
        windows.append(entry)

    gate = m1_gate(windows)
    report["windows"] = windows
    report["m1_gate"] = gate
    report["verdict"] = {
        "m1": gate["verdict"],
        "direction_fusion": report["fusion_gate"]["verdict"],
        "enter_m1": gate["verdict"] == "pass",
        "enter_direction_fusion": report["fusion_gate"]["verdict"] == "pass",
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="赛道叙事特征 M1 / 方向融合消融（D12）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--embargo-days", type=int, default=m1.EMBARGO_DAYS)
    parser.add_argument("--fractions", default=",".join(str(v) for v in base_exp.DEFAULT_FRACTIONS))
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
    report = run(attach_features(rows), fractions, args.embargo_days, "24h")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"[exp] coverage={report['coverage']} rows={report['rows']} "
        f"m1={report['verdict']['m1']} fusion={report['verdict']['direction_fusion']} -> {out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
