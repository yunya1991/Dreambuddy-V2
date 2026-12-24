#!/usr/bin/env python3
"""批量构建 `DecisionPacket v1` 决策包（SPEC-20261224 §3.3 / PLAN §5）。

只读：``p_mag`` 来自既有 OOF 表/target 字段（不重训），``sem`` 默认视为未落地
（一律 ``abstain``）；只有显式 ``--sem-promoted`` 才允许读取语义方向文件。
检索证据从 ``runtime/packets/<event_id>.json`` 读取，缺包记 ``retrieval_missing``。

用法：
    cd 29-事件驱动策略系统 && python3 -m scripts.build_decisions --limit 5
    cd 29-事件驱动策略系统 && python3 -m scripts.build_decisions \\
        --p-mag-table ml_data/aux_p_mag_oof_1400d_ev_micro.jsonl --limit 20
"""

from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from pathlib import Path
from typing import Any

from event_driven.decision_packet import build_decision_packet, default_tau_hi
from event_driven.retrieval_packet import packet_path

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_FORECASTS = BASE_DIR / "runtime" / "cycle_forecasts.json"
DEFAULT_PACKETS = BASE_DIR / "runtime" / "packets"
DEFAULT_DECISIONS = BASE_DIR / "runtime" / "decisions"


def _split(text: str) -> list[str]:
    return [item.strip() for item in str(text or "").split(",") if item.strip()]


def _load_targets(path: str | Path | None) -> list[dict[str, Any]]:
    source = Path(path) if path else DEFAULT_FORECASTS
    if not source.is_file():
        return []
    payload = json.loads(source.read_text(encoding="utf-8"))
    return [item["target"] for item in payload.get("forecasts") or [] if item.get("target")]


def _load_jsonl_map(path: str | Path | None, key: str | None = None) -> dict[str, Any]:
    """按 ``key``（默认 event_id）索引；``bucket`` 给定时按 ``event_id|bucket`` 索引。"""
    if not path:
        return {}
    table: dict[str, Any] = {}
    source = Path(path)
    if not source.is_file():
        return table
    with source.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if key and row.get(key) is None:
                continue
            if key == "bucket":
                table[f"{row.get('event_id')}|{row.get('bucket')}"] = row
            else:
                table[str(row.get("event_id") or "")] = row
    return table


def _load_retrieval(directory: str | Path | None, event_id: str) -> dict[str, Any] | None:
    path = packet_path(directory or DEFAULT_PACKETS, event_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="批量构建 DecisionPacket v1（只读）")
    parser.add_argument("--targets", default=None, help=f"事件来源，默认 {DEFAULT_FORECASTS}")
    parser.add_argument("--event-ids", default=None, help="逗号分隔 event_id（支持前缀匹配）")
    parser.add_argument("--limit", type=int, default=None, help="按 release_at 取最近 N 个")
    parser.add_argument("--out-dir", default=None, help=f"默认 {DEFAULT_DECISIONS}")
    parser.add_argument("--retrieval-dir", default=None, help=f"检索包目录，默认 {DEFAULT_PACKETS}")
    parser.add_argument("--p-mag-table", default=None, help="事件级 p_mag OOF jsonl（键 event_id）")
    parser.add_argument("--sem-dir", default=None, help="语义方向 jsonl（键 event_id+bucket）")
    parser.add_argument("--sem-promoted", action="store_true", help="R2 已落地才可置位")
    parser.add_argument("--tau-hi", type=float, default=None, help="覆盖 R1 门控阈值")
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

    p_mag_table = _load_jsonl_map(args.p_mag_table)
    sem_table = _load_jsonl_map(args.sem_dir, key="bucket")
    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_DECISIONS

    built: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    verdict_counts: Counter[str] = Counter()
    degraded_counts: Counter[str] = Counter()

    for target in targets:
        event_id = str(target.get("case_id") or "")
        try:
            bucket = str(target.get("bucket") or "")
            packet = build_decision_packet(
                target,
                retrieval=_load_retrieval(args.retrieval_dir, event_id),
                p_mag_table=p_mag_table,
                sem=sem_table.get(f"{event_id}|{bucket}"),
                sem_promoted=args.sem_promoted,
                tau_hi=args.tau_hi,
            )
            path = out_dir / f"{event_id or 'unknown'}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(packet, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001 — 汇总报告，单包失败不中断批次
            failures.append({"event_id": event_id, "error": f"{type(exc).__name__}: {exc}"})
            continue
        verdict_counts[str(packet["verdict"])] += 1
        degraded_counts.update(packet.get("degraded") or [])
        built.append(
            {
                "event_id": event_id,
                "path": str(path),
                "verdict": packet["verdict"],
                "direction": packet["direction"],
                "direction_source": packet["direction_source"],
                "p_mag": packet["p_mag"]["value"],
                "matrix_sign": packet["matrix_consensus"]["sign"],
                "degraded": packet["degraded"],
            }
        )

    report = {
        "schema": "decision_packet.build_report.v1",
        "built": built,
        "n_built": len(built),
        "n_failed": len(failures),
        "failures": failures,
        "verdict_counts": dict(sorted(verdict_counts.items())),
        "degraded_counts": dict(sorted(degraded_counts.items())),
        "sem_promoted": bool(args.sem_promoted),
        "tau_hi": args.tau_hi if args.tau_hi is not None else default_tau_hi(),
        "out_dir": str(out_dir),
    }
    print(json.dumps(report, ensure_ascii=False))
    return 0 if not failures else 3


if __name__ == "__main__":
    raise SystemExit(main())
