#!/usr/bin/env python3
"""r3_state_gate — R3 形态 v2 评估：条件校准 + 分档阈值（**只读**，不写模型、不改门控）。

SPEC §7.2 的执行入口。逐窗复用 `three_ring._window_slices` 的四窗扩张前缀切分与
`m1_model.train_m1`（`label_mode="mag"`、`calibrator_kind="platt"`）——**R1 模型、标签、
切分、校准器一概不动**；只在其概率上做「support 分档 → 档内 platt → 档内 τ」。

    cd 29-事件驱动策略系统
    python3 -m scripts.r3_state_gate \
        --samples ml_data/experiments/event_samples_1400d_ev_micro.jsonl \
        --supports ml_data/aux_supports_1400d_ev_micro.jsonl \
        --out config/r3_state_gate.json

产物：`config/r3_state_gate.json`（`schema=r3_state_gate.v1`，含 `design` / `states` /
`by_window` / `verdict` / `degraded` / `created_at`）+ `runtime/runs/r3_state_gate_<ts>.json`
（同内容 + 逐窗明细与「test 未参与拟合」的隔离证据）。旧 run 产物**不覆盖**（文件名带 ts）。

退出码：0 正常；2 样本缺失/为空；3 四窗未能全部训练。
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from event_driven.aux_context import AUX_DIMS
from event_driven.m1_model import EMBARGO_DAYS, event_level_split, train_m1
from event_driven.r3_state_gate import (
    DESIGN,
    MIN_STATE_VALID_ROWS,
    STATES,
    apply_state_calibration,
    build_states,
    composite_support,
    evaluate_vs_baseline,
    fit_state_calibrators,
    select_state_thresholds,
    state_gate_metrics,
)
from event_driven.three_ring import (
    _abs_forward,
    _auc,
    _bar_bucket,
    _bss,
    _index_supports,
    _quintile_spearman,
    _window_fractions,
    _window_slices,
)
from scripts.r1_gate import code_fingerprint, gate_metrics, load_rows, select_taus

DOMAIN_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = DOMAIN_DIR / "ml_data" / "experiments" / "event_samples_1400d_ev_micro.jsonl"
DEFAULT_SUPPORTS = DOMAIN_DIR / "ml_data" / "aux_supports_1400d_ev_micro.jsonl"
DEFAULT_OUT = DOMAIN_DIR / "config" / "r3_state_gate.json"
R1_GATE_CONFIG = DOMAIN_DIR / "config" / "r1_gate.json"
RUN_DIR = DOMAIN_DIR / "runtime" / "runs"
FRACTIONS = _window_fractions(4)
LABEL_HORIZON = "24h"
LABEL_KEYS = ("forward_return_24h", "forward_return")
WINDOWS = 4


def _composite_of(row: Mapping[str, Any], support_index: tuple[dict, dict]) -> float | None:
    """该行的 ``composite_support``；四维全不可用（或整行缺 support）→ ``None``。"""
    by_key, by_event = support_index
    event_id = str(row.get("event_id") or "")
    support = by_key.get((event_id, _bar_bucket(row))) or by_event.get(event_id)
    if support is None:
        return None
    dims: dict[str, float | None] = {}
    for dim in AUX_DIMS:
        available = int(support.get(f"mask_{dim}") or 0) == 0
        value = support.get(f"support_{dim}")
        dims[dim] = float(value) if (available and value is not None) else None
    return composite_support(dims)


def _support_stats(composite: Sequence[float | None]) -> dict[str, Any]:
    values = [float(value) for value in composite if value is not None]
    unknown = len(composite) - len(values)
    return {
        "rows": len(composite),
        "unknown_rows": unknown,
        "unknown_rate": round(unknown / len(composite), 6) if composite else None,
        "mean": round(statistics.fmean(values), 6) if values else None,
        "min": round(min(values), 6) if values else None,
        "max": round(max(values), 6) if values else None,
    }


def _r1_global_tau(config_path: Path) -> tuple[float | None, str]:
    """生产口径的 R1 global τ：优先读 `config/r1_gate.json`（0.4559），缺失则回退中位数。"""
    if not config_path.is_file():
        return None, "median_of_windows(r1_gate.json_missing)"
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except ValueError:
        return None, "median_of_windows(r1_gate.json_unreadable)"
    value = (payload.get("global") or {}).get("tau_hi")
    if value is None:
        return None, "median_of_windows(global_tau_missing)"
    return float(value), "config/r1_gate.json:global.tau_hi"


def _state_block(
    states_info: Mapping[str, Any],
    calibrators: Mapping[str, Any],
    thresholds: Mapping[str, Any],
    metrics: Mapping[str, Any],
    *,
    n_train: int,
    n_valid: int,
) -> dict[str, Any]:
    """`states` 产物块：切点 / 每 state 的 valid 行数 / platt 参数 / τ / 逐档 test 明细。"""
    state_of = list(states_info["state_of"])
    state_valid = state_of[n_train : n_train + n_valid]
    state_test = state_of[n_train + n_valid :]
    by_state: dict[str, Any] = {}
    per_state_metrics = metrics.get("by_state") or {}
    for state in STATES:
        block = (calibrators.get("states") or {}).get(state) or {}
        tau_block = (thresholds.get("by_state") or {}).get(state) or {}
        by_state[state] = {
            "valid_rows": block.get("valid_rows"),
            "test_rows": sum(1 for value in state_test if value == state),
            "platt": block.get("platt"),
            "tau": tau_block.get("tau"),
            "fallback": block.get("fallback"),
            "degraded": list(block.get("degraded") or []),
            "test": per_state_metrics.get(state),
        }
    unknown_valid = sum(1 for value in state_valid if value == "unknown")
    unknown_test = sum(1 for value in state_test if value == "unknown")
    global_calibrator = calibrators.get("global") or {}
    return {
        "cutpoints": states_info.get("cutpoints"),
        "n_fit_values": states_info.get("n_fit_values"),
        "n_fit_unknown": states_info.get("n_fit_unknown"),
        "counts_fit": states_info.get("counts_fit"),
        "global": {
            "platt": {
                "kind": global_calibrator.get("kind"),
                "coef": global_calibrator.get("coef"),
                "intercept": global_calibrator.get("intercept"),
            },
            "valid_rows": global_calibrator.get("valid_rows"),
            "tau": (thresholds.get("global") or {}).get("tau"),
        },
        "unknown": {
            "valid_rows": unknown_valid,
            "test_rows": unknown_test,
            "platt": "global",
            "tau": "global",
        },
        "by_state": by_state,
    }


def _run_window(
    window: Mapping[str, Any],
    *,
    support_index: tuple[dict, dict],
    embargo_days: int,
    min_state_valid_rows: int = MIN_STATE_VALID_ROWS,
) -> dict[str, Any]:
    """单窗：R1 训练/预测（不动模型）→ 分档 → 档内校准 → 档内 τ → test 指标。"""
    cutoff = window["cutoff"]
    window_rows = list(window["rows"])
    filtered = [row for row in window_rows if any(row.get(key) is not None for key in LABEL_KEYS)]
    result = train_m1(
        list(filtered),
        model_dir=None,
        embargo_days=embargo_days,
        label_horizon=LABEL_HORIZON,
        label_mode="mag",
        calibrator_kind="platt",
        return_predictions=True,
    )
    base = {
        "window": window["window"],
        "fraction": window["fraction"],
        "cutoff_ts": cutoff.isoformat(),
        "trained": bool(result.get("trained")),
        "reason": result.get("reason"),
    }
    if not result.get("trained"):
        return base

    split = event_level_split(filtered, embargo_days=embargo_days)
    predictions = result.get("predictions") or {}
    p_valid = [float(value) for value in predictions.get("valid") or []]
    y_valid = [int(value) for value in predictions.get("labels_valid") or []]
    p_test = [float(value) for value in predictions.get("test") or []]
    y_test = [int(value) for value in predictions.get("labels_test") or []]

    composite_train = [_composite_of(row, support_index) for row in split["train"]]
    composite_valid = [_composite_of(row, support_index) for row in split["valid"]]
    composite_test = [_composite_of(row, support_index) for row in split["test"]]
    n_train, n_valid = len(composite_train), len(composite_valid)
    aligned = len(p_valid) == n_valid and len(p_test) == len(composite_test)
    if not aligned:
        return {
            **base,
            "trained": False,
            "reason": "prediction_split_misaligned",
            "n_pred_valid": len(p_valid),
            "n_split_valid": n_valid,
            "n_pred_test": len(p_test),
            "n_split_test": len(composite_test),
        }

    composite_all = composite_train + composite_valid + composite_test
    fit_mask = [True] * (n_train + n_valid) + [False] * len(composite_test)
    states_info = build_states(composite_all, fit_mask)
    state_of = list(states_info["state_of"])
    state_valid = state_of[n_train : n_train + n_valid]
    state_test = state_of[n_train + n_valid :]

    calibrators = fit_state_calibrators(
        p_valid, y_valid, state_valid, min_rows=min_state_valid_rows
    )
    p_state_valid = apply_state_calibration(p_valid, state_valid, calibrators)
    p_state_test = apply_state_calibration(p_test, state_test, calibrators)
    thresholds = select_state_thresholds(
        p_state_valid,
        y_valid,
        state_valid,
        fallback_states=calibrators.get("fallback_states") or (),
    )

    v2_metrics = state_gate_metrics(p_state_test, y_test, state_test, thresholds)
    v2_bss, v2_brier, _ = _bss(p_state_test, y_test)
    abs_test = [_abs_forward(row) for row in split["test"]]
    abs_pairs = [
        (probability, value)
        for probability, value in zip(p_state_test, abs_test, strict=False)
        if value is not None
    ]
    v2 = {
        "bss": v2_bss,
        "brier": v2_brier,
        "auc": _auc(p_state_test, y_test),
        "q_spearman": (
            _quintile_spearman([pair[0] for pair in abs_pairs], [pair[1] for pair in abs_pairs])
            if abs_pairs
            else None
        ),
        "coverage_high": v2_metrics["coverage_high"],
        "precision_high": v2_metrics["precision_high"],
        "recall_high": v2_metrics["recall_high"],
        "coverage_rest": v2_metrics["coverage_rest"],
        "precision_rest": v2_metrics["precision_rest"],
        "n": v2_metrics["n"],
        "by_state": v2_metrics["by_state"],
    }

    # ---- 基线：R1 单阈值门控，同一批 test 行、同一 platt 概率（p_mag = p_test）
    r1_window = select_taus(p_valid, y_valid)
    r1_bss, r1_brier, r1_positive_rate = _bss(p_test, y_test)
    baseline_window_tau = {
        "tau": r1_window["tau_hi"],
        "tau_lo": None,
        "gate_mode": r1_window["gate_mode"],
        "degraded": list(r1_window["degraded"]),
        "valid_rows": r1_window["n_valid"],
        "bss": r1_bss,
        "brier": r1_brier,
        "positive_rate": r1_positive_rate,
        "valid": r1_window["valid"],
        "test": gate_metrics(p_test, y_test, r1_window["tau_hi"]),
    }

    # ---- 隔离证据：切点/τ 与 test 无关
    states_no_test = build_states(composite_all[: n_train + n_valid], fit_mask[: n_train + n_valid])
    thresholds_again = select_state_thresholds(
        p_state_valid,
        y_valid,
        state_valid,
        fallback_states=calibrators.get("fallback_states") or (),
    )
    isolation = {
        "cutpoints_recomputed_without_test": states_no_test["cutpoints"]
        == states_info["cutpoints"],
        "thresholds_recomputed_from_valid_only": _same_thresholds(thresholds, thresholds_again),
        "cutpoint_source": "train+valid_only",
        "tau_source": "valid_only",
        "n_fit_rows": n_train + n_valid,
        "n_test_rows_excluded_from_fit": len(composite_test),
        "fit_mask_true_on_test": sum(1 for flag in fit_mask[n_train + n_valid :] if flag),
        "test_distribution": _support_stats(composite_test),
        "fit_distribution": _support_stats(composite_all[: n_train + n_valid]),
    }

    return {
        **base,
        "events": window.get("events"),
        "rows": len(window_rows),
        "threshold": (result.get("manifest") or {}).get("label_derivation", {}).get("threshold"),
        "n_train": n_train,
        "n_valid": n_valid,
        "n_test": len(p_test),
        "positive_rate_test": r1_positive_rate,
        "composite_stats": {
            "train": _support_stats(composite_train),
            "valid": _support_stats(composite_valid),
            "test": _support_stats(composite_test),
        },
        "states": _state_block(
            states_info, calibrators, thresholds, v2_metrics, n_train=n_train, n_valid=n_valid
        ),
        "calibrators": calibrators,
        "thresholds": thresholds,
        "v2": v2,
        "baselines": {
            "window_tau": baseline_window_tau,
            "global_tau": None,  # 全部窗算完后回填
        },
        "isolation": isolation,
        "degraded": (
            [f"states:{item}" for item in states_info.get("degraded") or []]
            + [f"calibrators:{item}" for item in calibrators.get("degraded") or []]
            + [f"thresholds:{item}" for item in thresholds.get("degraded") or []]
            + [f"r1_tau:{item}" for item in r1_window.get("degraded") or []]
        ),
        "_p_test": p_test,
        "_y_test": y_test,
    }


def _same_thresholds(first: Mapping[str, Any], second: Mapping[str, Any]) -> bool:
    def _norm(payload: Mapping[str, Any]) -> dict:
        out = {"global": (payload.get("global") or {}).get("tau")}
        for state in STATES:
            out[state] = ((payload.get("by_state") or {}).get(state) or {}).get("tau")
        return out

    return _norm(first) == _norm(second)


def _window_compare_row(window: Mapping[str, Any]) -> dict[str, Any]:
    """判据函数的入参行：v2 与两版基线（global τ / 逐窗 τ）。"""
    global_block = window["baselines"]["global_tau"] or {}
    window_block = window["baselines"]["window_tau"] or {}
    return {
        "window": window["window"],
        "v2": {
            "bss": window["v2"]["bss"],
            "precision_high": window["v2"]["precision_high"],
            "coverage_high": window["v2"]["coverage_high"],
        },
        "baselines": {
            "global_tau": {
                "tau": global_block.get("tau"),
                "bss": global_block.get("bss"),
                "precision_high": (global_block.get("test") or {}).get("precision_high"),
                "coverage_high": (global_block.get("test") or {}).get("coverage_high"),
            },
            "window_tau": {
                "tau": window_block.get("tau"),
                "bss": window_block.get("bss"),
                "precision_high": (window_block.get("test") or {}).get("precision_high"),
                "coverage_high": (window_block.get("test") or {}).get("coverage_high"),
            },
        },
    }


def _aggregate_states(trained: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """跨窗汇总：切点范围、每 state 的 valid 行数均值、τ 均值、回退窗数。"""
    aggregate: dict[str, Any] = {"by_state": {}}
    cutpoints = [
        window["states"]["cutpoints"] for window in trained if window["states"]["cutpoints"]
    ]
    aggregate["cutpoints"] = {
        "q33": [item["q33"] for item in cutpoints],
        "q67": [item["q67"] for item in cutpoints],
        "q33_mean": (
            round(statistics.fmean([item["q33"] for item in cutpoints]), 6) if cutpoints else None
        ),
        "q67_mean": (
            round(statistics.fmean([item["q67"] for item in cutpoints]), 6) if cutpoints else None
        ),
    }
    for state in STATES:
        rows = [window["states"]["by_state"][state] for window in trained]
        valid_rows = [item["valid_rows"] for item in rows if item["valid_rows"] is not None]
        taus = [item["tau"] for item in rows if item["tau"] is not None]
        aggregate["by_state"][state] = {
            "valid_rows_by_window": valid_rows,
            "valid_rows_mean": round(statistics.fmean(valid_rows), 2) if valid_rows else None,
            "tau_by_window": taus,
            "tau_mean": round(statistics.fmean(taus), 6) if taus else None,
            "platt_by_window": [item["platt"] for item in rows],
            "fallback_windows": [
                window["window"]
                for window, item in zip(trained, rows, strict=False)
                if item["fallback"]
            ],
        }
    unknown_valid = [window["states"]["unknown"]["valid_rows"] for window in trained]
    aggregate["unknown"] = {
        "valid_rows_by_window": unknown_valid,
        "uses": "global platt + global tau（不单独分档）",
    }
    return aggregate


def _summary(by_window: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    def _mean(values: Sequence[Any]) -> float | None:
        picked = [float(value) for value in values if value is not None]
        return round(statistics.fmean(picked), 6) if picked else None

    return {
        "v2": {
            "bss": _mean([window["v2"]["bss"] for window in by_window]),
            "precision_high": _mean([window["v2"]["precision_high"] for window in by_window]),
            "coverage_high": _mean([window["v2"]["coverage_high"] for window in by_window]),
            "recall_high": _mean([window["v2"]["recall_high"] for window in by_window]),
        },
        "baseline_global_tau": {
            "bss": _mean([window["baselines"]["global_tau"]["bss"] for window in by_window]),
            "precision_high": _mean(
                [
                    (window["baselines"]["global_tau"]["test"] or {}).get("precision_high")
                    for window in by_window
                ]
            ),
            "coverage_high": _mean(
                [
                    (window["baselines"]["global_tau"]["test"] or {}).get("coverage_high")
                    for window in by_window
                ]
            ),
        },
        "baseline_window_tau": {
            "bss": _mean([window["baselines"]["window_tau"]["bss"] for window in by_window]),
            "precision_high": _mean(
                [
                    (window["baselines"]["window_tau"]["test"] or {}).get("precision_high")
                    for window in by_window
                ]
            ),
            "coverage_high": _mean(
                [
                    (window["baselines"]["window_tau"]["test"] or {}).get("coverage_high")
                    for window in by_window
                ]
            ),
        },
        "windows": len(by_window),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R3 形态 v2（条件校准 + 分档阈值）评估，只读")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--supports", default=str(DEFAULT_SUPPORTS))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--run-dir", default=str(RUN_DIR))
    parser.add_argument("--r1-gate", default=str(R1_GATE_CONFIG))
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--min-state-valid-rows", type=int, default=MIN_STATE_VALID_ROWS)
    args = parser.parse_args(argv)

    started = time.time()
    samples_path = Path(args.samples)
    supports_path = Path(args.supports)
    for path in (samples_path, supports_path):
        if not path.is_file():
            print(json.dumps({"status": "missing_input", "path": str(path)}, ensure_ascii=False))
            return 2
    rows = load_rows(samples_path)
    supports_rows = load_rows(supports_path)
    if not rows or not supports_rows:
        print(json.dumps({"status": "empty_input"}, ensure_ascii=False))
        return 2
    rows.sort(key=lambda row: str(row.get("ts") or ""))
    support_index = _index_supports(supports_rows)

    windows = _window_slices(rows, FRACTIONS)
    by_window: list[dict[str, Any]] = []
    for window in windows:
        by_window.append(
            _run_window(
                window,
                support_index=support_index,
                embargo_days=args.embargo_days,
                min_state_valid_rows=args.min_state_valid_rows,
            )
        )
    trained = [window for window in by_window if window.get("trained")]

    global_tau, global_tau_source = _r1_global_tau(Path(args.r1_gate))
    if global_tau is None and trained:
        global_tau = round(
            statistics.median([window["baselines"]["window_tau"]["tau"] for window in trained]), 6
        )
    for window in trained:
        window["baselines"]["global_tau"] = {
            "tau": global_tau,
            "tau_source": global_tau_source,
            "bss": window["baselines"]["window_tau"]["bss"],
            "test": gate_metrics(window["_p_test"], window["_y_test"], global_tau),
        }

    verdict = evaluate_vs_baseline([_window_compare_row(window) for window in trained])

    degraded: list[str] = []
    for window in by_window:
        degraded.extend(f"w{window['window']}:{item}" for item in window.get("degraded") or [])
    if not trained:
        degraded.append("no_trained_windows")

    for window in by_window:
        window.pop("_p_test", None)
        window.pop("_y_test", None)

    payload: dict[str, Any] = {
        "schema": "r3_state_gate.v1",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "samples": str(samples_path),
        "supports": str(supports_path),
        "rows": len(rows),
        "label_mode": "mag",
        "label_horizon": LABEL_HORIZON,
        "embargo_days": args.embargo_days,
        "window_fractions": [round(value, 4) for value in FRACTIONS],
        "r1_calibrator": "platt",
        "r1_global_tau": global_tau,
        "r1_global_tau_source": global_tau_source,
        "min_state_valid_rows": args.min_state_valid_rows,
        "design": DESIGN,
        "states": _aggregate_states(trained),
        "by_window": by_window,
        "verdict": verdict,
        "summary": _summary(trained),
        "degraded": degraded,
        "code": code_fingerprint(),
        "read_only": True,
        "elapsed_s": round(time.time() - started, 2),
    }

    out_path = Path(args.out)
    _write(out_path, payload)
    run_dir = Path(args.run_dir)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_path = run_dir / f"r3_state_gate_{stamp}.json"
    _write(run_path, payload)
    print(
        json.dumps(
            {
                "out": str(out_path),
                "run": str(run_path),
                "verdict": verdict["verdict"],
                "hit": verdict["hit"],
                "reasons": verdict["reasons"],
                "v2_bss": [window["v2"]["bss"] for window in trained],
                "v2_precision_high": [window["v2"]["precision_high"] for window in trained],
                "elapsed_s": payload["elapsed_s"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if len(trained) == WINDOWS else 3


def _write(target: Path, payload: Mapping[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)


if __name__ == "__main__":
    raise SystemExit(main())
