#!/usr/bin/env python3
"""离线回填新闻归档情绪（P1 样本重建的前置，P3 复评依赖）。

背景：
    ``newsflash_refresh_365d.jsonl`` 只有 id/title/description，无 sentiment；
    39 ``semantic_events.jsonl`` 仅覆盖最近 11 天，无法回填 365 天样本。
    本脚本用 9 域 ``SentimentEngine`` 对归档标题+摘要批量打分，输出
    ``{id, sentiment:{score, confidence, scale, source, model}}``，供
    ``build_event_samples.py --sentiment-backfill`` 按 id 关联。

特性：
    * 去重文本：相同 title+description 只推理一次；
    * 断点续跑：输出已有 id 自动跳过；
    * 逐行 flush：中断不丢已完成结果；
    * 只读输入、只写派生文件，不改归档/生产库。

用法：
    cd 29-事件驱动策略系统
    python3 scripts/backfill_archive_sentiment.py --limit 20   # 先验速
    python3 scripts/backfill_archive_sentiment.py               # 全量 5.6 万条
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
NINE_DIR = PROJECT_ROOT / "9-基本面分析"
for path in (str(BASE_DIR), str(NINE_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

DEFAULT_INPUT = BASE_DIR / "ml_data" / "newsflash_refresh_365d.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "newsflash_refresh_365d.sentiment.jsonl"


def _load_done(path: Path) -> set[int]:
    done: set[int] = set()
    if not path.exists():
        return done
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("id") is not None:
                done.add(int(row["id"]))
    return done


def _text_of(row: dict) -> str:
    title = str(row.get("title") or "").strip()
    desc = str(row.get("description") or "").strip()
    text = f"{title} {desc}".strip() if desc else title
    return text[:1000]


def _batch_score(engine, texts: list[str], batch_size: int = 32) -> dict[str, dict]:
    """批量推理并按文本返回 sentiment payload（语言分组 + 分批）。"""
    from engines.sentiment_engine import chinese_ratio  # noqa: PLC0415

    engine._ensure_engines()  # noqa: SLF001 — 复用 9 域共享模型
    zh_map = dict(engine._zh_label_map)  # noqa: SLF001
    en_map = dict(engine._en_label_map)  # noqa: SLF001
    zh_model = str(engine._zh_model_id)  # noqa: SLF001
    en_model = str(engine._en_model_id)  # noqa: SLF001

    result: dict[str, dict] = {}
    pending: list[str] = []
    for text in texts:
        if not text.strip() or engine._is_garbage_text(text):  # noqa: SLF001
            result[text] = {
                "score": 0.0,
                "confidence": 0.0,
                "label": "neutral",
                "scale": "minus_one_to_one",
                "source": "finbert_backfill",
                "model": "rule_fallback",
            }
        else:
            pending.append(text)

    def _run(pipe, label_map, model_id, items: list[str]) -> None:
        if pipe is None:
            # 模型不可用 → 规则回退（逐条，量小）
            for text in items:
                rule = engine.analyze_text(text, with_meta=True)
                result[text] = {
                    "score": round(float(rule.get("score") or 0.0), 6),
                    "confidence": round(float(rule.get("confidence") or 0.0), 4),
                    "label": str(rule.get("sentiment") or "neutral"),
                    "scale": "minus_one_to_one",
                    "source": "finbert_backfill",
                    "model": "rule_fallback",
                }
            return
        for start in range(0, len(items), batch_size):
            batch = items[start : start + batch_size]
            outs = pipe(batch)
            if not isinstance(outs, list) or len(outs) != len(batch):
                outs = [pipe(text)[0] for text in batch]
            for text, item in zip(batch, outs, strict=True):
                label = str(item.get("label") or "")
                conf = max(0.0, min(1.0, float(item.get("score") or 0.0)))
                polar = label_map.get(label)
                score = max(-1.0, min(1.0, float(polar) * conf)) if polar is not None else 0.0
                result[text] = {
                    "score": round(score, 6),
                    "confidence": round(conf, 4),
                    "label": (
                        "positive" if score > 0.2 else "negative" if score < -0.2 else "neutral"
                    ),
                    "scale": "minus_one_to_one",
                    "source": "finbert_backfill",
                    "model": model_id if polar is not None else "rule_fallback",
                }

    zh_texts = [text for text in pending if chinese_ratio(text) >= engine.ZH_RATIO_THRESHOLD]
    en_texts = [text for text in pending if chinese_ratio(text) < engine.ZH_RATIO_THRESHOLD]
    _run(engine._zh_pipe, zh_map, zh_model, zh_texts)  # noqa: SLF001
    _run(engine._en_pipe, en_map, en_model, en_texts)  # noqa: SLF001
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线回填新闻归档情绪")
    parser.add_argument("--input", default=str(DEFAULT_INPUT))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--limit", type=int, default=0, help="最多处理条数；0=全量")
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--chunk", type=int, default=4000, help="每 N 行落盘一次（断点续跑）")
    parser.add_argument("--progress", type=int, default=2000, help="每 N 条打印进度")
    args = parser.parse_args(argv)

    src = Path(args.input)
    out = Path(args.out)
    if not src.is_file():
        print(f"[ERROR] 输入不存在：{src}", file=sys.stderr)
        return 2

    from engines.sentiment_engine import SentimentEngine  # noqa: PLC0415

    done = _load_done(out)
    rows: list[tuple[int, str]] = []
    with src.open(encoding="utf-8") as source:
        for line in source:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("id") is None:
                continue
            rid = int(row["id"])
            if rid in done:
                continue
            rows.append((rid, _text_of(row)))
            if args.limit and len(rows) >= args.limit:
                break

    if not rows:
        print(f"[sentiment] 无待处理行（已完成 {len(done)}）→ {out}", file=sys.stderr)
        return 0

    print(
        f"[sentiment] rows={len(rows)} done={len(done)} "
        f"batch={args.batch_size} chunk={args.chunk}",
        file=sys.stderr,
        flush=True,
    )
    started = time.time()
    engine = SentimentEngine()
    out.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with out.open("a", encoding="utf-8") as sink:
        for offset in range(0, len(rows), args.chunk):
            chunk = rows[offset : offset + args.chunk]
            unique_texts = list(dict.fromkeys(text for _, text in chunk))
            scores = _batch_score(engine, unique_texts, batch_size=args.batch_size)
            for rid, text in chunk:
                sink.write(
                    json.dumps({"id": rid, "sentiment": scores[text]}, ensure_ascii=False) + "\n"
                )
            sink.flush()
            written += len(chunk)
            elapsed = max(time.time() - started, 1e-6)
            print(
                f"[sentiment] {written}/{len(rows)} ({written / elapsed:.1f} rows/s)",
                file=sys.stderr,
                flush=True,
            )

    elapsed = max(time.time() - started, 1e-6)
    print(
        f"[sentiment] done processed={written} elapsed={elapsed:.1f}s → {out}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
