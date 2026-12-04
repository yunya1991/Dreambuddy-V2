#!/usr/bin/env python3
"""18 events.jsonl → 19-DAL mm_events 事件日历表。

背景：经济日历（前端 fundamental/calendar）需要结构化的日程事件（FOMC/CPI/非农/
利率决议等）。18 层 collect_events 产出 JSONL（append-only），本脚本把「日历类」
事件同步进 19-DAL SQLite 的 mm_events 表，供 dsh_frontend_bridge 的
`data.dal_query --command calendar` 读取。

入库范围（白名单，避免把 500+ 条快讯塞进日历）：
  - source ∈ {fed_calendar, macro_calendar}
  - 数据来自 events.jsonl（历史已发生）+ calendar_schedule.jsonl（未来已公布日程）

用法：
    cd 19-数据访问层
    python scripts/sync_events_to_dal.py [--events <jsonl>] [--dst <db>] [--dry-run]

设计：幂等（event_id 主键 INSERT OR REPLACE），时间窗裁剪（过去 60 天 / 未来 90 天）。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EVENTS_PATH = REPO_ROOT / "18-数据获取中心" / "data_center" / "events" / "events.jsonl"
SCHEDULE_PATH = REPO_ROOT / "18-数据获取中心" / "data_center" / "events" / "calendar_schedule.jsonl"
CONSENSUS_PATH = REPO_ROOT / "18-数据获取中心" / "data_center" / "events" / "macro_consensus.json"
DST_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"

CALENDAR_SOURCES = {"fed_calendar", "macro_calendar"}
# 非 JSONL 管理的事件来源：窗口 DELETE 重建时豁免（由各自通道幂等维护）——
#   treasury          ：auction 派生行（derive_auction_events，来自 mm_metrics）
#   official_calendar ：Census/BEA/BOJ/ECB 官方发布日历（backfill_events_history 维护）
_DERIVE_EXEMPT_SOURCES = ("treasury", "official_calendar")

_WINDOW_BACK_DAYS = 60
_WINDOW_AHEAD_DAYS = 90

_DDL = """
CREATE TABLE IF NOT EXISTS mm_events (
    event_id TEXT PRIMARY KEY,
    event_time INTEGER NOT NULL,
    event_type TEXT,
    subtype TEXT,
    source TEXT,
    title TEXT,
    symbols TEXT,
    confidence REAL,
    quality TEXT
)
"""
# consensus 通路（29 宏观预期门禁 M-A1）：日程行的市场预期/前值，允许为空。
# 纪律：拿不到可记录的市场预期时保持 NULL，禁止用 previous 冒充 expected。
_CONSENSUS_COLUMNS = ("expected", "previous")
# actual 通路（29 事后重定价）：公布值与意外幅度，由 mm_metrics(ForexFactory) 回写。
_ACTUAL_COLUMNS = ("actual", "surprise")
# 宏观事件类型 → ForexFactory 指标前缀（市场头条优先）
_ACTUAL_INDICATORS = {
    "nfp": ("nfp",),
    "cpi": ("cpi_yy", "cpi_mm"),
    "ppi": ("ppi_yy", "ppi_mm"),
}
# consensus 只匹配 as_of 附近（±7 天）的同类型事件，避免把旧共识写到远期行
_CONSENSUS_MATCH_DAYS = 7
_INDEX = "CREATE INDEX IF NOT EXISTS idx_mm_events_time ON mm_events(event_time)"


def _to_unix(ts_text: str) -> int | None:
    if not ts_text:
        return None
    try:
        dt = datetime.fromisoformat(str(ts_text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _iter_calendar_events(events_paths: list[Path], now: float) -> list[tuple]:
    lo = int(now) - _WINDOW_BACK_DAYS * 86400
    hi = int(now) + _WINDOW_AHEAD_DAYS * 86400
    rows: dict[str, tuple] = {}
    for path in events_paths:
        if not path.is_file():
            continue
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("source") not in CALENDAR_SOURCES:
                    continue
                ts = _to_unix(ev.get("event_time") or "")
                if ts is None or not (lo <= ts <= hi):
                    continue
                symbols = ev.get("symbols")
                event_id = str(ev.get("event_id") or "")
                if not event_id:
                    continue
                rows[event_id] = (
                    event_id,
                    ts,
                    ev.get("type") or "",
                    ev.get("subtype") or "",
                    ev.get("source") or "",
                    ev.get("title") or "",
                    json.dumps(symbols, ensure_ascii=False) if symbols else "",
                    (
                        float(ev["confidence"])
                        if isinstance(ev.get("confidence"), (int, float))
                        else None
                    ),
                    ev.get("quality") or "",
                    (
                        float(ev["expected"])
                        if isinstance(ev.get("expected"), (int, float))
                        else None
                    ),
                    (
                        float(ev["previous"])
                        if isinstance(ev.get("previous"), (int, float))
                        else None
                    ),
                )
    return list(rows.values())


def _apply_consensus_to_dal(conn: sqlite3.Connection, now: float) -> int:
    """把 macro_consensus.json 的 expected/previous 写入最近一次未来 mm_events 行。

    解耦自 collect_calendar 的 in-memory 匹配：consensus 文件是独立数据源，
    sync 每次都用它幂等校准 mm_events，避免日程行 type/subtype 对齐差异导致
    expected 丢失。只标该类型最近一次未来事件，历史/远期行不动。
    """
    if not CONSENSUS_PATH.is_file():
        return 0
    try:
        payload = json.loads(CONSENSUS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return 0
    events = payload.get("events") or {}
    if not isinstance(events, dict) or not events:
        return 0
    # 共识文件描述的是「as_of 时刻的那次发布」：按时间最近匹配，允许匹配已发布当日行
    as_of = _to_unix(payload.get("as_of") or "") or int(now)

    updated = 0
    for canonical, entry in events.items():
        if not isinstance(entry, dict):
            continue
        expected = entry.get("expected")
        previous = entry.get("previous")
        if not isinstance(expected, (int, float)) and not isinstance(previous, (int, float)):
            continue
        row = conn.execute(
            """
            SELECT event_id, event_time FROM mm_events
            WHERE (event_type = ? OR subtype = ?)
            ORDER BY ABS(event_time - ?) ASC LIMIT 1
            """,
            (canonical, canonical, as_of),
        ).fetchone()
        if row is None or abs(row[1] - as_of) > _CONSENSUS_MATCH_DAYS * 86400:
            continue
        event_id = row[0]
        sets: list[str] = []
        params: list = []
        if isinstance(expected, (int, float)):
            sets.append("expected = ?")
            params.append(float(expected))
        if isinstance(previous, (int, float)):
            sets.append("previous = ?")
            params.append(float(previous))
        if sets:
            params.append(event_id)
            conn.execute(f"UPDATE mm_events SET {', '.join(sets)} WHERE event_id = ?", params)
            updated += 1
    if updated:
        conn.commit()
    return updated


def _snapshot_consensus(conn: sqlite3.Connection, lo: int, hi: int) -> dict[str, tuple]:
    """窗口内已有的 expected/previous 快照；旧库无列时返回空。"""
    try:
        rows = conn.execute(
            "SELECT event_id, expected, previous FROM mm_events WHERE event_time BETWEEN ? AND ?",
            (lo, hi),
        ).fetchall()
    except sqlite3.Error:
        return {}
    return {row[0]: (row[1], row[2]) for row in rows}


def _apply_actual_to_dal(conn: sqlite3.Connection, lo: int, hi: int) -> int:
    """把 mm_metrics(ForexFactory) 的 actual/surprise 回写到同 UTC 日期的日历行。

    只按「事件类型 → 指标前缀 + 同 UTC 日期」匹配；缺数据保持 NULL，禁止编造。
    """
    try:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mm_metrics'"
        ).fetchone()
    except sqlite3.Error:
        return 0
    if table is None:
        return 0
    rows = conn.execute(
        "SELECT event_id, event_time, event_type, subtype, expected "
        "FROM mm_events WHERE event_time BETWEEN ? AND ?",
        (lo, hi),
    ).fetchall()
    updated = 0
    for event_id, event_time, event_type, subtype, expected in rows:
        indicators = _ACTUAL_INDICATORS.get(
            str(event_type or "").lower()
        ) or _ACTUAL_INDICATORS.get(str(subtype or "").lower())
        if not indicators:
            continue
        actual = surprise = None
        for indicator in indicators:
            hit = conn.execute(
                "SELECT metric_value FROM mm_metrics "
                "WHERE source='forexfactory' AND metric_name=? "
                "AND date(timestamp,'unixepoch')=date(?,'unixepoch') "
                "ORDER BY timestamp DESC LIMIT 1",
                (f"us_{indicator}_actual", event_time),
            ).fetchone()
            if hit is None or hit[0] is None:
                continue
            actual = float(hit[0])
            extra = conn.execute(
                "SELECT metric_value FROM mm_metrics "
                "WHERE source='forexfactory' AND metric_name=? "
                "AND date(timestamp,'unixepoch')=date(?,'unixepoch') "
                "ORDER BY timestamp DESC LIMIT 1",
                (f"us_{indicator}_surprise", event_time),
            ).fetchone()
            surprise = float(extra[0]) if extra and extra[0] is not None else None
            break
        if actual is None:
            continue
        if surprise is None and isinstance(expected, (int, float)):
            surprise = round(actual - float(expected), 6)
        conn.execute(
            "UPDATE mm_events SET actual=?, surprise=? WHERE event_id=?",
            (actual, surprise, event_id),
        )
        updated += 1
    if updated:
        conn.commit()
    return updated


def derive_auction_events(
    conn: sqlite3.Connection, lo: int | None = None, hi: int | None = None
) -> int:
    """mm_metrics(treasury_auction) → mm_events 拍卖日历行（幂等）。

    同日多场合并为一条（日历粒度=日；尾差/投标倍数等数值由 29 域从 mm_metrics
    注入，日历行本身不带数值，expected/previous/actual 保持 NULL）。
    event_time 取当日最后一场收盘时刻；event_id=auction:{date} 保证幂等。
    无 mm_metrics 表 / 查询失败 → 返回 0（FAIL-OPEN）。
    """
    sql = (
        "SELECT date(timestamp,'unixepoch') AS d, MAX(timestamp) AS ts "
        "FROM mm_metrics WHERE sub_category='treasury_auction'"
    )
    params: list = []
    if lo is not None and hi is not None:
        sql += " AND timestamp BETWEEN ? AND ?"
        params = [lo, hi]
    sql += " GROUP BY d"
    try:
        days = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return 0
    rows = [
        (
            f"auction:{d}",
            int(ts),
            "auction",
            "",
            "treasury",
            f"US Treasury Auction {d}（多场合并；数值见 mm_metrics.treasury_auction）",
            "",
            None,
            "derived",
        )
        for d, ts in days
        if d
    ]
    if not rows:
        return 0
    conn.executemany(
        """
        INSERT OR REPLACE INTO mm_events
            (event_id, event_time, event_type, subtype, source, title, symbols, confidence, quality)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def sync(
    events_path: str | Path | list[str | Path] = (EVENTS_PATH, SCHEDULE_PATH),
    dst_db: str | Path = DST_DB,
    dry_run: bool = False,
) -> dict:
    paths = [
        Path(p) for p in (events_path if isinstance(events_path, (list, tuple)) else [events_path])
    ]
    dst_db = Path(dst_db)

    now = datetime.now(timezone.utc).timestamp()
    rows = _iter_calendar_events(paths, now)
    if not any(p.is_file() for p in paths):
        return {"ok": False, "reason": f"events_not_found: {[str(p) for p in paths]}"}
    if dry_run:
        return {"ok": True, "dry_run": True, "candidate_rows": len(rows), "dst_db": str(dst_db)}

    lo = int(now) - _WINDOW_BACK_DAYS * 86400
    hi = int(now) + _WINDOW_AHEAD_DAYS * 86400
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(dst_db)
    try:
        conn.execute(_DDL)
        conn.execute(_INDEX)
        # 窗口重建前快照已有 consensus：发布后窗口行 expected 不得被 JSONL 覆盖丢失
        preserved = _snapshot_consensus(conn, lo, hi)
        # 只重建窗口内日历行：窗口外的历史行由 backfill_events_history.py 维护，
        # 全表 DELETE 会把 2015 起的回填历史一并清空。
        # 豁免非 JSONL 管理来源（treasury 派生行 / official_calendar 官方日历行），
        # 由各自通道幂等维护，窗口重建不得抹掉。
        placeholders = ",".join("?" for _ in _DERIVE_EXEMPT_SOURCES)
        conn.execute(
            f"DELETE FROM mm_events WHERE event_time BETWEEN ? AND ? "
            f"AND COALESCE(source, '') NOT IN ({placeholders})",
            (lo, hi, *_DERIVE_EXEMPT_SOURCES),
        )
        for column in (*_CONSENSUS_COLUMNS, *_ACTUAL_COLUMNS):
            try:
                conn.execute(f"ALTER TABLE mm_events ADD COLUMN {column} REAL")
            except Exception:  # noqa: BLE001 — 列已存在（幂等）
                pass
        conn.executemany(
            """
            INSERT OR REPLACE INTO mm_events
                (event_id, event_time, event_type, subtype, source, title, symbols, confidence, quality,
                 expected, previous)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        for event_id, (expected, previous) in preserved.items():
            if expected is None and previous is None:
                continue
            conn.execute(
                "UPDATE mm_events SET expected=COALESCE(expected, ?), "
                "previous=COALESCE(previous, ?) WHERE event_id=?",
                (expected, previous, event_id),
            )
        conn.commit()
        # 拍卖日历派生：窗口重建后同步刷新（source='treasury' 豁免 DELETE，此处幂等补新）
        auction_derived = derive_auction_events(conn, lo, hi)
        consensus_updated = _apply_consensus_to_dal(conn, now)
        actual_updated = _apply_actual_to_dal(conn, lo, hi)
        total = conn.execute("SELECT COUNT(*) FROM mm_events").fetchone()[0]
        upcoming = conn.execute(
            "SELECT COUNT(*) FROM mm_events WHERE event_time >= ?", (int(now),)
        ).fetchone()[0]
    finally:
        conn.close()
    return {
        "ok": True,
        "synced_rows": len(rows),
        "auction_derived": auction_derived,
        "consensus_updated": consensus_updated,
        "actual_updated": actual_updated,
        "db_row_count": total,
        "upcoming": upcoming,
        "dst_db": str(dst_db),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="同步 18 事件流 → 19-DAL mm_events")
    parser.add_argument(
        "--events",
        default="",
        help="自定义事件 JSONL（默认 events.jsonl + calendar_schedule.jsonl）",
    )
    parser.add_argument("--dst", default=str(DST_DB))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--derive-auction-only",
        action="store_true",
        help="只做 auction 全历史派生（无窗口裁剪、不 DELETE）；写前请先 sqlite3 .backup",
    )
    args = parser.parse_args()
    if args.derive_auction_only:
        conn = sqlite3.connect(args.dst)
        try:
            conn.execute(_DDL)
            conn.execute(_INDEX)
            derived = derive_auction_events(conn)
            total = conn.execute("SELECT COUNT(*) FROM mm_events").fetchone()[0]
        finally:
            conn.close()
        print(
            f"[sync_events_to_dal] "
            f"{json.dumps({'ok': True, 'auction_derived_full': derived, 'db_row_count': total})}"
        )
        return 0
    sources = [args.events] if args.events else [EVENTS_PATH, SCHEDULE_PATH]
    result = sync(sources, args.dst, args.dry_run)
    print(f"[sync_events_to_dal] {json.dumps(result, ensure_ascii=False)}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
