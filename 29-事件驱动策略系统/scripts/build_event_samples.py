#!/usr/bin/env python3
"""P1-7 回放样本回填 CLI（SPEC-29 §5.6 / §9 P1-7）。

把 18 新闻历史归档中的宏观事件 + 本地价格序列，构建为 ``abc_replay`` 可用样本。

用法：
    python3 scripts/build_event_samples.py
    python3 scripts/build_event_samples.py --days 90 --forward-h 24
    python3 scripts/build_event_samples.py --archive <gz> --out ml_data/x.jsonl

样本写入 JSONL，coverage 写入同名 ``*.summary.json``；归档缺失或窗口内无样本
直接报错退出，不生成任何合成数据。
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.abc_sample_builder import (  # noqa: E402
    DEFAULT_FORWARD_H,
    build_samples,
    dedup_events,
    parse_ts,
)
from event_driven.shadow_replay import adapt_archive_rows  # noqa: E402

ARCHIVE_PATH = PROJECT_ROOT / "18-数据获取中心" / "backfill" / "newsflash_history.archive.jsonl.gz"
DEFAULT_OUT = BASE_DIR / "ml_data" / "event_samples_90d.jsonl"
DEFAULT_DAYS = 90


def load_archive_events(
    path: Path, *, structured: bool = False, derive_sources: bool = False
) -> list[dict]:
    """读取事件源（``.gz`` 归档或明文 jsonl）并适配为宏观事件候选。

    明文 ``newsflash_history.jsonl`` 覆盖到最近（持续追加），而轮转归档
    ``newsflash_history.archive.jsonl.gz`` 止于轮转时点；研究窗口落在近期时应
    直接用明文 jsonl，避免样本被人为截断在归档边界。

    ``structured`` / ``derive_sources`` 透传给 ``adapt_archive_rows``，用于补
    ``actor`` 与 ``source_count``（tier5 来源门所需）；默认关闭以保持旧口径。
    """
    rows: list[dict] = []
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return adapt_archive_rows(rows, structured=structured, derive_sources=derive_sources)


def load_sentiment_backfill(path: Path) -> dict[str, dict]:
    """读取离线情绪回填（``{id, sentiment}`` 行），返回 id→sentiment。"""
    mapping: dict[str, dict] = {}
    if not path.is_file():
        return mapping
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(row, dict)
                and row.get("id") is not None
                and isinstance(row.get("sentiment"), dict)
            ):
                mapping[str(row["id"])] = row["sentiment"]
    return mapping


def _load_price_series() -> tuple[dict, list[str]]:
    """复用影子回放的价格加载（klines 优先，其次 19 DB；只读）。"""
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from shadow_replay import load_price_series  # noqa: E402

    return load_price_series()


def _load_ohlcv_series() -> tuple[dict, list[str]]:
    """复用影子回放的日线 OHLCV 加载（微观特征用；只读）。"""
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from shadow_replay import load_ohlcv_series  # noqa: E402

    return load_ohlcv_series()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P1-7 宏观事件 A/B/C 回放样本回填")
    parser.add_argument("--archive", default=str(ARCHIVE_PATH), help="新闻历史归档 gz 或明文 jsonl")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="样本 JSONL 输出路径")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help="回放窗口天数")
    parser.add_argument("--end", default=None, help="窗口结束日 ISO；缺省取归档最新时间")
    parser.add_argument("--forward-h", type=float, default=DEFAULT_FORWARD_H)
    parser.add_argument(
        "--horizons",
        default="4,24",
        help="前瞻小时列表（P2-1 双前瞻，默认 4,24）",
    )
    parser.add_argument(
        "--with-evidence",
        action="store_true",
        help="接入 54 证据包（7 项能力）生成 evidence_features（默认关闭，较慢）",
    )
    parser.add_argument(
        "--with-micro",
        action="store_true",
        help="接入微观特征（量能/日线趋势/资金费率/多空比/OI/regime/时间衰减）",
    )
    parser.add_argument(
        "--with-dal",
        action="store_true",
        help="接入 19-DAL 点位特征（positioning + fedwatch 预期差；只读、as_of 截断）",
    )
    parser.add_argument(
        "--structured",
        action="store_true",
        help="用 39 结构化打标补 actor/surprise/capacity（tier5 来源门所需）",
    )
    parser.add_argument(
        "--derive-sources",
        action="store_true",
        help="从归档派生 source_count（tier5 来源门所需）",
    )
    parser.add_argument(
        "--with-newsflash-weights",
        action="store_true",
        help="附加 39 newsflash_weights（按 record_id 匹配，只读）",
    )
    parser.add_argument(
        "--newsflash-weights",
        default=None,
        help="39 newsflash_weights.jsonl 路径；缺省用 39 目录默认文件",
    )
    parser.add_argument(
        "--sentiment-backfill",
        default=None,
        help="离线情绪回填 jsonl（{id, sentiment}）；用于写入 event_polarity",
    )
    args = parser.parse_args(argv)
    horizons = tuple(float(part) for part in args.horizons.split(",") if part.strip())

    archive = Path(args.archive)
    if not archive.exists():
        print(f"[ERROR] 归档不存在：{archive}", file=sys.stderr)
        return 2

    items = load_archive_events(
        archive, structured=args.structured, derive_sources=args.derive_sources
    )
    if not items:
        print(f"[ERROR] 归档中无可用宏观事件：{archive}", file=sys.stderr)
        return 2

    if args.sentiment_backfill:
        sentiments = load_sentiment_backfill(Path(args.sentiment_backfill))
        attached = 0
        for item in items:
            payload = sentiments.get(str(item.get("id")))
            if payload is not None:
                item["sentiment"] = payload
                attached += 1
        print(
            f"[sentiment] 回填附加 {attached}/{len(items)} 条（来源 {args.sentiment_backfill}）",
            file=sys.stderr,
        )

    if args.with_newsflash_weights:
        from event_driven.newsflash_weights import (  # noqa: PLC0415
            attach_newsflash_weights,
            load_newsflash_weights,
        )

        weights = load_newsflash_weights(args.newsflash_weights)
        attached = attach_newsflash_weights(items, weights)
        print(f"[newsflash] 权重附加 {attached}/{len(items)} 条", file=sys.stderr)

    times = [t for t in (parse_ts(item.get("ts")) for item in items) if t is not None]
    end = parse_ts(args.end) if args.end else max(times)
    start = end - timedelta(days=int(args.days) - 1)
    window_items = [
        item
        for item in items
        if (parse_ts(item.get("ts")) is not None) and start <= parse_ts(item.get("ts")) <= end
    ]
    events = dedup_events(window_items)
    if not events:
        print(f"[ERROR] 窗口 {start.date()}→{end.date()} 内无宏观事件", file=sys.stderr)
        return 2

    series_by_bucket, missing = _load_price_series()
    micro_provider = None
    if args.with_micro:
        from event_driven.micro_features import (  # noqa: PLC0415
            MicroFeatureBuilder,
            load_aux_series,
        )

        ohlcv_by_bucket, _ = _load_ohlcv_series()
        micro_provider = MicroFeatureBuilder(ohlcv_by_bucket, aux=load_aux_series())

    dal_provider = None
    if args.with_dal:
        from event_driven.dal_features import build_default_builder  # noqa: PLC0415

        dal_provider = build_default_builder()

    evidence_provider = None
    if args.with_evidence:
        from event_driven.evidence_features import EvidenceFeatureBuilder  # noqa: PLC0415

        builder = EvidenceFeatureBuilder(series_by_bucket)
        base_provider = builder.provider
        progress = {"events": 0}

        def evidence_provider(**kwargs):  # type: ignore[no-redef]
            result = base_provider(**kwargs)
            progress["events"] += 1
            if progress["events"] % 100 == 0:
                print(f"[evidence] {progress['events']} events done", file=sys.stderr, flush=True)
            return result

    result = build_samples(
        events,
        series_by_bucket,
        forward_h=args.forward_h,
        horizons=horizons,
        evidence_provider=evidence_provider,
        micro_provider=micro_provider,
        dal_provider=dal_provider,
    )
    samples = result["samples"]
    coverage = {
        "archive": str(archive),
        "window_start": start.date().isoformat(),
        "window_end": end.date().isoformat(),
        "window_days": int(args.days),
        "forward_h": args.forward_h,
        "horizons": list(horizons),
        "macro_events_deduped": len(events),
        "missing_price_buckets": sorted(missing),
        **result["coverage"],
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    summary_path = out.with_name(out.stem + ".summary.json")
    summary_path.write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")

    if not samples:
        print(
            f"[ERROR] 未生成任何样本（窗口 {start.date()}→{end.date()}）；详见 {summary_path}",
            file=sys.stderr,
        )
        return 1

    with out.open("w", encoding="utf-8") as handle:
        for row in samples:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(
        f"window: {coverage['window_start']} → {coverage['window_end']} "
        f"({coverage['window_days']}d)"
    )
    print(
        f"events: {coverage['macro_events_deduped']} deduped / "
        f"{coverage['events_targeted']} targeted → samples={len(samples)}"
    )
    print(
        f"dropped: no_series={coverage['dropped_no_series']} "
        f"no_forward={coverage['dropped_no_forward']} "
        f"skipped_no_target={coverage['skipped_no_target']}"
    )
    print(f"buckets: {coverage['per_bucket']}")
    print(
        f"evidence: enabled={coverage.get('evidence_enabled')} "
        f"ok={coverage.get('evidence_events_ok')} "
        f"failed={coverage.get('evidence_failed_events')}"
    )
    print(
        f"micro: enabled={coverage.get('micro_enabled')} "
        f"ok={coverage.get('micro_rows_ok')} "
        f"failed={coverage.get('micro_rows_failed')}"
    )
    print(
        f"dal: enabled={coverage.get('dal_enabled')} "
        f"ok={coverage.get('dal_rows_ok')} "
        f"failed={coverage.get('dal_rows_failed')}"
    )
    print(f"missing price buckets: {coverage['missing_price_buckets']}")
    print(f"written: {out}")
    print(f"summary: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
