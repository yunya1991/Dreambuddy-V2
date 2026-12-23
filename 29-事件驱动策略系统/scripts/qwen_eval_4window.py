#!/usr/bin/env python3
"""qwen_eval_4window — M1 变体 4 窗口扩张 walk-forward 评估器（只读）。

为什么放在 29 域：评估必须在**沙箱 worktree 自己的** ``event_driven`` 上跑，
才能反映补丁后的代码；因此脚本随 HEAD 一起进沙箱，用 ``-m`` 从 29 域根启动：

    cd <sandbox>/29-事件驱动策略系统
    PYTHONPATH=<sandbox>/29-事件驱动策略系统 \
      python3 -m scripts.qwen_eval_4window \
        --samples /abs/path/event_samples_365d_ev_micro.jsonl --out /abs/eval.json

硬口径（与 scripts/experiments/exp_walk_forward.py 一致）：
    * 4 个扩张窗口：事件时间前缀 55% / 70% / 85% / 100%；
    * 每窗口 ``train_m1`` 做 70/15/15 + embargo 5 天（由 event_level_split 保证）；
    * **只读**：``model_dir=None``，不写模型、不联网、不改样本；
    * valid 指标用于裁决，test 指标只记录（禁止用 test 反复选型）。

退出码：0 正常；2 样本缺失/为空；3 四窗口全部训练失败。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from event_driven.abc_sample_builder import attach_excess_labels  # noqa: F401
from event_driven.m1_model import (  # noqa: F401 — 由 29 域 PYTHONPATH 提供
    EMBARGO_DAYS,
    FEATURE_NAMES,
    _parse_ts,
    event_level_split,
    train_m1,
)

DOMAIN_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = DOMAIN_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
VALID_KEYS = ("brier_m0", "brier_base", "brier_m1_raw", "brier_m1_cal", "improvement", "hit_rate")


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


def code_fingerprint(domain_dir: Path) -> dict:
    """代码指纹：git HEAD + event_driven/*.py 内容 sha256（可审计/可复算）。"""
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


def _pick(metrics: dict | None, keys: tuple[str, ...] = VALID_KEYS) -> dict:
    data = metrics or {}
    return {key: data.get(key) for key in keys}


def _window_rows(rows: list[dict], cutoff) -> list[dict]:
    return [row for row in rows if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]


def _split_info(split: dict) -> dict:
    def _day(value: Any) -> str | None:
        return value.date().isoformat() if isinstance(value, datetime) else None

    return {
        "train_last": _day(split.get("train_last_ts")),
        "valid_first": _day(split.get("valid_first_ts")),
        "valid_last": _day(split.get("valid_last_ts")),
        "test_first": _day(split.get("test_first_ts")),
        "n_train": len(split.get("train") or []),
        "n_valid": len(split.get("valid") or []),
        "n_test": len(split.get("test") or []),
    }


def _mean(values: list[Any]) -> float | None:
    clean = [float(v) for v in values if isinstance(v, (int, float))]
    return round(statistics.fmean(clean), 6) if clean else None


def evaluate(
    rows: list[dict],
    *,
    fractions: tuple[float, ...],
    embargo_days: int,
    horizon: str,
    label_mode: str,
    calibrator: str,
    calibrator_shrink: float,
    min_events: int | None = None,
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
        window_rows = _window_rows(rows, cutoff)
        kwargs: dict[str, Any] = {}
        if min_events is not None:
            kwargs["min_events"] = int(min_events)
        result = train_m1(
            copy.deepcopy(window_rows),
            model_dir=None,
            embargo_days=embargo_days,
            label_horizon=horizon,
            label_mode=label_mode,
            calibrator_kind=calibrator,
            calibrator_shrink=calibrator_shrink,
            **kwargs,
        )
        manifest = result.get("manifest") or {}
        split = event_level_split(window_rows, embargo_days=embargo_days)
        windows.append(
            {
                "window": index,
                "fraction": round(float(fraction), 4),
                "cutoff_ts": cutoff.isoformat(),
                "events": cutoff_idx,
                "rows": len(window_rows),
                "split": _split_info(split),
                "trained": bool(result.get("trained")),
                "reason": result.get("reason"),
                "valid": _pick(manifest.get("metrics_valid")),
                "test": _pick(manifest.get("metrics")),
                "gate_shadow_allowed": bool((manifest.get("gate") or {}).get("shadow_allowed")),
                "manifest_hash": manifest.get("manifest_hash"),
            }
        )

    trained = [window for window in windows if window["trained"]]
    summary = {key: _mean([window["valid"].get(key) for window in windows]) for key in VALID_KEYS}
    status = "ok" if len(trained) == len(windows) else ("insufficient" if trained else "error")
    return {
        "status": status,
        "n_windows": len(windows),
        "n_trained_windows": len(trained),
        "summary": summary,
        "windows": windows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M1 变体 4 窗口 walk-forward 评估（只读）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument(
        "--domain-dir",
        default=str(DOMAIN_DIR),
        help="代码指纹与 import 归属的域目录；沙箱运行时传 worktree 里的 29 域路径",
    )
    parser.add_argument("--out", default="", help="评估 JSON 输出路径；留空则只打印")
    parser.add_argument("--horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--label-mode", default="excess", choices=["raw", "excess"])
    parser.add_argument(
        "--calibrator", default="platt", choices=["isotonic", "platt", "shrink", "none"]
    )
    parser.add_argument("--calibrator-shrink", type=float, default=0.7)
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--min-events", type=int, default=None)
    parser.add_argument(
        "--fractions",
        default=",".join(str(value) for value in DEFAULT_FRACTIONS),
        help="逗号分隔的扩张窗口前缀比例",
    )
    args = parser.parse_args(argv)

    path = Path(args.samples)
    started = time.time()
    base = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": str(path),
        "label_horizon": args.horizon,
        "label_mode": args.label_mode,
        "calibrator": args.calibrator,
        "embargo_days": args.embargo_days,
        "fractions": [float(v) for v in args.fractions.split(",") if v.strip()],
    }
    if not path.is_file():
        payload = {
            **base,
            "status": "missing_samples",
            "elapsed_s": round(time.time() - started, 2),
        }
        _emit(payload, args.out)
        return 2
    rows = load_rows(path)
    if not rows:
        payload = {**base, "status": "missing_samples", "rows": 0, "elapsed_s": 0.0}
        _emit(payload, args.out)
        return 2
    rows.sort(key=lambda row: str(row.get("ts") or ""))
    # 缓存样本里没有 excess 标签列（gitignored 文件是原始产出）；这里幂等补算，
    # 与 scripts/retrain_m1_monthly.py 同口径，重复调用值不变。
    if args.label_mode == "excess":
        attach_excess_labels(rows)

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
            min_events=args.min_events,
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
    summary = {
        "status": payload.get("status"),
        "n_trained_windows": payload.get("n_trained_windows"),
        "summary": payload.get("summary"),
        "elapsed_s": payload.get("elapsed_s"),
    }
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
