"""宏观事件 actual/previous 回填 —— 29 event_results JSONL → 19 DAL mm_events。

背景（2026-12-25 实测）：`mm_events` 的 cpi/nfp/fomc 共 405 条，`actual` 非空仅 5 条，
`previous` 几乎全空 → 29 `macro_calendar_source` 读不到 benchmark，PM 事前只能走
「无数据 → 通胀类只拦多头」的兜底分支。根因不是没有数据源，而是 29 已算好的权威结果
只落在 `runtime/event_results_backfill.jsonl`，从未回灌 19。

口径（与 29 `scripts/backfill_event_results.py` 完全一致，勿另立）：
  * cpi  : actual = CPI-U NSA 同比（%），BLS `CUUR0000SA0`，FRED `CPIAUCSL` 兜底
  * nfp  : actual = 非农就业月增（千人），BLS `CES0000000001`，FRED `PAYEMS` 兜底
  * fomc : actual = 目标区间上限（%），美联储 openmarket 表，FRED `DFEDTARU` 兜底
`previous` 由同类型上一期 actual 推导（按 `release_at` 升序，仅同类型内相邻）；
consensus / surprise 无权威来源，**保持 NULL，不伪造**。

幂等约定：
  * 按 `event_id` 精确定位（29 侧 event_id 即 19 的 `mm_events.event_id`）；
  * **只填空值**：已有非空 actual/previous 一律不覆盖（防止下游人工修正被冲掉）；
  * 不写 null、不删行、不动其它列。

用法（云端为唯一生产写入口，写前先 `sqlite3 .backup`）：
    cd 19-数据访问层
    python scripts/backfill_event_values.py \\
        --jsonl ../29-事件驱动策略系统/runtime/event_results_backfill.jsonl \\
        --dst data/dreambuddy_core.db --dry-run
    python scripts/backfill_event_values.py  # 去掉 --dry-run 实际写入
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = _SCRIPTS_DIR.parents[1]
DEFAULT_JSONL = REPO_ROOT / "29-事件驱动策略系统" / "runtime" / "event_results_backfill.jsonl"
DEFAULT_DST = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_TYPES = ("cpi", "nfp", "fomc")


def _unit_mismatch(db_actual: float, shadow_actual: float) -> bool:
    """存量 actual 与权威值是否判为不同口径。

    绝对差 > 1.0 **且** 相对差 > 20% 才算口径冲突（如 CPI 0.4 MoM vs 3.4 YoY）；
    只是 BLS 修订导致的小幅差异（如 NFP 165 → 144 千人）不算冲突，允许补 previous。
    """
    diff = abs(db_actual - shadow_actual)
    return diff > 1.0 and diff > 0.2 * max(abs(shadow_actual), 1e-9)


def _float_or_none(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_results(jsonl_path: Path, types: set[str]) -> list[dict]:
    """读 29 结果 JSONL：只取 status=ok 且有 actual 的行，按事件类型分组排序。"""
    rows: list[dict] = []
    with jsonl_path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if str(item.get("status") or "") != "ok":
                continue
            etype = str(item.get("event_type") or "")
            if etype not in types:
                continue
            actual = _float_or_none(item.get("actual"))
            event_id = str(item.get("event_id") or "")
            if not event_id or actual is None:
                continue
            rows.append(
                {
                    "event_id": event_id,
                    "event_type": etype,
                    "release_at": str(item.get("release_at") or item.get("available_at") or ""),
                    "actual": actual,
                    "source": str(item.get("source") or ""),
                }
            )
    return rows


def attach_previous(rows: list[dict]) -> list[dict]:
    """同类型内按 release_at 升序，previous = 上一条 actual（无上一条则 None）。"""
    by_type: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_type[row["event_type"]].append(row)
    for group in by_type.values():
        group.sort(key=lambda r: r["release_at"])
        prev_actual: float | None = None
        for row in group:
            row["previous"] = prev_actual
            prev_actual = row["actual"]
    return rows


def backfill(
    jsonl_path: str | Path = DEFAULT_JSONL,
    dst_db: str | Path = DEFAULT_DST,
    types: set[str] | None = None,
    dry_run: bool = False,
) -> dict:
    jsonl_path = Path(jsonl_path)
    dst_db = Path(dst_db)
    types = types or set(DEFAULT_TYPES)
    if not jsonl_path.is_file():
        return {"ok": False, "reason": f"jsonl_not_found: {jsonl_path}"}
    if not dst_db.is_file():
        return {"ok": False, "reason": f"dst_not_found: {dst_db}"}

    rows = attach_previous(load_results(jsonl_path, types))
    stats = {
        "ok": True,
        "dry_run": dry_run,
        "candidate": len(rows),
        "updated_actual": 0,
        "updated_previous": 0,
        "skipped_no_row": 0,
        "skipped_existing": 0,
        "skipped_unit_mismatch": 0,
    }
    if dry_run:
        # 干跑同样统计「会改多少」，但不落盘
        conn = sqlite3.connect(f"file:{dst_db}?mode=ro", uri=True)
        try:
            for row in rows:
                cur = conn.execute(
                    "SELECT actual, previous FROM mm_events WHERE event_id = ?",
                    (row["event_id"],),
                ).fetchone()
                if cur is None:
                    stats["skipped_no_row"] += 1
                    continue
                if cur[0] is not None and _unit_mismatch(float(cur[0]), row["actual"]):
                    stats["skipped_unit_mismatch"] += 1  # 存量值口径不同，整行不动
                    continue
                need_actual = cur[0] is None and row["actual"] is not None
                need_prev = cur[1] is None and row.get("previous") is not None
                if need_actual:
                    stats["updated_actual"] += 1
                if need_prev:
                    stats["updated_previous"] += 1
                if not (need_actual or need_prev):
                    stats["skipped_existing"] += 1
        finally:
            conn.close()
        return stats

    conn = sqlite3.connect(dst_db)
    try:
        for row in rows:
            cur = conn.execute(
                "SELECT actual, previous FROM mm_events WHERE event_id = ?",
                (row["event_id"],),
            ).fetchone()
            if cur is None:
                stats["skipped_no_row"] += 1
                continue
            if cur[0] is not None and _unit_mismatch(float(cur[0]), row["actual"]):
                stats["skipped_unit_mismatch"] += 1  # 存量值口径不同，整行不动
                continue
            sets: list[str] = []
            params: list[float] = []
            if cur[0] is None and row["actual"] is not None:
                sets.append("actual = ?")
                params.append(row["actual"])
                stats["updated_actual"] += 1
            if cur[1] is None and row.get("previous") is not None:
                sets.append("previous = ?")
                params.append(float(row["previous"]))
                stats["updated_previous"] += 1
            if not sets:
                stats["skipped_existing"] += 1
                continue
            params.append(row["event_id"])
            conn.execute(f"UPDATE mm_events SET {', '.join(sets)} WHERE event_id = ?", params)
        conn.commit()
        stats["db_actual_nonnull"] = conn.execute(
            "SELECT count(*) FROM mm_events WHERE event_type IN ('cpi','nfp','fomc') "
            "AND actual IS NOT NULL"
        ).fetchone()[0]
    finally:
        conn.close()
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="宏观事件 actual/previous → 19 mm_events")
    parser.add_argument("--jsonl", default=str(DEFAULT_JSONL))
    parser.add_argument("--dst", default=str(DEFAULT_DST))
    parser.add_argument("--types", default=",".join(DEFAULT_TYPES))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    types = {t.strip() for t in args.types.split(",") if t.strip()}
    result = backfill(args.jsonl, args.dst, types, args.dry_run)
    print(f"[backfill_event_values] {json.dumps(result, ensure_ascii=False)}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
