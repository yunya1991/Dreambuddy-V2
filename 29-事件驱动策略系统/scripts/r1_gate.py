#!/usr/bin/env python3
"""r1_gate — R1 幅度环定版为「门控」：校准器选择 + **两态** τ 选取（只读）。

预注册规则（先写规则、再跑数；跑完不得为了让门槛好看而改规则）：

    基准样本：``ml_data/experiments/event_samples_1400d_ev_micro.jsonl``
    （22087 行 / 3506 事件），4 窗扩张前缀 55/70/85/100%、事件级 cutoff、
    embargo 5d、标签 ``|forward_return_24h| > p70(train)``（由
    ``m1_model.train_m1`` 内部派生，本脚本不改标签也不改切分）。

    A 校准器定版（同一样本、同一 4 窗切分，只换 ``calibrator_kind``）：
      ① 取 4 窗平均 BSS 更高者；
      ② 若任一窗 BSS < −5%（−0.05）则一票否决该校准器；
      ③ 若两者都过且均值差 < 1pp（0.01），取 ``platt``（参数少、方差低）。

    B **两态**门控 τ（**只在 valid 选，禁止用 test**；2026-12-23 用户裁决）：
      * ``tau_hi`` = 最小的 τ 使 valid 上 ``precision(p ≥ τ → 高波动 |ret| > p70) ≥ 0.60``；
        无解 → 取 valid 最大 F1 的 τ，``degraded += "tau_hi_precision_unmet"``；
      * 两态：``vol_high``（p ≥ tau_hi）/ ``rest``（p < tau_hi）；
      * **``tau_lo`` / ``calm`` 已删**（v1 三态在本样本上必然退化：`p70(train)` 标签下
        全样本低波动占比天然 ≈0.70，规则选出的 ``tau_lo`` 4 窗全部高于 ``tau_hi``，
        calm 区间恒为空）——产物里 ``tau_lo`` 保留字段但恒为 ``null``；
      * 候选 τ 集合 = valid 概率的**去重升序值**（确定性）；并列取更小 τ。

    C 阈值呈现：逐窗 τ 用于评估；``global``（4 窗 τ 的中位数）供生产单值使用。

    **硬边界**：R1 只做波动门控、不产方向（``direction`` 只能来自 R2/R3）。

运行（29 域根目录，只读、不写模型）：

    cd 29-事件驱动策略系统
    python3 -m scripts.r1_gate --out config/r1_gate.json

退出码：0 正常；2 样本缺失/为空；3 四窗训练失败。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from event_driven.m1_model import (
    EMBARGO_DAYS,
    _forward,
    event_level_split,
    train_m1,
)
from event_driven.three_ring import _auc, _bss, _quintile_spearman

DOMAIN_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = DOMAIN_DIR / "ml_data" / "experiments" / "event_samples_1400d_ev_micro.jsonl"
FRACTIONS: tuple[float, ...] = (0.55, 0.70, 0.85, 1.00)
LABEL_HORIZON = "24h"
LABEL_KEYS = ("forward_return_24h", "forward_return")

CALIBRATOR_CANDIDATES: tuple[str, ...] = ("platt", "isotonic")
TAU_HI_PRECISION_MIN = 0.60
BSS_VETO = -0.05
BSS_TIE_PP = 0.01
GATE_MODE = "two_state"
GATE_NOTE = "2026-12-23 用户裁决：接受两态"

RULE: dict[str, Any] = {
    "calibrator": (
        "取 4 窗平均 BSS 更高者；若任一窗 BSS < −5% 则一票否决该校准器；"
        "若两者都过且均值差 <1pp，取 platt（参数少、方差低）"
    ),
    "tau_hi": (
        "最小的 τ 使 valid 上 precision(|ret|>p70) ≥ 0.60；达不到则取 valid 最大 F1 的 τ，"
        '产物 degraded=["tau_hi_precision_unmet"]'
    ),
    "gate_mode": "two_state：vol_high（p ≥ tau_hi）/ rest（p < tau_hi）",
    "tau_lo": "已删除（2026-12-23 用户裁决：接受两态）；字段保留但恒为 null，calm 态不再产出",
    "candidates": "valid 概率去重升序值；并列取更小 τ",
    "tau_data": "τ 只在 valid 选，禁止用 test 选",
    "production": "生产用 global（4 窗 τ 的中位数），评估用逐窗 τ",
    "scope": "R1 只做波动门控、不产方向",
}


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


def code_fingerprint(domain_dir: Path = DOMAIN_DIR) -> dict:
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
    return {"git_head": head, "code_hash": digest.hexdigest()[:32], "files": len(files)}


def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 6) if total else None


def select_taus(
    probabilities: Sequence[float],
    labels: Sequence[int],
    *,
    precision_min: float = TAU_HI_PRECISION_MIN,
) -> dict[str, Any]:
    """在**给定（valid）**概率/标签上选 ``tau_hi``；候选集合 = 概率去重升序值。

    ``labels == 1`` 表示高波动（``|ret| > p70(train)``）。返回 τ、降级标记与
    同一批数据上按该 τ 算出的门控指标（供审计）。**两态**：只有 ``tau_hi``，
    ``tau_lo`` 恒为 ``None``（calm 态已删，2026-12-23 用户裁决）。
    """
    pairs = sorted(
        (float(probability), 1 if int(label) else 0)
        for probability, label in zip(probabilities, labels, strict=False)
    )
    total = len(pairs)
    if not total:
        return {
            "tau_hi": 0.0,
            "tau_lo": None,
            "gate_mode": GATE_MODE,
            "degraded": ["empty_valid"],
            "n_valid": 0,
            "valid": gate_metrics([], [], 0.0),
        }
    total_pos = sum(label for _, label in pairs)
    prefix_pos = [0] * (total + 1)
    for index, (_, label) in enumerate(pairs):
        prefix_pos[index + 1] = prefix_pos[index] + label

    candidates: list[dict[str, Any]] = []
    cursor = 0
    while cursor < total:
        value = pairs[cursor][0]
        end = cursor
        while end + 1 < total and pairs[end + 1][0] == value:
            end += 1
        ge_count = total - cursor
        ge_pos = total_pos - prefix_pos[cursor]
        precision_high = ge_pos / ge_count if ge_count else 0.0
        recall_high = ge_pos / total_pos if total_pos else 0.0
        f1 = (
            2.0 * precision_high * recall_high / (precision_high + recall_high)
            if (precision_high + recall_high) > 0
            else 0.0
        )
        candidates.append(
            {
                "tau": value,
                "precision_high": precision_high,
                "recall_high": recall_high,
                "coverage_high": ge_count / total,
                "f1_high": f1,
            }
        )
        cursor = end + 1

    degraded: list[str] = []
    chosen_high = next(
        (item for item in candidates if item["precision_high"] >= precision_min), None
    )
    if chosen_high is None:
        chosen_high = max(candidates, key=lambda item: (item["f1_high"], -item["tau"]))
        degraded.append("tau_hi_precision_unmet")

    tau_hi = float(chosen_high["tau"])
    return {
        "tau_hi": round(tau_hi, 6),
        "tau_lo": None,
        "gate_mode": GATE_MODE,
        "degraded": degraded,
        "n_valid": total,
        "valid": gate_metrics(list(probabilities), labels, tau_hi),
    }


def gate_metrics(
    probabilities: Sequence[float],
    labels: Sequence[int],
    tau_hi: float,
) -> dict[str, Any]:
    """两态门控指标（labels==1 即高波动 ``|ret| > p70(train)``）。

    ``coverage_high`` = p ≥ tau_hi 占比；``precision_high`` = 该集合里真高波动比例；
    ``recall_high`` = 真高波动被 p ≥ tau_hi 覆盖的比例；
    ``coverage_rest`` = p < tau_hi（``rest`` 态）占比；``precision_rest`` = rest 态里
    真低波动比例。
    """
    total = len(probabilities)
    if not total:
        return {
            "n_test": 0,
            "coverage_high": None,
            "precision_high": None,
            "recall_high": None,
            "coverage_rest": None,
            "precision_rest": None,
        }
    high_hits = high_count = rest_hits = rest_count = positives = 0
    for probability, label in zip(probabilities, labels, strict=False):
        value = float(probability)
        positive = 1 if int(label) else 0
        positives += positive
        if value >= tau_hi:
            high_count += 1
            high_hits += positive
        else:
            rest_count += 1
            rest_hits += 0 if positive else 1
    return {
        "n_test": total,
        "coverage_high": round(high_count / total, 6),
        "precision_high": _rate(high_hits, high_count),
        "recall_high": _rate(high_hits, positives),
        "coverage_rest": round(rest_count / total, 6),
        "precision_rest": _rate(rest_hits, rest_count),
    }


def evaluate_window_gate(
    probabilities_valid: Sequence[float],
    labels_valid: Sequence[int],
    probabilities_test: Sequence[float],
    labels_test: Sequence[int],
) -> dict[str, Any]:
    """先**只在 valid** 选 τ，再在 test 上算指标（test 不参与选 τ）。"""
    taus = select_taus(probabilities_valid, labels_valid)
    return {
        "tau_hi": taus["tau_hi"],
        "tau_lo": taus["tau_lo"],
        "gate_mode": taus["gate_mode"],
        "degraded": taus["degraded"],
        "n_valid": taus["n_valid"],
        "valid": taus["valid"],
        "test": gate_metrics(probabilities_test, labels_test, taus["tau_hi"]),
    }


def select_calibrator(candidates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """按预注册规则（均值 BSS 高者 / 单窗 < −5% 一票否决 / 差 <1pp 取 platt）选校准器。"""
    stats: dict[str, dict[str, Any]] = {}
    for name, payload in candidates.items():
        bss_values = [
            float(window["bss"])
            for window in payload.get("by_window") or []
            if window.get("trained") and window.get("bss") is not None
        ]
        stats[name] = {
            "bss_by_window": bss_values,
            "bss_mean": round(statistics.fmean(bss_values), 6) if bss_values else None,
            "bss_min": round(min(bss_values), 6) if bss_values else None,
            "vetoed": bool(bss_values) and min(bss_values) < BSS_VETO,
            "n_windows": len(bss_values),
        }
    eligible = [
        name for name, item in stats.items() if item["bss_mean"] is not None and not item["vetoed"]
    ]
    degraded: list[str] = []
    if not eligible:
        ranked = [name for name, item in stats.items() if item["bss_mean"] is not None]
        if not ranked:
            return {
                "chosen": None,
                "reason": "no_trained_windows",
                "candidates": stats,
                "degraded": ["no_trained_windows"],
            }
        chosen = max(ranked, key=lambda name: stats[name]["bss_mean"])
        degraded.append("all_calibrators_vetoed")
        reason = "两个校准器均有一窗 BSS < −5%（一票否决），被迫取均值更高者"
    elif len(eligible) == 1:
        chosen = eligible[0]
        reason = f"另一校准器被一票否决（存在 BSS < −5% 的窗），唯一合规者为 {chosen}"
    else:
        ordered = sorted(eligible, key=lambda name: stats[name]["bss_mean"], reverse=True)
        top, second = ordered[0], ordered[1]
        diff = stats[top]["bss_mean"] - stats[second]["bss_mean"]
        if diff < BSS_TIE_PP:
            chosen = "platt" if "platt" in eligible else top
            reason = (
                f"均值差 {diff * 100:.4f}pp < 1pp，按规则取 platt（参数少、方差低）"
                if chosen != top
                else f"均值差 {diff * 100:.4f}pp < 1pp，platt 本就是更高者"
            )
        else:
            chosen = top
            reason = f"4 窗平均 BSS 更高者胜（领先 {second} {diff * 100:.4f}pp）"
    return {"chosen": chosen, "reason": reason, "candidates": stats, "degraded": degraded}


def _run_calibrator(
    rows: list[dict],
    cutoffs: list[tuple[int, float, datetime]],
    *,
    calibrator: str,
    embargo_days: int,
) -> dict[str, Any]:
    by_window: list[dict[str, Any]] = []
    for index, (events, fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in rows if _event_ts_le(row, cutoff)]
        # 与 train_m1 内部同样的行过滤（缺标签行被剔除），保证 split 与 predictions 对齐
        filtered = [
            row for row in window_rows if any(row.get(key) is not None for key in LABEL_KEYS)
        ]
        result = train_m1(
            list(filtered),
            model_dir=None,
            embargo_days=embargo_days,
            label_horizon=LABEL_HORIZON,
            label_mode="mag",
            calibrator_kind=calibrator,
            return_predictions=True,
        )
        if not result.get("trained"):
            by_window.append(
                {
                    "window": index,
                    "fraction": round(float(fraction), 4),
                    "cutoff_ts": cutoff.isoformat(),
                    "trained": False,
                    "reason": result.get("reason"),
                }
            )
            continue
        manifest = result.get("manifest") or {}
        split = event_level_split(filtered, embargo_days=embargo_days)
        predictions = result.get("predictions") or {}
        p_valid = [float(value) for value in predictions.get("valid") or []]
        y_valid = [int(value) for value in predictions.get("labels_valid") or []]
        p_test = [float(value) for value in predictions.get("test") or []]
        y_test = [int(value) for value in predictions.get("labels_test") or []]
        abs_test = [abs(_forward(row, LABEL_HORIZON, "raw")) for row in split["test"]]
        bss, brier, positive_rate = _bss(p_test, y_test)
        gate = evaluate_window_gate(p_valid, y_valid, p_test, y_test)
        by_window.append(
            {
                "window": index,
                "fraction": round(float(fraction), 4),
                "cutoff_ts": cutoff.isoformat(),
                "events": events,
                "rows": len(window_rows),
                "trained": True,
                "threshold": (manifest.get("label_derivation") or {}).get("threshold"),
                "bss": bss,
                "brier": brier,
                "brier_base": round(positive_rate * (1.0 - positive_rate), 6),
                "auc": _auc(p_test, y_test),
                "q_spearman": _quintile_spearman(p_test, abs_test),
                "mean_p": round(statistics.fmean(p_test), 6) if p_test else None,
                "positive_rate": positive_rate,
                "n_test": len(p_test),
                "n_valid": len(p_valid),
                "gate": gate,
                # 仅供本脚本算 global τ 的 test 指标，不落产物
                "_p_test": p_test,
                "_y_test": y_test,
            }
        )
    return {"calibrator": calibrator, "by_window": by_window}


def _event_times(rows: Iterable[dict]) -> dict[str, datetime]:
    times: dict[str, datetime] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if not event_id or moment is None:
            continue
        current = times.get(event_id)
        if current is None or moment < current:
            times[event_id] = moment
    return times


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _event_ts_le(row: dict, cutoff: datetime) -> bool:
    moment = _parse_ts(row.get("ts"))
    return (moment or cutoff) <= cutoff


def build_cutoffs(
    rows: list[dict], fractions: Sequence[float] = FRACTIONS
) -> list[tuple[int, float, datetime]]:
    """4 窗扩张前缀 cutoff（与 scripts/qwen_eval_4window.py 同口径，不自创）。"""
    times = _event_times(rows)
    ordered = sorted(times, key=lambda key: (times[key], key))
    total = len(ordered)
    cutoffs: list[tuple[int, float, datetime]] = []
    for fraction in fractions:
        cutoff_idx = min(total, max(1, int(round(total * fraction))))
        cutoffs.append((cutoff_idx, float(fraction), times[ordered[cutoff_idx - 1]]))
    return cutoffs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R1 幅度环门控定版（只读）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DOMAIN_DIR / "config" / "r1_gate.json"))
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument(
        "--calibrators",
        default=",".join(CALIBRATOR_CANDIDATES),
        help="逗号分隔的校准器候选（默认 platt,isotonic）",
    )
    args = parser.parse_args(argv)

    path = Path(args.samples)
    started = time.time()
    if not path.is_file():
        print(json.dumps({"status": "missing_samples", "samples": str(path)}, ensure_ascii=False))
        return 2
    rows = load_rows(path)
    if not rows:
        print(json.dumps({"status": "empty_samples", "samples": str(path)}, ensure_ascii=False))
        return 2
    rows.sort(key=lambda row: str(row.get("ts") or ""))
    cutoffs = build_cutoffs(rows)
    calibrators = [name.strip() for name in args.calibrators.split(",") if name.strip()]

    runs: dict[str, dict[str, Any]] = {}
    for name in calibrators:
        runs[name] = _run_calibrator(rows, cutoffs, calibrator=name, embargo_days=args.embargo_days)

    selection = select_calibrator(runs)
    chosen = selection["chosen"]
    if chosen is None:
        payload = {
            "schema": "r1_gate.v1",
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "samples": str(path),
            "status": "error",
            "reason": selection["reason"],
            "calibrator_selection": selection,
        }
        _write(Path(args.out), payload)
        print(json.dumps({"status": "error", "reason": selection["reason"]}, ensure_ascii=False))
        return 3

    chosen_run = runs[chosen]
    degraded: list[str] = list(selection.get("degraded") or [])
    trained = [window for window in chosen_run["by_window"] if window.get("trained")]
    for window in trained:
        degraded.extend(
            f"w{window['window']}:{item}" for item in window["gate"].get("degraded") or []
        )
    tau_hi_global = round(statistics.median([window["gate"]["tau_hi"] for window in trained]), 6)

    by_window: list[dict[str, Any]] = []
    for window in trained:
        gate = window["gate"]
        by_window.append(
            {
                "window": window["window"],
                "fraction": window["fraction"],
                "cutoff_ts": window["cutoff_ts"],
                "threshold": window["threshold"],
                "n_valid": window["n_valid"],
                "n_test": window["n_test"],
                "tau_hi": gate["tau_hi"],
                "tau_lo": None,
                "valid": gate["valid"],
                "degraded": gate["degraded"],
                "test": gate["test"],
                "test_at_global": gate_metrics(window["_p_test"], window["_y_test"], tau_hi_global),
            }
        )

    payload = {
        "schema": "r1_gate.v2",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "samples": str(path),
        "samples_rel": _relative(path),
        "rows": len(rows),
        "events": len(_event_times(rows)),
        "label_mode": "mag",
        "label_horizon": LABEL_HORIZON,
        "embargo_days": args.embargo_days,
        "window_fractions": [round(value, 4) for value in FRACTIONS],
        "calibrator": chosen,
        "calibrator_selection": selection,
        "calibrator_comparison": {
            name: {
                "bss_by_window": [
                    window.get("bss") for window in run["by_window"] if window.get("trained")
                ],
                "brier_by_window": [
                    window.get("brier") for window in run["by_window"] if window.get("trained")
                ],
                "auc_by_window": [
                    window.get("auc") for window in run["by_window"] if window.get("trained")
                ],
                "q_spearman_by_window": [
                    window.get("q_spearman") for window in run["by_window"] if window.get("trained")
                ],
                "mean_p_by_window": [
                    window.get("mean_p") for window in run["by_window"] if window.get("trained")
                ],
                "positive_rate_by_window": [
                    window.get("positive_rate")
                    for window in run["by_window"]
                    if window.get("trained")
                ],
                "n_test_by_window": [
                    window.get("n_test") for window in run["by_window"] if window.get("trained")
                ],
            }
            for name, run in runs.items()
        },
        "gate_mode": GATE_MODE,
        "note": GATE_NOTE,
        "tau_hi": tau_hi_global,
        "tau_lo": None,
        "global": {
            "tau_hi": tau_hi_global,
            "tau_lo": None,
            "gate_mode": GATE_MODE,
            "tau_source": "median_of_windows",
            "usage": "生产用 global，评估用逐窗",
        },
        "by_window": by_window,
        "summary": _summary(by_window),
        "rule": RULE,
        "degraded": degraded,
        "code": code_fingerprint(),
        "read_only": True,
        "elapsed_s": round(time.time() - started, 2),
    }
    _write(Path(args.out), payload)
    print(
        json.dumps(
            {
                "out": str(args.out),
                "calibrator": chosen,
                "gate_mode": GATE_MODE,
                "bss_by_window": {
                    name: run["by_window"] and [w.get("bss") for w in run["by_window"]]
                    for name, run in runs.items()
                },
                "tau_hi": tau_hi_global,
                "tau_lo": None,
                "degraded": degraded,
                "elapsed_s": payload["elapsed_s"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if len(trained) == len(FRACTIONS) else 3


def _summary(by_window: list[dict[str, Any]]) -> dict[str, Any]:
    def _mean(key: str, block: str = "test") -> float | None:
        values = [
            float(window[block][key]) for window in by_window if window[block].get(key) is not None
        ]
        return round(statistics.fmean(values), 6) if values else None

    return {
        "coverage_high_mean": _mean("coverage_high"),
        "precision_high_mean": _mean("precision_high"),
        "recall_high_mean": _mean("recall_high"),
        "coverage_rest_mean": _mean("coverage_rest"),
        "precision_rest_mean": _mean("precision_rest"),
        "windows": len(by_window),
    }


def _relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(DOMAIN_DIR))
    except ValueError:
        return str(path)


def _write(target: Path, payload: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)


if __name__ == "__main__":
    raise SystemExit(main())
