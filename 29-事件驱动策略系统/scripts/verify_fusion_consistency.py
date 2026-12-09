#!/usr/bin/env python3
"""verify_fusion_consistency — 旧事件推演 vs 融合推演的一致性校验。

对比口径（按资产桶）：
    * 旧侧：``event_veto_state.json`` 的 ``open_block``（mode×buckets）与 legacy ``targets``；
    * 新侧：``event_fusion_state.json`` 的信号方向，以及 ``event_fusion_veto_state.json`` 的投影目标；
    * 判定：同向 = consistent，反向 = conflict，仅一侧 = old_only / fusion_only。

额外标注 ``fomc_window``（7 天内是否有议息事件），用于临近窗口的重点验证。
只读 29 runtime，不改任何实盘开关。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_RUNTIME = BASE_DIR / "runtime"
DEFAULT_OUT = DEFAULT_RUNTIME / "event_fusion_consistency.json"
SCHEMA_VERSION = "event_fusion_consistency.v1"
FOMC_WINDOW_DAYS = 7
_VALID = ("long", "short", "both")


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _old_blocked(state: Mapping[str, Any], buckets: list[str]) -> dict[str, list[str]]:
    blocked: dict[str, list[str]] = {}
    block = state.get("open_block") if isinstance(state.get("open_block"), Mapping) else {}
    mode = str(block.get("mode") or "none")
    if mode in _VALID:
        directions = ["long", "short"] if mode == "both" else [mode]
        scope = [str(item) for item in (block.get("buckets") or [])] or buckets
        for bucket in scope:
            blocked.setdefault(bucket, []).extend(directions)
    for target in state.get("targets") or []:
        if not isinstance(target, Mapping):
            continue
        bucket = str(target.get("asset_class") or target.get("bucket") or "")
        direction = str(target.get("direction") or "")
        if bucket and direction in ("long", "short"):
            blocked.setdefault(bucket, []).append(direction)
    return {key: sorted(set(value)) for key, value in blocked.items()}


def build(
    *,
    runtime_dir: str | Path = DEFAULT_RUNTIME,
    as_of: datetime | None = None,
    out_path: str | Path | None = None,
) -> dict[str, Any]:
    runtime = Path(runtime_dir)
    moment = as_of or datetime.now(timezone.utc)
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

    old_state = _load_json(runtime / "event_veto_state.json")
    fusion_state = _load_json(runtime / "event_fusion_state.json")
    fusion_veto = _load_json(runtime / "event_fusion_veto_state.json")
    evidence = _load_json(runtime / "event_scenario_evidence.json")
    evidence_by_id: dict[str, Mapping[str, Any]] = {}
    for row in evidence.get("evidence") or []:
        if isinstance(row, Mapping) and row.get("event_id"):
            evidence_by_id[str(row["event_id"])] = row

    signals = [row for row in (fusion_state.get("signals") or []) if isinstance(row, Mapping)]
    signal_dir: dict[str, str] = {}
    fomc_releases: list[datetime] = []
    for signal in signals:
        payload = signal.get("payload") if isinstance(signal.get("payload"), Mapping) else {}
        bucket = str(payload.get("bucket") or "")
        direction = str(signal.get("direction") or "")
        if bucket and direction in ("long", "short"):
            signal_dir[bucket] = direction
        event_ids = payload.get("event_ids") or []
        meta = evidence_by_id.get(str(event_ids[0])) if event_ids else None
        event_type = str(payload.get("event_type") or (meta or {}).get("event_type") or "")
        release = _parse(payload.get("release_at")) or _parse((meta or {}).get("release_at"))
        if event_type == "fomc" and release is not None:
            fomc_releases.append(release)

    target_dir: dict[str, str] = {}
    for target in fusion_veto.get("targets") or []:
        if not isinstance(target, Mapping):
            continue
        bucket = str(target.get("asset_class") or target.get("bucket") or "")
        direction = str(target.get("direction") or "")
        if bucket and direction in ("long", "short"):
            target_dir[bucket] = direction

    buckets = sorted(set(signal_dir) | set(target_dir))
    old_blocked = _old_blocked(old_state, buckets)

    rows: list[dict[str, Any]] = []
    counts = {"consistent": 0, "conflict": 0, "old_only": 0, "fusion_only": 0}
    for bucket in buckets:
        directions = old_blocked.get(bucket) or []
        fused = signal_dir.get(bucket)
        if directions and fused:
            verdict = "consistent" if all(item == fused for item in directions) else "conflict"
        elif directions:
            verdict = "old_only"
        elif fused:
            verdict = "fusion_only"
        else:
            verdict = "consistent"
        counts[verdict] += 1
        rows.append(
            {
                "bucket": bucket,
                "old_blocked": directions,
                "fusion_signal": fused,
                "fusion_target": target_dir.get(bucket),
                "verdict": verdict,
            }
        )

    upcoming = [
        item
        for item in fomc_releases
        if moment <= item <= moment + timedelta(days=FOMC_WINDOW_DAYS)
    ]
    report = {
        "schema_version": SCHEMA_VERSION,
        "as_of": moment.astimezone(timezone.utc).isoformat(),
        "old": {
            "mode": old_state.get("mode"),
            "state": old_state.get("state"),
            "open_block": old_state.get("open_block"),
            "targets": len(old_state.get("targets") or []),
        },
        "fusion": {
            "signals": len(signals),
            "targets": len(fusion_veto.get("targets") or []),
            "mode": fusion_veto.get("mode"),
        },
        "buckets": rows,
        "summary": {"buckets": len(rows), **counts},
        "conflict": bool(counts["conflict"]),
        "fomc_window": (
            {
                "active": True,
                "release_at": min(upcoming).isoformat(),
                "days": (min(upcoming) - moment).days,
            }
            if upcoming
            else {"active": False}
        ),
    }

    target = Path(out_path) if out_path else runtime / "event_fusion_consistency.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    report["path"] = str(target)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="旧事件推演 vs 融合推演一致性校验")
    parser.add_argument("--runtime", default=str(DEFAULT_RUNTIME))
    parser.add_argument("--as-of", default="")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else None
    report = build(runtime_dir=args.runtime, as_of=as_of, out_path=args.out or None)
    print(
        json.dumps(
            {
                "ok": True,
                "conflict": report["conflict"],
                "summary": report["summary"],
                "fomc_window": report["fomc_window"],
                "path": report["path"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
