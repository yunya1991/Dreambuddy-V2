#!/usr/bin/env python3
"""子板块细分 vs 12 桶粗粒度对照回放 CLI（SPEC-29 §5.6 扩展）。

用法：
    python3 scripts/replay_sub_sector.py --samples ml_data/event_samples_365d_ev_micro_structured_v2.jsonl
    python3 scripts/replay_sub_sector.py --samples ... --threshold 0.55 --min-n 30 --out runtime/sub_sector_replay.json

重点看 split 子集：桶级与细分方向相反的样本，哪边命中率高。
样本文件不存在时直接报错退出（不生成任何合成数据）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    # 29 域根目录含中文，非合法包名；沿用 scripts/ 既有入口模式（B-003 可审计豁免）
    sys.path.insert(0, str(BASE_DIR))  # noqa: guard-sys-path

from event_driven.abc_replay import load_samples  # noqa: E402
from event_driven.sub_sector_replay import (  # noqa: E402
    DEFAULT_MIN_N,
    DEFAULT_THRESHOLD,
    MIN_HIT_GAIN,
    evaluate_samples,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 子板块细分 vs 12 桶对照回放")
    parser.add_argument("--samples", required=True, help="样本 JSONL 路径")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--min-n", type=int, default=DEFAULT_MIN_N)
    parser.add_argument("--min-gain", type=float, default=MIN_HIT_GAIN)
    parser.add_argument("--out", default="", help="结果落盘路径（可选）")
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.exists():
        print(f"[ERROR] 样本文件不存在：{path}", file=sys.stderr)
        return 2

    result = evaluate_samples(
        load_samples(path),
        threshold=args.threshold,
        min_n=args.min_n,
        min_gain=args.min_gain,
    )
    result["samples_path"] = str(path)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"[OK] 结果已写入 {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
