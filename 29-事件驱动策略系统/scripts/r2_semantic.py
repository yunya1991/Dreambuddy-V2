#!/usr/bin/env python3
"""r2_semantic — R2 金融语义方向环定版脚本（只读，不写模型、不改 gate）。

预注册口径见 ``docs/SPEC-29-三环训练与四维辅证契约-v0.1.md`` §7.3：

    样本：``ml_data/experiments/event_samples_1400d_ev_micro.jsonl``
          （22087 行 / 3506 事件 / ``(event_id, asset_class)`` 唯一）
    标签：逐资产 ``y = sign(fwd24h)``，死区 ``θ_a = p25(abs(ret))``（**只在 train 段估计**）
    模型：9 个逐资产 LR（共享一个 char_wb 2–3gram TF-IDF 词表），C=1.0 不调
    评估：4 窗前缀 55/70/85/100% + 事件级 70/15/15 + embargo 5d，test 一次性裁决
    OOF ：事件级 purged K-fold（标题分组），产 ``sem_dir_oof`` / ``sem_conf_oof``

产物：

    config/r2_semantic.json              （``schema=r2_semantic.v1``，只留定版结论）
    runtime/runs/r2_semantic_<ts>.json   （同内容 + 逐窗明细与 OOF 折明细）
    ml_data/sem_dir_oof_<run_id>.jsonl   （给 R3 ``--dir-source sem`` 的方向列）

退出码：0 判据齐全（无论 pass/fail）；2 样本缺失/为空；3 四窗训练不全。
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from event_driven.m1_model import EMBARGO_DAYS
from event_driven.r2_semantic import (
    BASELINE_ALWAYS_UP,
    BASELINE_MATRIX,
    BASELINE_MULTI_MAJORITY,
    DEAD_ZONE_Q,
    GATE_GAIN_PP,
    MIN_ASSET_TRAIN_ROWS,
    interception_compare,
    oof_directions,
    oof_metrics,
    run_windows,
    stratify_by_r1,
    verdict,
)
from scripts.r1_gate import code_fingerprint, load_rows

DOMAIN_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = DOMAIN_DIR / "ml_data" / "experiments" / "event_samples_1400d_ev_micro.jsonl"

RULE: dict[str, Any] = {
    "label": "逐资产逐行；y=sign(fwd24h)，死区 θ_a = p25(abs(ret))，逐资产、只在 train 段估计",
    "dead_zone": f"q={DEAD_ZONE_Q}；|ret| ≤ θ_a 记为弃权（y=0），不进训练与主指标分母",
    "model": (
        "9 个逐资产 LogisticRegression(C=1.0, class_weight=balanced, solver=liblinear)，"
        "共享一个 char_wb(2,3)/min_df=3/sublinear_tf/L2 的 TF-IDF 词表（只在 train 拟合）"
    ),
    "fallback": "某资产 train 非弃权行 <200 或单类 → 用该资产 train 多数方向的常数概率并标 degraded",
    "split": "4 窗前缀 55/70/85/100% + event_level_split(70/15/15) + embargo 5d，事件级 cutoff",
    "gate": (
        f"G1 mean(acc_w) − 当窗逐资产多数基线 ≥{GATE_GAIN_PP}pp 且 mean(acc_w) ≥0.5590；"
        "G2 ≥3/4 窗为正；G3 合并 OOF 二项检验 p<0.05（H0=0.5390）；G4 AUC ≥0.55；"
        "G5 双腿均 ≥0.50；G6 弃权率 ≤30%；G7 时间混淆只作诊断（G2 不成立时才否决）"
    ),
    "scope": "R2 只产方向候选与置信，不产幅度、不改矩阵、不改任何 gate 字段",
}


def _summary(by_window: list[dict[str, Any]]) -> dict[str, Any]:
    trained = [window for window in by_window if window.get("trained")]

    def _mean(path: tuple[str, str], key: str | None = None) -> float | None:
        values: list[float] = []
        for window in trained:
            node: Any = window
            for step in path:
                node = (node or {}).get(step) if isinstance(node, dict) else None
            if key is not None:
                node = (node or {}).get(key) if isinstance(node, dict) else None
            if node is not None:
                values.append(float(node))
        return round(statistics.fmean(values), 6) if values else None

    return {
        "windows": len(trained),
        "accuracy_mean": _mean(("model", "metrics"), "accuracy"),
        "b0d_multi_majority_mean": _mean(("baselines", "b0d_multi_majority"), "accuracy"),
        "b0a_always_up_mean": _mean(("baselines", "b0a_always_up"), "accuracy"),
        "b0b_matrix_mean": _mean(("baselines", "b0b_matrix"), "accuracy"),
        "coverage_mean": _mean(("model", "metrics"), "coverage"),
        "auc_mean": _mean(("model", "metrics"), "auc"),
    }


def _write(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)


def _write_jsonl(target: Path, rows: list[dict[str, Any]]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R2 语义方向环定版（只读）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DOMAIN_DIR / "config" / "r2_semantic.json"))
    parser.add_argument("--run-dir", default=str(DOMAIN_DIR / "runtime" / "runs"))
    parser.add_argument(
        "--oof-out",
        default=str(DOMAIN_DIR / "ml_data" / "sem_dir_oof_1400d_ev_micro.jsonl"),
    )
    parser.add_argument("--windows", type=int, default=4)
    parser.add_argument("--folds", type=int, default=4)
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--min-asset-rows", type=int, default=MIN_ASSET_TRAIN_ROWS)
    parser.add_argument(
        "--p-mag-oof",
        default=str(DOMAIN_DIR / "ml_data" / "aux_p_mag_oof_1400d_ev_micro.jsonl"),
        help="R1 事件级 OOF 概率（M4 分层用）",
    )
    parser.add_argument(
        "--r1-gate",
        default=str(DOMAIN_DIR / "config" / "r1_gate.json"),
        help="R1 门控定版（取 global.tau_hi）",
    )
    parser.add_argument("--skip-oof", action="store_true", help="只跑 4 窗，不产 OOF 方向列")
    args = parser.parse_args(argv)

    started = time.time()
    path = Path(args.samples)
    if not path.is_file():
        print(json.dumps({"status": "missing_samples", "samples": str(path)}, ensure_ascii=False))
        return 2
    rows = load_rows(path)
    if not rows:
        print(json.dumps({"status": "empty_samples"}, ensure_ascii=False))
        return 2
    rows.sort(key=lambda row: str(row.get("ts") or ""))

    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-r2"

    windows_result = run_windows(
        rows,
        windows=args.windows,
        embargo_days=args.embargo_days,
        min_asset_rows=args.min_asset_rows,
    )
    degraded: list[str] = list(windows_result.get("degraded") or [])

    oof_payload: dict[str, Any] = {"skipped": True}
    oof_rows: list[dict[str, Any]] = []
    oof_metrics_payload: dict[str, Any] | None = None
    if not args.skip_oof:
        try:
            oof_payload = oof_directions(
                rows,
                n_folds=args.folds,
                embargo_days=args.embargo_days,
                min_asset_rows=args.min_asset_rows,
            )
            oof_rows = list(oof_payload.get("rows") or [])
            degraded.extend(oof_payload.get("degraded") or [])
            oof_metrics_payload = oof_metrics(oof_rows, oof_payload.get("labels") or [])
        except ValueError as error:
            degraded.append(f"oof_failed:{error}")
            oof_payload = {"skipped": False, "error": str(error)}

    # M4：按 R1 门控分层（不作门槛，只回答「R2 在 R1 基础上是否更显著」）
    stratified: dict[str, Any] | None = None
    interception: dict[str, Any] | None = None
    if oof_rows:
        p_mag_path = Path(args.p_mag_oof)
        gate_path = Path(args.r1_gate)
        if p_mag_path.is_file() and gate_path.is_file():
            p_mag_by_event = {}
            for line in p_mag_path.read_text(encoding="utf-8").splitlines():
                text = line.strip()
                if not text:
                    continue
                item = json.loads(text)
                value = item.get("p_mag_oof")
                if value is not None:
                    p_mag_by_event[str(item.get("event_id") or "")] = float(value)
            gate = json.loads(gate_path.read_text(encoding="utf-8"))
            tau_hi = float((gate.get("global") or {}).get("tau_hi") or gate.get("tau_hi"))
            coverage_high = (gate.get("summary") or {}).get("coverage_high_mean")
            stratified = stratify_by_r1(
                oof_rows,
                (oof_payload or {}).get("labels") or [],
                rows,
                p_mag_by_event=p_mag_by_event,
                tau_hi=tau_hi,
                coverage_high=None if coverage_high is None else float(coverage_high),
            )
            close_cost = next(
                (float(row["close_cost"]) for row in rows if row.get("close_cost") is not None),
                0.001,
            )
            interception = interception_compare(
                oof_rows,
                (oof_payload or {}).get("labels") or [],
                rows,
                p_mag_by_event=p_mag_by_event,
                tau_hi=tau_hi,
                coverage_high=None if coverage_high is None else float(coverage_high),
                close_cost=close_cost,
            )
        else:
            degraded.append("r1_stratified_skipped:missing_p_mag_or_gate")

    judgment = verdict(windows_result["by_window"], oof_metrics_payload)
    summary = _summary(windows_result["by_window"])
    if summary["accuracy_mean"] is not None:
        summary["gain_vs_b0d_pp"] = round(
            (summary["accuracy_mean"] - (summary["b0d_multi_majority_mean"] or 0.0)) * 100.0, 4
        )
        summary["gain_vs_always_up_pp"] = round(
            (summary["accuracy_mean"] - BASELINE_ALWAYS_UP) * 100.0, 4
        )
        summary["gain_vs_matrix_pp"] = round(
            (summary["accuracy_mean"] - BASELINE_MATRIX) * 100.0, 4
        )

    trained = [window for window in windows_result["by_window"] if window.get("trained")]
    payload: dict[str, Any] = {
        "schema": "r2_semantic.v1",
        "created_at": created,
        "run_id": run_id,
        "samples": str(path),
        "rows": len(rows),
        "events": len({str(row.get("event_id") or "") for row in rows}),
        "label_horizon": "24h",
        "dead_zone_q": DEAD_ZONE_Q,
        "embargo_days": args.embargo_days,
        "windows": args.windows,
        "folds": args.folds,
        "baselines": {
            "b0d_multi_majority": BASELINE_MULTI_MAJORITY,
            "b0a_always_up": BASELINE_ALWAYS_UP,
            "b0b_matrix": BASELINE_MATRIX,
        },
        "summary": summary,
        "oof": oof_metrics_payload,
        "r1_stratified": stratified,
        "interception": interception,
        "verdict": judgment,
        "rule": RULE,
        "degraded": degraded,
        "code": code_fingerprint(DOMAIN_DIR),
        "read_only": True,
        "elapsed_s": round(time.time() - started, 2),
        "artifacts": {
            "oof": str(args.oof_out) if oof_rows else None,
            "run": str(Path(args.run_dir) / f"r2_semantic_{run_id}.json"),
        },
    }

    _write(Path(args.out), payload)
    _write(
        Path(args.run_dir) / f"r2_semantic_{run_id}.json",
        {
            **payload,
            "by_window": windows_result["by_window"],
            "oof_folds": (oof_payload or {}).get("folds"),
        },
    )
    if oof_rows:
        _write_jsonl(Path(args.oof_out), oof_rows)

    print(
        json.dumps(
            {
                "out": str(args.out),
                "run_id": run_id,
                "summary": summary,
                "verdict": judgment["verdict"],
                "reasons": judgment["reasons"],
                "oof_accuracy": (oof_metrics_payload or {}).get("accuracy"),
                "r1_stratified": (
                    None
                    if stratified is None
                    else {
                        "vol_high": stratified["vol_high"],
                        "rest": stratified["rest"],
                        "delta_pp": stratified["delta_high_minus_rest_pp"],
                        "answers": stratified["answers"],
                    }
                ),
                "oof_n": (oof_metrics_payload or {}).get("n"),
                "interception": (
                    None
                    if interception is None
                    else {
                        name: {
                            "coverage": block.get("coverage"),
                            "n_rows": block.get("n_rows"),
                            "r2_passed": block["strategies"]["r2"]["passed"],
                            "r2_blocked": block["strategies"]["r2"]["blocked"],
                            "random_passed_net_bps": block["strategies"]["random"]["passed"].get(
                                "net_bps"
                            ),
                            "matrix_passed_net_bps": block["strategies"]["matrix"]["passed"].get(
                                "net_bps"
                            ),
                            "answers": block.get("answers"),
                        }
                        for name, block in (interception or {}).get("strata", {}).items()
                    }
                ),
                "degraded": degraded,
                "elapsed_s": payload["elapsed_s"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if len(trained) == int(args.windows) else 3


if __name__ == "__main__":
    raise SystemExit(main())
