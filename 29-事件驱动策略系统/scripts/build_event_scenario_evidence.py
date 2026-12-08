#!/usr/bin/env python3
"""build_event_scenario_evidence — 生成 29 实时场景证据（event_scenario_evidence.v1）。

从 cycle_forecasts.json 的即将到来（phase=pre）事件出发，只读 19 mm_metrics / PM 表，
产出 runtime/event_scenario_evidence.json，供 build_event_fusion 消费。

口径（P2 #1，2026-12-09 用户确认）：
  * FOMC：优先 live PM 决策市场（macro_evidence.load_fomc_live_scenario），
    缺则 fedwatch 兜底（标 degraded），映射 hike→above / hold→in_line / cut→below；
  * CPI/NFP：需 consensus（mm_metrics forexfactory）+ live 区间 PM，缺任一即缺席，不伪造；
  * 每行 event_id = target.case_id，release_at 原样拷贝，as_of = cycle as_of（≤ 融合时刻），
    以通过 event_scenario_fusion 的 identity / future 校验；
  * 只读取，不写 18/19 生产表。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from event_driven import macro_evidence  # noqa: E402

DEFAULT_CYCLE = BASE_DIR / "runtime" / "cycle_forecasts.json"
DEFAULT_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_OUT = BASE_DIR / "runtime" / "event_scenario_evidence.json"
SCHEMA_VERSION = "event_scenario_evidence.v1"

SUPPORTED = ("fomc", "cpi", "nfp")


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def build_evidence_rows(
    cycle: dict[str, Any], conn: sqlite3.Connection, as_of: datetime
) -> list[dict[str, Any]]:
    """从 cycle forecasts 生成证据行列表（纯函数，便于单测）。"""
    rows: list[dict[str, Any]] = []
    cache: dict[tuple[str, str], tuple[dict[str, float] | None, str | None, list[str]]] = {}
    for forecast in cycle.get("forecasts") or []:
        if not isinstance(forecast, dict):
            continue
        target = forecast.get("target")
        if not isinstance(target, dict):
            continue
        if target.get("phase") != "pre":
            continue
        event_type = target.get("event_type")
        if event_type not in SUPPORTED:
            continue
        release_at_str = target.get("release_at")
        release_at = _parse(release_at_str)
        if release_at is None:
            continue
        case_id = str(target.get("case_id") or target.get("event_id") or "")
        if not case_id:
            continue

        cache_key = (str(event_type), str(release_at_str))
        if cache_key in cache:
            probabilities, source, degraded = cache[cache_key]
        else:
            probabilities: dict[str, float] | None = None
            source: str | None = None
            degraded: list[str] = []

            if event_type == "fomc":
                live = macro_evidence.load_fomc_live_scenario(
                    conn, release_at=release_at, as_of=as_of
                )
                if live:
                    probabilities = live["scenario_probabilities"]
                    source = live["source"]
                    degraded = list(live.get("degraded") or [])
                else:
                    fedwatch = macro_evidence.load_fedwatch(conn, as_of)
                    if fedwatch:
                        probabilities = macro_evidence.fedwatch_to_scenario(fedwatch)
                        source = "fedwatch"
                        degraded = ["pm_live_unavailable_used_fedwatch"]
            else:  # cpi / nfp
                consensus, _metric, _ts = macro_evidence.load_consensus(
                    conn, event_type, release_at
                )
                live = macro_evidence.load_macro_live_scenario(
                    conn,
                    event_type=event_type,
                    release_at=release_at,
                    consensus=consensus,
                    as_of=as_of,
                )
                if live:
                    probabilities = live["scenario_probabilities"]
                    source = live["source"]
                    degraded = list(live.get("degraded") or [])
            cache[cache_key] = (probabilities, source, degraded)

        if not probabilities or not source:
            continue  # 缺真实输入 → 缺席，不伪造

        rows.append(
            {
                "schema_version": SCHEMA_VERSION,
                "event_id": case_id,
                "event_type": event_type,
                "release_at": release_at_str,
                "as_of": as_of.astimezone(timezone.utc).isoformat(),
                "phase": "pre",
                "scenario_probabilities": probabilities,
                "source": source,
                "observed_scenario": None,
                "degraded": degraded,
            }
        )
    return rows


def build(
    *,
    cycle_path: str | Path = DEFAULT_CYCLE,
    db_path: str | Path | None = None,
    out_path: str | Path = DEFAULT_OUT,
    as_of: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    cycle_file = Path(cycle_path)
    cycle = json.loads(cycle_file.read_text(encoding="utf-8"))
    if not isinstance(cycle, dict) or not isinstance(cycle.get("forecasts"), list):
        raise ValueError("invalid_cycle_forecasts")
    moment = as_of or _parse(cycle.get("as_of")) or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)

    db_file = Path(db_path or DEFAULT_DB)
    conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        rows = build_evidence_rows(cycle, conn, moment)
    finally:
        conn.close()

    payload = {
        "schema_version": SCHEMA_VERSION,
        "as_of": moment.astimezone(timezone.utc).isoformat(),
        "evidence": rows,
    }
    if not dry_run:
        target_path = Path(out_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = target_path.with_suffix(target_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target_path)

    by_type: dict[str, int] = {}
    for row in rows:
        by_type[row["event_type"]] = by_type.get(row["event_type"], 0) + 1
    return {
        "as_of": payload["as_of"],
        "evidence_count": len(rows),
        "by_type": by_type,
        "out": str(out_path),
        "written": not dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 实时场景证据生成（只读 mm_metrics / PM）")
    parser.add_argument("--cycle", default=str(DEFAULT_CYCLE))
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--as-of", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    as_of = _parse(args.as_of) if args.as_of else None
    try:
        result = build(
            cycle_path=args.cycle,
            db_path=args.db,
            out_path=args.out,
            as_of=as_of,
            dry_run=args.dry_run,
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
