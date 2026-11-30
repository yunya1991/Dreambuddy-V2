#!/usr/bin/env python3
"""P1-7 A/B/C 回放 CLI（SPEC-29 §5.6 准入）。

用法：
    python3 scripts/replay_abc.py --samples ml_data/event_samples_90d.jsonl
    python3 scripts/replay_abc.py --samples ... --threshold 0.55 --min-n 110

样本文件不存在时直接报错退出（不生成任何合成数据）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.abc_replay import (  # noqa: E402
    DEFAULT_MIN_N,
    DEFAULT_THRESHOLD,
    MIN_LLM_GAIN,
    run_replay,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="29 事件门禁 A/B/C 回放（Brier / 命中率 / 误平成本）"
    )
    parser.add_argument("--samples", required=True, help="样本 JSONL 路径")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--min-n", type=int, default=DEFAULT_MIN_N)
    parser.add_argument("--min-gain", type=float, default=MIN_LLM_GAIN)
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.exists():
        print(f"[ERROR] 样本文件不存在：{path}", file=sys.stderr)
        return 2
    result = run_replay(
        path,
        threshold=args.threshold,
        min_n=args.min_n,
        min_llm_gain=args.min_gain,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
