#!/usr/bin/env python3
"""Fed 原文 18 records + bodies.jsonl → 19-DAL mm_texts。

链路：FedTextCollector → 18 records（body_ref 引用）+ data_center/events/bodies.jsonl
      → 本脚本 → 19 mm_texts（正文 + 扁平元数据）。

幂等：主键 (source, sub_category, doc_key)，doc_key = body_store body_id。
增量：默认只取 published_ts > mm_texts.max(published_ts) - 7 天。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DAL_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_BODIES = REPO_ROOT / "18-数据获取中心" / "data_center" / "events" / "bodies.jsonl"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS mm_texts (
    source TEXT NOT NULL,
    sub_category TEXT NOT NULL,
    doc_key TEXT NOT NULL,
    doc_type TEXT,
    title TEXT,
    speaker TEXT,
    role TEXT,
    published_ts INTEGER NOT NULL,
    event_date TEXT,
    url TEXT,
    body TEXT NOT NULL,
    body_sha256 TEXT,
    word_count INTEGER,
    meta_json TEXT,
    ingested_at TEXT,
    PRIMARY KEY (source, sub_category, doc_key)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_mm_texts_published ON mm_texts(published_ts);
"""


def _as_metrics(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_unix_sec(value: Any) -> int | None:
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _body_id(ref: str) -> str:
    return str(ref or "").split("#")[-1].strip()


def build_rows(
    rows: Iterable[dict], bodies: dict[str, dict], ingested_at: str | None = None
) -> list[dict]:
    """把 18 records + 正文索引转换为 mm_texts 行；缺正文的记录跳过。"""
    stamped = ingested_at or datetime.now(timezone.utc).isoformat()
    out: list[dict] = []
    for row in rows:
        metrics = _as_metrics(row.get("metrics"))
        body_id = _body_id(metrics.get("body_ref") or "")
        body_row = bodies.get(body_id) if body_id else None
        if not body_row:
            continue
        content = str(body_row.get("content_text") or "")
        if not content:
            continue
        published_ts = _as_unix_sec(row.get("timestamp") or body_row.get("date_published"))
        if published_ts is None:
            continue
        meta = {k: v for k, v in metrics.items() if k != "body_ref"}
        out.append(
            {
                "source": str(row.get("source") or "federalreserve"),
                "sub_category": str(row.get("sub_category") or "fed_text"),
                "doc_key": body_id,
                "doc_type": metrics.get("document_type") or "",
                "title": body_row.get("title") or metrics.get("title") or "",
                "speaker": metrics.get("speaker") or "",
                "role": metrics.get("role") or "",
                "published_ts": published_ts,
                "event_date": metrics.get("date") or "",
                "url": body_row.get("url") or metrics.get("key") or "",
                "body": content,
                "body_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "word_count": len(content.split()),
                "meta_json": json.dumps(meta, ensure_ascii=False),
                "ingested_at": stamped,
            }
        )
    return out


def write_rows(dst_db: Path | str, rows: list[dict]) -> int:
    """幂等写入 mm_texts，返回写入行数。"""
    if not rows:
        return 0
    target = Path(dst_db)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    try:
        conn.executescript(_SCHEMA)
        conn.executemany(
            """
            INSERT OR REPLACE INTO mm_texts (
                source, sub_category, doc_key, doc_type, title, speaker, role,
                published_ts, event_date, url, body, body_sha256, word_count,
                meta_json, ingested_at
            ) VALUES (
                :source, :sub_category, :doc_key, :doc_type, :title, :speaker, :role,
                :published_ts, :event_date, :url, :body, :body_sha256, :word_count,
                :meta_json, :ingested_at
            )
            """,
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


def _load_bodies(path: Path | str) -> dict[str, dict]:
    target = Path(path)
    out: dict[str, dict] = {}
    if not target.is_file():
        return out
    with open(target, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("id"):
                out[str(row["id"])] = row
    return out


def _max_published_ts(dst_db: Path | str) -> int | None:
    target = Path(dst_db)
    if not target.is_file():
        return None
    conn = sqlite3.connect(target)
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mm_texts'"
        ).fetchone()
        if not exists:
            return None
        row = conn.execute("SELECT MAX(published_ts) FROM mm_texts").fetchone()
        return int(row[0]) if row and row[0] is not None else None
    finally:
        conn.close()


def sync(
    dst_db: Path | str = DEFAULT_DAL_DB,
    bodies_path: Path | str = DEFAULT_BODIES,
    *,
    dry_run: bool = False,
) -> dict:
    """从 18 PG records 读取 fed_text，解析正文后写入 19 mm_texts。"""
    from backfill_18_records import _pg_conn  # type: ignore

    bodies = _load_bodies(bodies_path)
    newest = _max_published_ts(dst_db)
    cutoff = (
        datetime.fromtimestamp(newest - 7 * 86400, tz=timezone.utc).isoformat()
        if newest
        else "1970-01-01T00:00:00+00:00"
    )

    conn = _pg_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT source, sub_category, timestamp, metrics
            FROM records
            WHERE sub_category = %s AND timestamp >= %s
            """,
            ("fed_text", cutoff),
        )
        raw_rows = [
            {
                "source": source,
                "sub_category": sub_category,
                "timestamp": ts,
                "metrics": metrics,
            }
            for source, sub_category, ts, metrics in cur
        ]
    finally:
        conn.close()

    rows = build_rows(raw_rows, bodies)
    written = 0 if dry_run else write_rows(dst_db, rows)
    return {
        "ok": True,
        "scanned": len(raw_rows),
        "matched": len(rows),
        "upserted": written,
        "dry_run": dry_run,
        "dst_db": str(dst_db),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Fed 原文同步到 19 mm_texts")
    parser.add_argument("--dst", default=str(DEFAULT_DAL_DB))
    parser.add_argument("--bodies", default=str(DEFAULT_BODIES))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    print(json.dumps(sync(args.dst, args.bodies, dry_run=args.dry_run), ensure_ascii=False))


if __name__ == "__main__":
    main()
