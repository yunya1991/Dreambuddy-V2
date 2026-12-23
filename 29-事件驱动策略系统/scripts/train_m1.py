#!/usr/bin/env python3
"""P2-2 M1 训练 CLI（SPEC-29 §5.7）。

用法：
    python3 scripts/train_m1.py
    python3 scripts/train_m1.py --samples ml_data/event_samples_90d.jsonl --out models
    python3 scripts/train_m1.py --dry-run

样本门槛：有标签事件 <500 → 直接拒绝训练并保持 M0（退出码 0，写明原因）。
样本缺失/为空 → 退出码 2，不造数据。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.m1_model import MIN_EVENTS, train_m1  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_90d.jsonl"
DEFAULT_OUT = BASE_DIR / "models"


def load_samples(path: Path) -> list[dict]:
    samples: list[dict] = []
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
                samples.append(item)
    return samples


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 P2-2 M1 LightGBM 训练")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--min-events", type=int, default=MIN_EVENTS)
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument(
        "--label-mode",
        default="raw",
        choices=["raw", "excess", "meta", "mag"],
        help=(
            "raw=绝对前瞻收益（现状）；excess=同期超额收益，剥离行情漂移；"
            "meta=成本感知元标记（该不该出手，已证否）；"
            "mag=幅度标签 |24h 收益| > p70(训练集)（已过判据，用途限波动/仓位分层）"
        ),
    )
    parser.add_argument(
        "--calibrator",
        default="platt",
        choices=["isotonic", "platt", "shrink", "none"],
        help="概率校准器；默认 platt（2 参数，小样本下优于等渗，见 DIAGNOSIS-29-M1 §6）",
    )
    parser.add_argument("--calibrator-shrink", type=float, default=0.7)
    parser.add_argument("--dry-run", action="store_true", help="不落盘模型与 manifest")
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[train_m1] 样本缺失：{path}", file=sys.stderr)
        return 2
    samples = load_samples(path)
    if not samples:
        print(f"[train_m1] 样本为空：{path}", file=sys.stderr)
        return 2

    result = train_m1(
        samples,
        model_dir=None if args.dry_run else args.out,
        min_events=args.min_events,
        label_horizon=args.label_horizon,
        label_mode=args.label_mode,
        calibrator_kind=args.calibrator,
        calibrator_shrink=args.calibrator_shrink,
    )
    manifest = result["manifest"]
    print(
        f"[train_m1] trained={result['trained']} reason={result['reason']} "
        f"n_events={manifest.get('n_events')} n_samples={manifest.get('n_samples')}"
    )
    metrics = manifest.get("metrics")
    if metrics:
        print(
            f"  Brier M0={metrics['brier_m0']} M1(raw)={metrics['brier_m1_raw']} "
            f"M1(cal)={metrics['brier_m1_cal']} improvement={metrics['improvement']}"
        )
        print(
            f"  shadow_allowed={manifest['gate']['shadow_allowed']} "
            f"live_allowed={manifest['gate']['live_allowed']}"
        )
    if not args.dry_run:
        print(f"  产物目录：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
