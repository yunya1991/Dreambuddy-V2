#!/usr/bin/env python3
"""批量构建 `RetrievalPacket v1` 检索包（SPEC-20261224 §3.2 / PLAN §4）。

只读：analog/cycle 复用既有函数，文本候选走 19 域门面 `dataset_query.text_search`，
资产横切面复用 T1 `build_asset_frame`；落盘仅在 29 域 `runtime/packets/`。

用法：
    cd 29-事件驱动策略系统 && python3 -m scripts.build_packets --limit 5
    cd 29-事件驱动策略系统 && python3 -m scripts.build_packets \\
        --targets runtime/cycle_forecasts.json --limit 20 --out-dir runtime/packets
    cd 29-事件驱动策略系统 && python3 -m scripts.build_packets --event-ids <case_id>
"""

from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from pathlib import Path
from typing import Any

from event_driven.event_case_store import DEFAULT_PATH as DEFAULT_CASES
from event_driven.event_case_store import load_cases
from event_driven.retrieval_packet import (
    build_retrieval_packet,
    default_packet_dir,
    packet_path,
    resolve_as_of,
)

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SUMMARY = BASE_DIR / "runtime" / "cycle_regime_summary.json"
DEFAULT_FORECASTS = BASE_DIR / "runtime" / "cycle_forecasts.json"


def _split(text: str) -> list[str]:
    return [item.strip() for item in str(text or "").split(",") if item.strip()]


def _load_targets(path: str | Path | None) -> list[dict[str, Any]]:
    """缺省优先用 ``cycle_forecasts.json`` 的未发生事件；无该产物才回放历史案例。"""
    source = Path(path) if path else (DEFAULT_FORECASTS if DEFAULT_FORECASTS.is_file() else None)
    if source is None:
        return load_cases(DEFAULT_CASES)
    payload = json.loads(Path(source).read_text(encoding="utf-8"))
    return [item["target"] for item in payload.get("forecasts") or [] if item.get("target")]


def _load_matrix(path: str | Path | None) -> dict[str, Any]:
    source = Path(path) if path else DEFAULT_SUMMARY
    if not source.is_file():
        return {}
    try:
        summary = json.loads(source.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return (summary.get("transitions") or {}).get("p40_p60") or {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="批量构建 RetrievalPacket v1（只读）")
    parser.add_argument(
        "--targets",
        default=None,
        help=f"事件来源，默认 {DEFAULT_FORECASTS}；传 event_cases.jsonl 则回放历史案例",
    )
    parser.add_argument("--event-ids", default=None, help="逗号分隔 event_id（支持前缀匹配）")
    parser.add_argument("--limit", type=int, default=None, help="按 release_at 取最近 N 个")
    parser.add_argument("--as-of", default=None, help="覆盖检索时点；缺省用 target 特征快照时间")
    parser.add_argument("--matrix", default=None, help=f"转移矩阵来源，默认 {DEFAULT_SUMMARY}")
    parser.add_argument("--out-dir", default=None, help=f"默认 {default_packet_dir()}")
    parser.add_argument("--symbols", default=None, help="逗号分隔标的；缺省按桶取 40 域 leader")
    parser.add_argument("--text-top-k", type=int, default=5)
    parser.add_argument(
        "--skip-text", action="store_true", help="不查 41（text_evidence 记 text_skipped）"
    )
    parser.add_argument("--skip-frames", action="store_true", help="不构建资产横切面")
    parser.add_argument("--force", action="store_true", help="忽略横切面缓存")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO)
    targets = _load_targets(args.targets)
    ids = _split(args.event_ids or "")
    if ids:
        targets = [t for t in targets if any(str(t.get("case_id", "")).startswith(i) for i in ids)]
    targets = sorted(targets, key=lambda t: str(t.get("release_at") or ""))
    if args.limit:
        targets = targets[-args.limit :]
    if not targets:
        parser.error("没有匹配的 target")

    matrix = _load_matrix(args.matrix)
    symbols = _split(args.symbols or "") or None
    service = None
    if not args.skip_text:
        from dreambuddy_dal.services.dataset_query import DatasetQueryService  # noqa: PLC0415

        service = DatasetQueryService()

    cases = load_cases(DEFAULT_CASES)
    body_cache: dict[str, list[str]] = {}
    built: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    degraded_counts: Counter[str] = Counter()

    for target in targets:
        event_id = str(target.get("case_id") or "")
        try:
            packet = build_retrieval_packet(
                target,
                cases,
                as_of=args.as_of or resolve_as_of(target),
                transition_matrix=matrix,
                service=service,
                text_top_k=args.text_top_k,
                with_text=not args.skip_text,
                body_cache=body_cache,
                symbols=symbols,
                with_frames=not args.skip_frames,
                force_frames=args.force,
            )
            path = packet_path(args.out_dir, event_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(packet, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001 — 汇总报告，单包失败不中断批次
            failures.append({"event_id": event_id, "error": f"{type(exc).__name__}: {exc}"})
            continue
        degraded_counts.update(packet.get("degraded") or [])
        built.append(
            {
                "event_id": event_id,
                "path": str(path),
                "as_of": packet["as_of"],
                "n_pool": packet["analog"]["n_pool"],
                "baseline": packet["analog"]["baseline"],
                "text_hits": packet["text_evidence"]["n"],
                "bodies_available": packet["text_evidence"].get("bodies_available", 0),
                "frames": packet["asset_frames"]["n"],
                "degraded": packet["degraded"],
            }
        )

    report = {
        "schema": "retrieval_packet.build_report.v1",
        "built": built,
        "n_built": len(built),
        "n_failed": len(failures),
        "failures": failures,
        "degraded_counts": dict(sorted(degraded_counts.items())),
        # AC-9：正文分层可报告（有正文 / 无正文 两行）
        "text_body_split": {
            "with_body": sum(1 for item in built if item["bodies_available"] > 0),
            "without_body": sum(1 for item in built if item["bodies_available"] == 0),
        },
        "out_dir": str(args.out_dir or default_packet_dir()),
    }
    print(json.dumps(report, ensure_ascii=False))
    return 0 if not failures else 3


if __name__ == "__main__":
    raise SystemExit(main())
