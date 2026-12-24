"""65 · DPO pair 构造 CLI（SPEC I-09）。

    python3 65-标注系统工程/scripts/build_dpo_pairs.py \
      --out 65-标注系统工程/runtime/dpo/dpo-20261224.jsonl \
      --review 65-标注系统工程/runtime/dpo/review-sample-100.jsonl \
      --stats 65-标注系统工程/runtime/dpo/stats-20261224.json

产物全部写 runtime/（已被 .gitignore 忽略），不入库；统计摘要回写 SPEC。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("db65_dpo", BASE / "core" / "dpo.py")
dpo = importlib.util.module_from_spec(_SPEC)
sys.modules["db65_dpo"] = dpo
_SPEC.loader.exec_module(dpo)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 23 域 RL 样本构造 DPO pair（I-09）")
    parser.add_argument("--source", default=str(dpo.DEFAULT_SOURCE))
    parser.add_argument("--out", required=True)
    parser.add_argument("--review", default=None, help="人工核对抽样文件（建议 100 对）")
    parser.add_argument("--stats", default=None, help="统计 JSON 落盘路径")
    parser.add_argument("--min-gap", type=float, default=dpo.MIN_GAP)
    parser.add_argument("--digits", type=int, default=dpo.STATE_DIGITS)
    parser.add_argument("--review-count", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    source = Path(args.source)
    if not source.is_file():
        print(f"数据源不存在：{source}", file=sys.stderr)
        return 2

    samples, load_stats = dpo.load_rl_samples(source)
    pairs, build_stats = dpo.build_pairs(samples, min_gap=args.min_gap, digits=args.digits)
    rows = [dpo.to_dpo(pair) for pair in pairs]
    written = dpo.write_jsonl(args.out, rows)

    report = {
        "date": date.today().isoformat(),
        "source": str(source),
        "min_gap": args.min_gap,
        "state_digits": args.digits,
        "load": load_stats,
        "build": build_stats,
        "n_pairs": len(rows),
        "note": "pair 为候选集，须人工抽样核对 reward 差方向正确率 ≥90% 才可用于训练",
    }
    if args.review:
        review_rows = [
            dpo.to_dpo(pair) for pair in dpo.sample_pairs(pairs, args.review_count, args.seed)
        ]
        dpo.write_jsonl(args.review, review_rows)
        report["review_file"] = args.review
        report["review_count"] = len(review_rows)
    if args.stats:
        target = Path(args.stats)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    counts = report["build"]["counts"]
    print(f"样本 {load_stats['n_samples']}（坏行 {load_stats.get('n_bad_json', 0)}）")
    print(f"分组 {counts.get('n_groups', 0)}，多动作组 {counts.get('n_multi_action', 0)}")
    print(
        f"产出 pair {written}，丢弃：单动作 {counts.get('drop_single_action', 0)} / "
        f"差不足 {counts.get('drop_small_gap', 0)}"
    )
    print(
        f"gap 中位数 {counts.get('gap_median', 0)}；方向相反 pair "
        f"short>long={counts.get('short_over_long', 0)} long>short={counts.get('long_over_short', 0)}"
    )
    if args.review:
        print(f"人工核对抽样 {report['review_count']} 对 → {args.review}")
    return 0 if written else 1


if __name__ == "__main__":
    raise SystemExit(main())
