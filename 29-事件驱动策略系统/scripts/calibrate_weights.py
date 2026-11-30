#!/usr/bin/env python3
"""P1-9 权重校准 CLI（SPEC-29 §9 P1-9）。

把 ``direction_fusion`` 的 0.4/0.4/0.2 与 ``stat_baseline`` 的 0.5/0.3/0.2 从
硬编码降为「先验」，用回放样本滚动拟合并向先验收缩，产出可加载的权重文件。

用法：
    python3 scripts/calibrate_weights.py
    python3 scripts/calibrate_weights.py --samples ml_data/event_samples_90d.jsonl \\
        --out runtime/weight_prior.json --lambda 0.15
    python3 scripts/calibrate_weights.py --dry-run

样本缺失 / 为空 / 全无前瞻收益 → 直接报错退出，不造数据。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.weight_calibration import (  # noqa: E402
    MIN_SAMPLES,
    SHRINK_LAMBDA,
    calibrate_weights,
    default_weights_path,
    save_weights,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_90d.jsonl"


def load_samples(path: Path) -> list[dict]:
    """读取 JSONL 样本；文件缺失直接抛 FileNotFoundError。"""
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
    parser = argparse.ArgumentParser(description="29 P1-9 权重月度校准")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES), help="回放样本 JSONL")
    parser.add_argument("--out", default=str(default_weights_path()), help="权重先验输出路径")
    parser.add_argument("--lambda", dest="lam", type=float, default=SHRINK_LAMBDA, help="收缩系数")
    parser.add_argument("--min-samples", type=int, default=MIN_SAMPLES, help="最小样本数")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[calibrate_weights] 样本缺失：{path}", file=sys.stderr)
        return 2
    samples = load_samples(path)
    if not samples:
        print(f"[calibrate_weights] 样本为空：{path}", file=sys.stderr)
        return 2

    result = calibrate_weights(samples, lam=args.lam, min_samples=args.min_samples)
    if not args.dry_run:
        save_weights(result, args.out)

    print(
        f"[calibrate_weights] n={result['n_samples']} "
        f"train={result['window']['n_train']} holdout={result['window']['n_holdout']} "
        f"accepted={result['accepted']} "
        f"brier {result['brier_prior']} -> {result['brier_calibrated']} "
        f"(gain={result['brier_gain']})"
    )
    print(f"  weights      = {result['weights']}")
    print(f"  stat_weights = {result['stat_weights']} ({result['stat_note']})")
    if not args.dry_run:
        print(f"  已写入：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
