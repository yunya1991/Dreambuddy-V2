#!/usr/bin/env python3
"""build_event_history — 事件完整历史台账（append-only 月度 JSONL）。

每次事件都留痕，后期作为数据资产与周期案例库回源：

    * 升序月度文件 ``runtime/event_history/YYYY-MM.jsonl``；
    * 幂等键 ``(event_id, bucket, phase, as_of_date)``；
    * ``matured`` 不得被后续 ``pending`` 覆盖（结果不回退）；
    * ``backfill`` 以事件发布日为 as_of_date，``nightly`` 以运行日为 as_of_date；
    * ``nightly`` 只跟踪近 ``lookback_days`` 内发布的事件，避免全量历史每日重复落账。

只读 29 runtime 产物，不写生产表。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_RUNTIME = BASE_DIR / "runtime"
SCHEMA_VERSION = "event_history.v1"
HORIZONS = ("1d", "5d", "20d", "60d")


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_day(value: Any) -> str:
    text = str(value or "")
    return text[:10] if len(text) >= 10 else text


def _index_fusion(state: Mapping[str, Any]) -> dict[tuple[str, str | None], dict[str, Any]]:
    index: dict[tuple[str, str | None], dict[str, Any]] = {}
    for signal in state.get("signals") or []:
        if not isinstance(signal, Mapping):
            continue
        payload = signal.get("payload") if isinstance(signal.get("payload"), Mapping) else {}
        for event_id in payload.get("event_ids") or []:
            index[(str(event_id), str(payload.get("bucket") or ""))] = dict(payload) | {
                "_direction": signal.get("direction"),
                "_confidence": signal.get("confidence"),
            }
    return index


def _index_targets(state: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    index: dict[str, list[dict[str, Any]]] = {}
    for target in state.get("targets") or []:
        if not isinstance(target, Mapping):
            continue
        event_ids = [str(item) for item in target.get("event_ids") or []]
        forecast_id = target.get("forecast_id")
        if forecast_id:
            event_ids.append(str(forecast_id))
        row = {"direction": target.get("direction"), "strength": _number(target.get("strength"))}
        for event_id in event_ids:
            index.setdefault(event_id, []).append(row)
    return index


def _outcome(case: Mapping[str, Any]) -> dict[str, Any]:
    raw = case.get("outcome") if isinstance(case.get("outcome"), Mapping) else {}
    outcome = {f"car_{name}": _number(raw.get(f"car_{name}")) for name in HORIZONS}
    label = raw.get("label")
    outcome["label"] = label if label in ("up", "down", "neutral") else None
    return outcome


def _build_row(
    case: Mapping[str, Any],
    *,
    as_of_date: str,
    as_of: str,
    source: str,
    fusion: Mapping[tuple[str, str | None], dict[str, Any]],
    legacy_targets: Mapping[str, list[dict[str, Any]]],
    fusion_targets: Mapping[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    event_id = str(case.get("case_id") or "")
    bucket = str(case.get("bucket") or "")
    payload = fusion.get((event_id, bucket)) or fusion.get((event_id, "")) or {}
    phase = str(payload.get("phase") or case.get("phase") or "post")

    legacy = legacy_targets.get(event_id) or []
    fusion_decision = (fusion_targets.get(event_id) or [None])[0]
    if fusion_decision:
        reason = "fusion_target"
    elif legacy:
        reason = "legacy_target"
    else:
        reason = "no_target"

    outcome = _outcome(case)
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id,
        "event_type": case.get("event_type"),
        "event_subtype": case.get("event_subtype"),
        "bucket": bucket,
        "release_at": case.get("release_at"),
        "available_at": case.get("available_at"),
        "phase": phase,
        "as_of_date": as_of_date,
        "as_of": as_of,
        "consensus": _number(case.get("consensus")),
        "actual": _number(case.get("actual")),
        "surprise": _number(case.get("surprise")),
        "pm": {
            "implied_bps": _number(case.get("pm_implied_bps")),
            "direction": payload.get("pm_direction"),
            "quality": "ok" if _number(case.get("pm_implied_bps")) is not None else "missing",
        },
        "fusion": {
            "direction": payload.get("_direction"),
            "confidence": _number(payload.get("_confidence")),
            "direction_prob": payload.get("direction_prob"),
        },
        "gate": {
            "legacy_targets": legacy,
            "fusion_decision": fusion_decision,
            "reason": reason,
        },
        "outcome": outcome,
        "status": "matured" if outcome["label"] else "pending",
        "source": source,
        "updated_at": as_of,
    }


def _key(row: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(row.get("event_id") or ""),
        str(row.get("bucket") or ""),
        str(row.get("phase") or ""),
        str(row.get("as_of_date") or ""),
    )


def build(
    *,
    runtime_dir: str | Path = DEFAULT_RUNTIME,
    cases_path: str | Path | None = None,
    as_of: datetime | None = None,
    source: str = "nightly",
    lookback_days: int = 90,
    dry_run: bool = False,
) -> dict[str, Any]:
    runtime = Path(runtime_dir)
    moment = as_of or datetime.now(timezone.utc)
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    cases_file = Path(cases_path) if cases_path else runtime / "event_cases.jsonl"
    cases = _load_jsonl(cases_file)

    fusion = _index_fusion(_load_json(runtime / "event_fusion_state.json"))
    legacy_targets = _index_targets(_load_json(runtime / "event_veto_state.json"))
    fusion_targets = _index_targets(
        _load_json(runtime / "event_fusion_veto_state.json")
    ) or _index_targets(_load_json(runtime / "event_fusion_veto_state.shadow.json"))

    incoming: list[dict[str, Any]] = []
    cutoff = moment.astimezone(timezone.utc).date().toordinal() - int(lookback_days)
    for case in cases:
        if source == "backfill":
            release = str(case.get("release_at") or "")
            as_of_date = _parse_day(release)
            as_of_text = release or moment.isoformat()
        else:
            release_day = _parse_day(case.get("release_at"))
            try:
                released = datetime.fromisoformat(f"{release_day}T00:00:00+00:00").date()
            except ValueError:
                continue
            if released.toordinal() < cutoff:
                continue
            as_of_date = moment.astimezone(timezone.utc).date().isoformat()
            as_of_text = moment.astimezone(timezone.utc).isoformat()
        if not as_of_date:
            continue
        incoming.append(
            _build_row(
                case,
                as_of_date=as_of_date,
                as_of=as_of_text,
                source=source,
                fusion=fusion,
                legacy_targets=legacy_targets,
                fusion_targets=fusion_targets,
            )
        )

    by_month: dict[str, dict[tuple[str, str, str, str], dict[str, Any]]] = {}
    for month in {row["as_of_date"][:7] for row in incoming}:
        path = runtime / "event_history" / f"{month}.jsonl"
        by_month[month] = {_key(row): row for row in _load_jsonl(path)}

    added = 0
    updated = 0
    for row in incoming:
        bucket = by_month.setdefault(row["as_of_date"][:7], {})
        key = _key(row)
        previous = bucket.get(key)
        if previous is None:
            added += 1
            bucket[key] = row
            continue
        if previous.get("status") == "matured" and row.get("status") != "matured":
            continue
        updated += 1
        bucket[key] = row

    written: list[str] = []
    if not dry_run:
        for month, rows in by_month.items():
            path = runtime / "event_history" / f"{month}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            ordered = sorted(
                rows.values(),
                key=lambda row: (
                    str(row.get("as_of_date") or ""),
                    str(row.get("event_id") or ""),
                    str(row.get("bucket") or ""),
                    str(row.get("phase") or ""),
                ),
            )
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in ordered) + "\n",
                encoding="utf-8",
            )
            tmp.replace(path)
            written.append(str(path))

    return {
        "events": len(cases),
        "added": added,
        "updated": updated,
        "matured": sum(1 for row in incoming if row["status"] == "matured"),
        "pending": sum(1 for row in incoming if row["status"] == "pending"),
        "rows_total": sum(len(rows) for rows in by_month.values()),
        "months": sorted(by_month),
        "written": written,
        "dry_run": bool(dry_run),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="事件完整历史台账（月度 append-only）")
    parser.add_argument("--runtime", default=str(DEFAULT_RUNTIME))
    parser.add_argument("--cases", default=None)
    parser.add_argument("--as-of", default="")
    parser.add_argument("--source", choices=("nightly", "backfill"), default="nightly")
    parser.add_argument("--lookback-days", type=int, default=90)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else None
    stats = build(
        runtime_dir=args.runtime,
        cases_path=args.cases,
        as_of=as_of,
        source=args.source,
        lookback_days=args.lookback_days,
        dry_run=args.dry_run,
    )
    print(json.dumps({"ok": True, **stats}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
