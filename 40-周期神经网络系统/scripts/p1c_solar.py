#!/usr/bin/env python3
"""P1c 太阳黑子任务入口：读 raw 快照 → 独立写 solar_cycle.json（不改 p1b_theory_cycle.py）。

隔离口径（62 SPEC-62-太阳黑子周期板块 v0.5 §四）：
  - 独立读改写、原子写；失败写 degraded 产物并退出 0（不可能污染三线日更）；
  - 文件顶层键固定为 solar（schema=solar_cycle.v1）。
  - 直接执行时脚本目录自动进入 sys.path，因此可直接 import 同目录 solar_cycle（无需 sys.path.insert）。
"""

from __future__ import annotations

import argparse

import solar_cycle


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="P1c 太阳黑子（raw 快照 → solar_cycle.json）")
    parser.add_argument("--raw-dir", default=None, help="raw 快照目录")
    parser.add_argument("--out", default=None, help="产物路径")
    parser.add_argument("--params", default=None, help="参数文件")
    parser.add_argument("--dal", default=None, help="mm_metrics SQLite 路径（只读）")
    parser.add_argument("--oni-dir", default=None, help="ONI 快照目录（NOAA CPC）")
    args = parser.parse_args(argv)
    forwarded: list[str] = []
    if args.raw_dir:
        forwarded += ["--raw-dir", args.raw_dir]
    if args.out:
        forwarded += ["--out", args.out]
    if args.params:
        forwarded += ["--params", args.params]
    if args.dal:
        forwarded += ["--dal", args.dal]
    if args.oni_dir:
        forwarded += ["--oni-dir", args.oni_dir]
    return solar_cycle.main(forwarded)


if __name__ == "__main__":
    raise SystemExit(main())
