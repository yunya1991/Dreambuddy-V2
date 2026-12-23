#!/usr/bin/env python3
"""qwen_eval_meta — P0-2 两段式元标记（成本感知）4 窗口经济口径评估（只读）。

口径（SPEC-29-M1 预测目标与特征重构 §3.2）：
    * 标签 ``meta = 1{sign(matrix_score)·forward_return − close_cost > 0}``，
      由 ``m1_model._derive_labels`` 现算，正例率 ≈ 48.8%（两类近平衡）；
    * 主信号给方向（不由模型预测），模型只学「这次出手是否净赚」；
    * τ 在 **valid** 上按净期望最大化且覆盖率 ≥ ``--coverage-min`` 选取，
      **test 只做一次性门禁**（禁止用 test 反复选型）。

为什么放在 29 域：必须跑沙箱 worktree 自己的 ``event_driven``（含 P0-2 补丁）。

    cd <sandbox>/29-事件驱动策略系统
    PYTHONPATH=$PWD python3 -m scripts.qwen_eval_meta \
        --samples /abs/event_samples_1400d_ev_micro.jsonl --out /abs/p02_meta.json

退出码：0 正常；2 样本缺失/为空；3 四窗口全部训练失败。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from event_driven.m1_model import (  # noqa: F401 — 由 29 域 PYTHONPATH 提供
    EMBARGO_DAYS,
    FEATURE_NAMES,
    _parse_ts,
    event_level_split,
    train_m1,
)

DOMAIN_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = DOMAIN_DIR / "ml_data" / "experiments" / "event_samples_1400d_ev_micro.jsonl"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)

# 用户已认可的门槛（仅本评估器自检用；写判据锁须人工 commit，Agent 不得自评）
GATE = {
    "net_win_rate_min": 0.52,
    "coverage_min": 0.20,
    "baseline_net_win_rate": 0.4883,  # 全出手基线（1400d 实测，扣 close_cost）
    "quintile_spearman_min": 0.80,
    "min_windows": 3,
}
MAG_GATE = {
    "bss_min": 0.15,
    "quintile_spearman_min": 0.80,
    "min_windows": 3,
}


def load_rows(path: Path, horizon: str = "24h") -> list[dict]:
    """读样本；只保留有前瞻收益的行（与 train_m1 的过滤口径一致，保证对齐）。"""
    key = f"forward_return_{horizon}"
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
            if isinstance(item, dict) and item.get(key) is not None:
                rows.append(item)
    return rows


def code_fingerprint(domain_dir: Path) -> dict:
    digest = hashlib.sha256()
    files = sorted((domain_dir / "event_driven").glob("*.py"))
    for path in files:
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    head = ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(domain_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        head = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        head = ""
    return {
        "head": head,
        "code_hash": digest.hexdigest()[:32],
        "files": len(files),
        "feature_count": len(FEATURE_NAMES),
    }


def _net_pnl(row: dict, horizon: str = "24h") -> float:
    """主信号方向的扣成本净收益（比例）。方向 = sign(matrix_score)。"""
    score = row.get("matrix_score")
    score = float(score) if isinstance(score, (int, float)) else 0.0
    direction = 1.0 if score >= 0.0 else -1.0
    raw = row.get(f"forward_return_{horizon}")
    if raw is None:
        raw = row.get("forward_return")
    raw = float(raw) if isinstance(raw, (int, float)) else 0.0
    cost = row.get("close_cost")
    cost = float(cost) if isinstance(cost, (int, float)) else 0.0
    return direction * raw - cost


def _abs_return(row: dict, horizon: str = "24h") -> float:
    raw = row.get(f"forward_return_{horizon}")
    if raw is None:
        raw = row.get("forward_return")
    return abs(float(raw)) if isinstance(raw, (int, float)) else 0.0


def _economics(pnls: list[float], selected: list[int]) -> dict:
    if not selected:
        return {"n": 0, "coverage": 0.0, "net_win_rate": None, "mean_net_bp": None}
    picked = [pnls[index] for index in selected]
    return {
        "n": len(picked),
        "coverage": round(len(picked) / len(pnls), 6),
        "net_win_rate": round(sum(1 for value in picked if value > 0) / len(picked), 6),
        "mean_net_bp": round(statistics.fmean(picked) * 1e4, 4),
    }


def _rank(values: list[float]) -> list[float]:
    """平均秩（处理并列），用于无 scipy 的 Spearman。"""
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


def _pearson(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return num / (dx * dy) if dx > 0 and dy > 0 else 0.0


def spearman(xs: list[float], ys: list[float]) -> float:
    return round(_pearson(_rank(xs), _rank(ys)), 6)


def select_tau(
    probs: list[float],
    pnls: list[float],
    *,
    coverage_min: float,
) -> dict:
    """valid 上选出「净期望最大且覆盖率 ≥ coverage_min」的阈值规则。

    用前缀和精确遍历所有「p ≥ τ」规则（等价于按概率降序取前 k 个），
    避免绝对 τ 网格与校准后概率尺度不匹配（实测校准输出多集中在 0.45–0.55，
    固定 [0.50, 0.90] 网格会选不出任何规则）。覆盖率约束不变。
    """
    pairs = sorted(zip(probs, pnls, strict=False), key=lambda item: -item[0])
    total = len(pairs)
    if total == 0:
        return {"tau": 0.5, "policy": "no_candidate", "coverage": 0.0, "net_win_rate": None}
    min_k = max(1, int(math.ceil(coverage_min * total)))
    cumulative = 0.0
    best: tuple[float, int, float] | None = None  # (mean_pnl, k, tau)
    for k in range(1, total + 1):
        cumulative += pairs[k - 1][1]
        if k < min_k:
            continue
        mean = cumulative / k
        if best is None or mean > best[0]:
            best = (mean, k, pairs[k - 1][0])
    if best is None:
        return {"tau": 0.5, "policy": "coverage_unreachable", "coverage": 0.0, "net_win_rate": None}
    tau = float(best[2])
    selected = [index for index, probability in enumerate(probs) if probability >= tau]
    stats = _economics(pnls, selected)
    return {**stats, "tau": round(tau, 6), "policy": "net_expectancy_on_valid_at_coverage_floor"}


def _quintiles(probs: list[float], values: list[float], *, agg: str = "mean") -> dict:
    if len(probs) < 10:
        return {"buckets": [], "spearman": None}
    order = sorted(range(len(probs)), key=lambda index: probs[index])
    size = len(order) / 5.0
    buckets: list[float] = []
    for bucket in range(5):
        start = int(round(bucket * size))
        end = int(round((bucket + 1) * size))
        chunk = order[start:end]
        if not chunk:
            continue
        picked = [values[k] for k in chunk]
        buckets.append(statistics.median(picked) if agg == "median" else statistics.fmean(picked))
    if len(buckets) < 2:
        return {"buckets": [round(value, 6) for value in buckets], "spearman": None}
    return {
        "buckets": [round(value, 6) for value in buckets],
        "spearman": spearman([float(i) for i in range(len(buckets))], buckets),
    }


def evaluate(
    rows: list[dict],
    *,
    fractions: tuple[float, ...],
    embargo_days: int,
    horizon: str,
    label_mode: str,
    calibrator: str,
    calibrator_shrink: float,
    coverage_min: float,
) -> dict:
    event_ts: dict[str, datetime] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if not event_id or moment is None:
            continue
        current = event_ts.get(event_id)
        if current is None or moment < current:
            event_ts[event_id] = moment
    ordered = sorted(event_ts, key=lambda key: (event_ts[key], key))
    total = len(ordered)

    windows: list[dict] = []
    for index, fraction in enumerate(fractions, start=1):
        cutoff_idx = min(total, max(1, int(round(total * fraction))))
        cutoff = event_ts[ordered[cutoff_idx - 1]]
        window_rows = [row for row in rows if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        result = train_m1(
            copy.deepcopy(window_rows),
            model_dir=None,
            embargo_days=embargo_days,
            label_horizon=horizon,
            label_mode=label_mode,
            calibrator_kind=calibrator,
            calibrator_shrink=calibrator_shrink,
            return_predictions=True,
        )
        manifest = result.get("manifest") or {}
        split = event_level_split(window_rows, embargo_days=embargo_days)
        valid_rows, test_rows = split["valid"], split["test"]
        window = {
            "window": index,
            "fraction": round(float(fraction), 4),
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "n_valid": len(valid_rows),
            "n_test": len(test_rows),
            "trained": bool(result.get("trained")),
            "reason": result.get("reason"),
            "label_derivation": manifest.get("label_derivation"),
        }
        predictions = result.get("predictions") or {}
        probs_valid = list(predictions.get("valid") or [])
        probs_test = list(predictions.get("test") or [])
        if (
            not window["trained"]
            or len(probs_valid) != len(valid_rows)
            or len(probs_test) != len(test_rows)
        ):
            window["error"] = "prediction_alignment_mismatch"
            windows.append(window)
            continue

        labels_test = [int(label) for label in (predictions.get("labels_test") or [])]
        window["brier_cal"] = (
            round(
                statistics.fmean(
                    [
                        (probability - label) ** 2
                        for probability, label in zip(probs_test, labels_test, strict=False)
                    ]
                ),
                6,
            )
            if probs_test
            else None
        )
        if label_mode == "meta":
            pnls_valid = [_net_pnl(row, horizon) for row in valid_rows]
            pnls_test = [_net_pnl(row, horizon) for row in test_rows]
            chosen = select_tau(probs_valid, pnls_valid, coverage_min=coverage_min)
            tau = float(chosen["tau"])
            selected_test = [k for k, probability in enumerate(probs_test) if probability >= tau]
            window["tau_selection"] = chosen
            window["baseline_all_action"] = _economics(pnls_test, list(range(len(pnls_test))))
            window["gated_test"] = _economics(pnls_test, selected_test)
            window["quintile"] = _quintiles(probs_test, [value * 1e4 for value in pnls_test])
        else:
            # 幅度标签：BSS（同标签内自比）+ 概率五分位 |ret| 中位数的单调性。
            base_rate = statistics.fmean(labels_test) if labels_test else 0.0
            brier_base = base_rate * (1.0 - base_rate)
            abs_returns = [_abs_return(row, horizon) for row in test_rows]
            window["magnitude"] = {
                "brier_cal": window["brier_cal"],
                "brier_base": round(brier_base, 6),
                "bss": (
                    round(1.0 - window["brier_cal"] / brier_base, 6)
                    if brier_base > 0 and window["brier_cal"] is not None
                    else None
                ),
                "accuracy_at_0_5": round(
                    sum(
                        1
                        for probability, label in zip(probs_test, labels_test, strict=False)
                        if (probability >= 0.5) == (label == 1)
                    )
                    / len(labels_test),
                    6,
                ),
                "test_positive_rate": round(base_rate, 6),
                "quintile_median_abs_bp": _quintiles(
                    probs_test, [value * 1e4 for value in abs_returns], agg="median"
                ),
            }
        windows.append(window)

    trained = [
        window
        for window in windows
        if window.get("trained") and ("gated_test" in window or "magnitude" in window)
    ]
    return {
        "status": (
            "ok" if len(trained) == len(windows) else ("insufficient" if trained else "error")
        ),
        "n_windows": len(windows),
        "n_trained_windows": len(trained),
        "windows": windows,
        "gate": _gate_verdict(trained, label_mode),
    }


def _gate_verdict(windows: list[dict], label_mode: str = "meta") -> dict:
    """按用户认可门槛逐项判 4 窗口（test 一次性，不参与选型）。"""

    def count(predicate) -> int:
        return sum(1 for window in windows if predicate(window))

    if label_mode == "mag":
        checks = {
            "bss": count(lambda w: (w["magnitude"].get("bss") or -1.0) >= MAG_GATE["bss_min"]),
            "quintile_spearman": count(
                lambda w: (w["magnitude"]["quintile_median_abs_bp"].get("spearman") or -1.0)
                >= MAG_GATE["quintile_spearman_min"]
            ),
        }
        thresholds = MAG_GATE
    else:
        checks = {
            "net_win_rate": count(
                lambda w: (w["gated_test"].get("net_win_rate") or 0.0) >= GATE["net_win_rate_min"]
            ),
            "coverage": count(
                lambda w: (w["gated_test"].get("coverage") or 0.0) >= GATE["coverage_min"]
            ),
            "beat_all_action": count(
                lambda w: (w["gated_test"].get("net_win_rate") or 0.0)
                > (w["baseline_all_action"].get("net_win_rate") or 0.0)
            ),
            "quintile_spearman": count(
                lambda w: (w["quintile"].get("spearman") or -1.0) >= GATE["quintile_spearman_min"]
            ),
        }
        thresholds = GATE
    passed = {name: value >= thresholds["min_windows"] for name, value in checks.items()}
    return {
        "thresholds": thresholds,
        "windows_passed": checks,
        "passed": passed,
        "verdict": "pass_candidate_human_review" if all(passed.values()) else "reject",
        "n_windows_evaluated": len(windows),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P0-2/P0-3 派生标签 4 窗评估（只读）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--domain-dir", default=str(DOMAIN_DIR))
    parser.add_argument("--out", default="")
    parser.add_argument("--horizon", default="24h", choices=["24h"])
    parser.add_argument("--label-mode", default="meta", choices=["meta", "mag"])
    parser.add_argument(
        "--calibrator", default="platt", choices=["isotonic", "platt", "shrink", "none"]
    )
    parser.add_argument("--calibrator-shrink", type=float, default=0.7)
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--coverage-min", type=float, default=GATE["coverage_min"])
    parser.add_argument("--fractions", default=",".join(str(value) for value in DEFAULT_FRACTIONS))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    started = time.time()
    base = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": str(path),
        "label_mode": args.label_mode,
        "label_horizon": args.horizon,
        "calibrator": args.calibrator,
        "embargo_days": args.embargo_days,
        "coverage_min": args.coverage_min,
        "fractions": [float(v) for v in args.fractions.split(",") if v.strip()],
    }
    if not path.is_file():
        _emit({**base, "status": "missing_samples", "elapsed_s": 0.0}, args.out)
        return 2
    rows = load_rows(path, args.horizon)
    if not rows:
        _emit({**base, "status": "missing_samples", "rows": 0, "elapsed_s": 0.0}, args.out)
        return 2
    rows.sort(key=lambda row: str(row.get("ts") or ""))

    payload = {
        **base,
        "rows": len(rows),
        "events": len({str(row.get("event_id") or "") for row in rows if row.get("event_id")}),
        "fingerprint": code_fingerprint(Path(args.domain_dir)),
        **evaluate(
            rows,
            fractions=tuple(base["fractions"]),
            embargo_days=args.embargo_days,
            horizon=args.horizon,
            label_mode=args.label_mode,
            calibrator=args.calibrator,
            calibrator_shrink=args.calibrator_shrink,
            coverage_min=args.coverage_min,
        ),
    }
    payload["elapsed_s"] = round(time.time() - started, 2)
    _emit(payload, args.out)
    return 0 if payload["n_trained_windows"] else 3


def _emit(payload: dict, out: str) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if out:
        target = Path(out)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
    print(
        json.dumps(
            {
                "status": payload.get("status"),
                "n_trained_windows": payload.get("n_trained_windows"),
                "gate": payload.get("gate"),
                "elapsed_s": payload.get("elapsed_s"),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
