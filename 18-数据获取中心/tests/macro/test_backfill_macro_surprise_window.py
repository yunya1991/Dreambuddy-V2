"""backfill_macro_surprise 增量刷新测试：--recent-days 只抓近 N 天，JSONL 历史不被截断。

背景：每日定时任务用增量口径刷新 actual，避免重抓 365 天周历；历史 JSONL 需保留。
"""

from __future__ import annotations

import importlib.util
import json
import os
from datetime import date
from pathlib import Path

import pytest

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


def _monthly(end_year: int, end_month: int, values: list[float]) -> list[tuple[date, float]]:
    """从 end 月往前铺 len(values) 个月，返回升序 [(月份首日, 值)]。"""
    out: list[tuple[date, float]] = []
    year, month = end_year, end_month
    for value in reversed(values):
        out.append((date(year, month, 1), float(value)))
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    out.reverse()
    return out


def _patch_fred(monkeypatch, mod, *, latest_month=(2026, 11)):
    payems = _monthly(*latest_month, [159000.0, 159100.0, 159192.0])
    cpi = _monthly(*latest_month, [100.0 + i for i in range(14)])
    ppi = _monthly(*latest_month, [120.0 + i for i in range(14)])
    series = {"PAYEMS": payems, "CPIAUCSL": cpi, "PPIFIS": ppi}
    monkeypatch.setattr(mod, "_fetch_fred", lambda series_id: series[series_id])


def test_fred_fallback_computes_nfp_change_and_yoy(monkeypatch):
    mod = _load()
    _patch_fred(monkeypatch, mod)
    rows = {row["indicator"]: row for row in mod.build_fred_rows(date(2026, 12, 4))}
    assert rows["nfp"]["actual"] == 92.0  # 159192 - 159100
    assert rows["nfp"]["previous"] == 100.0
    assert rows["nfp"]["source"] == "fred"
    assert rows["nfp"]["forecast"] is None  # FRED 无预期，禁止编造
    # CPI：最新 113 / 去年同月 101 - 1 = 11.88%
    assert rows["cpi_yy"]["actual"] == pytest.approx(100.0 * (113.0 / 101.0 - 1.0), abs=1e-6)


def test_fred_fallback_skips_when_not_updated_to_previous_month(monkeypatch):
    mod = _load()
    # 最新月份仍是 2026-10（未公布 11 月）→ 不得用旧月份冒充本次发布
    _patch_fred(monkeypatch, mod, latest_month=(2026, 10))
    assert mod.build_fred_rows(date(2026, 12, 4)) == []


def test_prune_backups_keeps_newest(tmp_path):
    mod = _load()
    for index, stamp in enumerate((1_700_000_000, 1_700_000_100, 1_700_000_200), 1):
        path = tmp_path / f"dreambuddy_core.db.2026010{index}T000000Z.bak"
        path.write_text("x", encoding="utf-8")
        os.utime(path, (stamp, stamp))
    assert mod._prune_backups(tmp_path, keep=2) == 1
    remaining = sorted(path.name for path in tmp_path.glob("*.bak"))
    assert remaining == [
        "dreambuddy_core.db.20260102T000000Z.bak",
        "dreambuddy_core.db.20260103T000000Z.bak",
    ]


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
