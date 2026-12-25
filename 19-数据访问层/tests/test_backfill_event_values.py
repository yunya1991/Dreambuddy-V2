# -*- coding: utf-8 -*-
"""29 event_results JSONL → 19 mm_events.actual/previous 回填测试。"""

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


backfill = _load("backfill_event_values")

_DDL = (
    "CREATE TABLE mm_events (event_id TEXT PRIMARY KEY, event_time INTEGER, event_type TEXT, "
    "subtype TEXT, source TEXT, title TEXT, symbols TEXT, confidence REAL, quality TEXT, "
    "expected REAL, previous REAL, actual REAL, surprise REAL)"
)


def _write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    return path


def _make_db(path: Path, rows: list[tuple]) -> Path:
    conn = sqlite3.connect(path)
    conn.execute(_DDL)
    conn.executemany(
        "INSERT INTO mm_events (event_id, event_time, event_type) VALUES (?, ?, ?)", rows
    )
    conn.commit()
    conn.close()
    return path


def _row(event_id: str, event_type: str, release_at: str, actual: float, status="ok") -> dict:
    return {
        "event_id": event_id,
        "event_type": event_type,
        "release_at": release_at,
        "actual": actual,
        "status": status,
        "source": "test",
    }


def test_previous_derived_within_same_type(tmp_path):
    jsonl = _write_jsonl(
        tmp_path / "r.jsonl",
        [
            _row("c1", "cpi", "2026-01-15T13:30:00+00:00", 3.0),
            _row("c2", "cpi", "2026-02-12T13:30:00+00:00", 3.2),
            _row("n1", "nfp", "2026-01-09T13:30:00+00:00", 150.0),
        ],
    )
    rows = backfill.attach_previous(backfill.load_results(jsonl, {"cpi", "nfp", "fomc"}))
    by_id = {r["event_id"]: r for r in rows}
    assert by_id["c1"]["previous"] is None
    assert by_id["c2"]["previous"] == 3.0
    # 不同类型不串上一期
    assert by_id["n1"]["previous"] is None


def test_backfill_fills_only_null_and_is_idempotent(tmp_path):
    db = _make_db(
        tmp_path / "core.db",
        [("c1", 1760000000, "cpi"), ("c2", 1761000000, "cpi"), ("n1", 1761100000, "nfp")],
    )
    # c2 已有 actual（与权威值同口径，先前已写入），不得被覆盖，但 previous 允许补
    conn = sqlite3.connect(db)
    conn.execute("UPDATE mm_events SET actual = 3.2 WHERE event_id = 'c2'")
    conn.commit()
    conn.close()
    jsonl = _write_jsonl(
        tmp_path / "r.jsonl",
        [
            _row("c1", "cpi", "2026-01-15T13:30:00+00:00", 3.0),
            _row("c2", "cpi", "2026-02-12T13:30:00+00:00", 3.2),
            _row("missing", "nfp", "2026-03-06T13:30:00+00:00", 120.0),
            _row("n1", "nfp", "2026-03-07T13:30:00+00:00", 130.0, status="missing"),
        ],
    )
    first = backfill.backfill(jsonl, db, {"cpi", "nfp", "fomc"})
    assert first["ok"] is True
    assert first["updated_actual"] == 1  # 只有 c1
    assert first["updated_previous"] == 1  # c2 的 previous 为空 → 补为 c1 的 3.0
    assert first["skipped_no_row"] == 1

    conn = sqlite3.connect(db)
    got = dict(conn.execute("SELECT event_id, actual FROM mm_events").fetchall())
    prev_c2 = conn.execute("SELECT previous FROM mm_events WHERE event_id='c2'").fetchone()[0]
    conn.close()
    assert got["c1"] == 3.0
    assert got["c2"] == 3.2  # 不覆盖
    # c2 的 previous 允许补（上一期 c1 的 3.0），与 actual 是否已存在无关
    assert prev_c2 == 3.0

    second = backfill.backfill(jsonl, db, {"cpi", "nfp", "fomc"})
    assert second["updated_actual"] == 0
    assert second["updated_previous"] == 0


def test_dry_run_does_not_write(tmp_path):
    db = _make_db(tmp_path / "core.db", [("c1", 1760000000, "cpi")])
    jsonl = _write_jsonl(
        tmp_path / "r.jsonl", [_row("c1", "cpi", "2026-01-15T13:30:00+00:00", 3.0)]
    )
    result = backfill.backfill(jsonl, db, {"cpi"}, dry_run=True)
    assert result["updated_actual"] == 1
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT actual FROM mm_events WHERE event_id='c1'").fetchone()[0] is None
    conn.close()


def test_unit_mismatch_skips_row(tmp_path):
    """存量 actual 是 legacy MoM（0.4），权威值 YoY（3.4）→ 整行不动，不拼混口径。"""
    db = _make_db(tmp_path / "core.db", [("c1", 1760000000, "cpi")])
    conn = sqlite3.connect(db)
    conn.execute("UPDATE mm_events SET actual = 0.4 WHERE event_id = 'c1'")
    conn.commit()
    conn.close()
    jsonl = _write_jsonl(
        tmp_path / "r.jsonl",
        [
            _row("c0", "cpi", "2025-12-10T13:30:00+00:00", 3.1),
            _row("c1", "cpi", "2026-01-15T13:30:00+00:00", 3.4),
        ],
    )
    result = backfill.backfill(jsonl, db, {"cpi"})
    assert result["skipped_unit_mismatch"] == 1
    assert result["updated_previous"] == 0
    conn = sqlite3.connect(db)
    assert conn.execute(
        "SELECT actual, previous FROM mm_events WHERE event_id='c1'"
    ).fetchone() == (
        0.4,
        None,
    )
    conn.close()


def test_missing_files_are_reported(tmp_path):
    assert backfill.backfill(tmp_path / "nope.jsonl", tmp_path / "nope.db")["ok"] is False
