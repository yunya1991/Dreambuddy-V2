# -*- coding: utf-8 -*-
"""Fed 原文 18 records + bodies.jsonl → 19 mm_texts 同步测试。"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sync_text = _load("sync_fed_text_to_dal")

_BODY_ID = "abc123def4567890"
_CONTENT = "The Committee decided to maintain the target range."


def _record() -> dict:
    return {
        "source": "federalreserve",
        "sub_category": "fed_text",
        "timestamp": "2025-12-10T19:00:00+00:00",
        "metrics": json.dumps(
            {
                "key": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20251210a.htm",
                "document_type": "statement",
                "date": "2025-12-10",
                "date_precision": "minute",
                "body_ref": f"bodies.jsonl#{_BODY_ID}",
                "speaker": "",
                "role": "fomc",
                "is_chair": 0,
            }
        ),
    }


def _bodies() -> dict[str, dict]:
    return {
        _BODY_ID: {
            "id": _BODY_ID,
            "source": "federalreserve",
            "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20251210a.htm",
            "title": "Federal Reserve issues FOMC statement",
            "content_text": _CONTENT,
            "date_published": "2025-12-10T19:00:00Z",
            "fetched_at": "2025-12-10T19:01:00Z",
        }
    }


def test_build_rows_resolves_body_and_keeps_metadata():
    rows = sync_text.build_rows([_record()], _bodies())

    assert len(rows) == 1
    row = rows[0]
    assert row["doc_key"] == _BODY_ID
    assert row["doc_type"] == "statement"
    assert row["body"] == _CONTENT
    assert row["url"].endswith("monetary20251210a.htm")
    assert row["title"] == "Federal Reserve issues FOMC statement"
    assert row["published_ts"] == 1765393200  # 2025-12-10T19:00:00Z


def test_build_rows_skips_missing_body():
    assert sync_text.build_rows([_record()], {}) == []


def test_write_rows_is_idempotent(tmp_path):
    db = tmp_path / "core.db"
    rows = sync_text.build_rows([_record()], _bodies())

    assert sync_text.write_rows(db, rows) == 1
    assert sync_text.write_rows(db, rows) == 1

    conn = sqlite3.connect(db)
    try:
        count = conn.execute("SELECT COUNT(*) FROM mm_texts").fetchone()[0]
        body = conn.execute("SELECT body FROM mm_texts").fetchone()[0]
    finally:
        conn.close()
    assert count == 1
    assert body == _CONTENT
