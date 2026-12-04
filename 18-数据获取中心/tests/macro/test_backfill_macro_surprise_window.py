"""backfill_macro_surprise 增量刷新测试：--recent-days 只抓近 N 天，JSONL 历史不被截断。

背景：每日定时任务用增量口径刷新 actual，避免重抓 365 天周历；历史 JSONL 需保留。
"""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path

_BACKFILL = Path(__file__).resolve().parents[2] / "backfill" / "backfill_macro_surprise.py"


def _load():
    spec = importlib.util.spec_from_file_location("backfill_macro_surprise", _BACKFILL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_recent_days_overrides_start():
    mod = _load()
    start, end = mod._resolve_window("2025-01-01", "2026-12-02", 7, date(2026, 12, 4))
    assert start == date(2026, 11, 27)
    assert end == date(2026, 12, 4)


def test_explicit_range_without_recent_days():
    mod = _load()
    start, end = mod._resolve_window("2025-12-02", "2026-12-02", None, date(2026, 12, 4))
    assert start == date(2025, 12, 2)
    assert end == date(2026, 12, 2)


def test_merge_jsonl_preserves_history(tmp_path):
    mod = _load()
    path = tmp_path / "history.jsonl"
    old = [
        {"indicator": "cpi_mm", "release_date": "2025-01-15", "actual": 0.3},
        {"indicator": "nfp", "release_date": "2026-11-06", "actual": 165.0},
    ]
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in old) + "\n", encoding="utf-8"
    )
    merged = mod._merge_jsonl(
        path,
        [
            {"indicator": "nfp", "release_date": "2026-11-06", "actual": 170.0},
            {"indicator": "cpi_mm", "release_date": "2026-12-10", "actual": 0.2},
        ],
    )
    assert merged == 3
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    by_key = {(r["indicator"], r["release_date"]): r for r in rows}
    assert by_key[("nfp", "2026-11-06")]["actual"] == 170.0
    assert by_key[("cpi_mm", "2025-01-15")]["actual"] == 0.3
    assert ("cpi_mm", "2026-12-10") in by_key
