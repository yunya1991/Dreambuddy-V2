"""29 M1 推理 CLI —— 供 64 域等外部编排以「子进程 + JSONL」方式调用。

为什么单独做一个入口：
- 29 的推理原本只在域内 `run.py` 里发生，外部（64 训练体系）无法复用；
- 64 禁止 import 应用域（C25/C26），只能调 CLI；
- 本脚本放在域根目录（与 `run.py` 同级），使 `event_driven` 可直接导入，无需 `sys.path.insert`。

产物缺失/损坏一律返回非零退出码，**绝不输出假分数**（FAIL-OPEN 由调用方决定）。

用法：
    python3 predict_m1.py --samples ml_data/event_samples_365d_excess.jsonl --out /tmp/scores.jsonl
    python3 predict_m1.py --artifact-dir models --samples x.jsonl --out - --limit 5
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_ARTIFACT_DIR = Path(__file__).resolve().parent / "models"


def _load_rows(path: Path, limit: int) -> list[dict]:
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
            if limit and len(rows) >= limit:
                break
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 M1 推理：样本 JSONL → 分数 JSONL")
    parser.add_argument("--artifact-dir", default=str(DEFAULT_ARTIFACT_DIR))
    parser.add_argument("--samples", required=True)
    parser.add_argument("--out", default="-", help="输出路径，- 表示 stdout")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--id-key", default="event_id")
    args = parser.parse_args(argv)

    samples_path = Path(args.samples)
    if not samples_path.is_file():
        print(f"[predict_m1] 样本不存在: {samples_path}", file=sys.stderr)
        return 2

    rows = _load_rows(samples_path, args.limit)
    if not rows:
        print("[predict_m1] 样本为空，拒绝推理", file=sys.stderr)
        return 2

    from event_driven.m1_model import load_m1, predict_proba  # noqa: PLC0415

    result = load_m1(args.artifact_dir)
    if result is None:
        print(
            f"[predict_m1] 产物缺失或损坏: {args.artifact_dir}（需要 event_model_v1.txt + "
            "model_manifest.json，且 lightgbm 可用）",
            file=sys.stderr,
        )
        return 3

    try:
        scores = predict_proba(result, rows)
    except Exception as error:  # noqa: BLE001 — 维度/依赖问题必须转成可读退出码
        message = str(error).splitlines()[0][:200]
        print(
            f"[predict_m1] 推理失败（多为模型与特征版本漂移，"
            f"需用与训练同源的样本/产物重训）: {message}",
            file=sys.stderr,
        )
        return 5
    if len(scores) != len(rows):
        print(
            f"[predict_m1] 分数数量与样本不一致: {len(scores)} != {len(rows)}",
            file=sys.stderr,
        )
        return 4

    lines = [
        json.dumps(
            {
                "index": index,
                "event_id": row.get(args.id_key),
                "score": float(score),
            },
            ensure_ascii=False,
        )
        for index, (row, score) in enumerate(zip(rows, scores, strict=False))
    ]
    payload = "\n".join(lines) + "\n"

    if args.out == "-":
        sys.stdout.write(payload)
    else:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
        print(f"[predict_m1] wrote {len(lines)} scores -> {target}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
