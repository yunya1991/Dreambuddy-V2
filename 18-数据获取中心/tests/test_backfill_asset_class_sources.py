"""多资产类别 own 源回填（P0-A）单测：发布点时间戳 + 指标白名单 + 幂等。

不触网：只测 records → mm_metrics 行的纯转换与写库幂等。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

from data_center.cli import backfill_asset_class_sources_to_dal as bf


def _rec(source: str, sub: str, metrics: dict) -> SimpleNamespace:
    return SimpleNamespace(source=source, sub_category=sub, metrics=metrics)


def _epoch(y: int, m: int, d: int, hh: int, mm: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, tzinfo=timezone.utc).timestamp())


def test_cot_rows_use_release_friday_and_drop_non_numeric():
    rec = _rec(
        "cftc",
        "GOLD_FUTURES_COMEX",
        {
            "market": "gold",  # 字符串丢弃
            "date": "2015-01-06",  # 周二持仓
            "noncomm_long": 100,
            "noncomm_short": 40,
            "noncomm_net": 60,
            "comm_long": 10,
            "comm_short": 5,
            "comm_net": 5,
            "open_interest": 500,
        },
    )
    rows = bf.cot_rows([rec], start_year=2015)
    assert len(rows) == 7
    assert {r[2] for r in rows} == set(bf.COT_METRICS)
    # 周二 + 3 天 = 周五 20:30Z（CFTC 发布点，而非持仓日，PIT 保守）
    assert {r[4] for r in rows} == {_epoch(2015, 1, 9, 20, 30)}
    assert {r[0] for r in rows} == {"cftc_cot"}
    assert all(r[1] == "GOLD_FUTURES_COMEX" for r in rows)


def test_cot_rows_respect_start_year():
    rec = _rec("cftc", "COPPER_FUTURES_COMEX", {"date": "2014-12-30", "open_interest": 1})
    assert bf.cot_rows([rec], start_year=2015) == []


def test_lme_rows_next_day_noon():
    rec = _rec(
        "westmetall_lme",
        "LME_COPPER_STOCK",
        {
            "asset": "XCU",  # 字符串丢弃
            "date": "2026-12-15",
            "stock": 165000.0,
            "cash_settlement": 11000.0,
            "three_month": 11050.5,
            "spread_3m_cash": 50.5,
        },
    )
    rows = bf.lme_rows([rec])
    assert len(rows) == 4
    assert {r[4] for r in rows} == {_epoch(2026, 12, 16, 12)}
    assert {r[0] for r in rows} == {"westmetall_lme"}


def test_wgc_rows_single_canonical_sub_category():
    rec = _rec(
        "gold_supply_demand",
        "q3_2026",
        {
            "quarter": "Q3 2026",  # 字符串丢弃
            "date": "2026-09-30",
            "total_supply": 1300.0,
            "central_banks": 220.0,
            "otc_and_other": 12.5,
        },
    )
    rows = bf.wgc_rows([rec], start_year=2015)
    # 季末 + 30 天发布滞后；统一 sub_category 以便成序列
    assert {r[4] for r in rows} == {_epoch(2026, 10, 30, 12)}
    assert {r[1] for r in rows} == {bf.WGC_SUB_CATEGORY}
    assert {r[2] for r in rows} == {"total_supply", "central_banks", "otc_and_other"}


def test_eia_rows_use_wpsr_release_wednesday():
    rec = _rec(
        "eia",
        "EIA_CRUDE_OIL_STOCKS",
        {"stocks_kbbl": 424555.0, "date": "2026-12-04"},  # 周五截止
    )
    rows = bf.eia_rows([rec])
    # 周五 + 5 天 = 下周三 15:30Z（WPSR 发布点）
    assert rows == [
        ("eia", "EIA_CRUDE_OIL_STOCKS", "stocks_kbbl", 424555.0, _epoch(2026, 12, 9, 15, 30))
    ]


def test_eia_weekly_parser_pairs_and_skips_empty_cells():
    from data_center.collectors.finance.eia_weekly_stocks_collector import (
        EiaWeeklyStocksCollector,
    )

    html = (
        "<tr><td class='B6'>&nbsp;&nbsp;1989-Oct</td>"
        "<td class='B5'>10/06&nbsp;</td><td class='B3'>318,394&nbsp;&nbsp;&nbsp;</td>"
        "<td class='B5'>10/13&nbsp;</td><td class='B3'>323,920&nbsp;&nbsp;&nbsp;</td>"
        "<td class='B5'>&nbsp;</td><td class='B3'>&nbsp;&nbsp;&nbsp;</td></tr>"
    )
    assert EiaWeeklyStocksCollector._parse_weekly(html) == [
        ("1989-10-06", 318394.0),
        ("1989-10-13", 323920.0),
    ]


def _tmp_db(tmp_path):
    db = tmp_path / "panel.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE mm_metrics (source TEXT NOT NULL, sub_category TEXT NOT NULL, "
        "metric_name TEXT NOT NULL, metric_value REAL, timestamp INTEGER NOT NULL, "
        "PRIMARY KEY (source, sub_category, metric_name, timestamp)) WITHOUT ROWID"
    )
    conn.commit()
    conn.close()
    return db


def test_apply_rows_is_idempotent_and_last_wins(tmp_path):
    db = _tmp_db(tmp_path)
    rows = [
        ("cftc_cot", "GOLD_FUTURES_COMEX", "open_interest", 500.0, 1700000000),
        ("cftc_cot", "GOLD_FUTURES_COMEX", "open_interest", 480.0, 1700000000),
        ("cftc_cot", "GOLD_FUTURES_COMEX", "noncomm_net", 60.0, 1700000000),
    ]
    first = bf.apply_rows(db, rows, backup=False, tag="test")
    second = bf.apply_rows(db, rows, backup=False, tag="test")
    assert first["cftc_cot:GOLD_FUTURES_COMEX"]["after"] == 2
    assert second["cftc_cot:GOLD_FUTURES_COMEX"]["after"] == 2
    conn = sqlite3.connect(db)
    try:
        value = conn.execute(
            "SELECT metric_value FROM mm_metrics WHERE metric_name='open_interest'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert value == 480.0  # 批内后写优先


def test_backup_slice_writes_only_affected_keys(tmp_path):
    db = _tmp_db(tmp_path)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO mm_metrics VALUES ('other','X','m',1.0,1700000000)")
    conn.execute(
        "INSERT INTO mm_metrics VALUES "
        "('cftc_cot','GOLD_FUTURES_COMEX','open_interest',1.0,1690000000)"
    )
    conn.commit()
    conn.close()
    rows = [("cftc_cot", "GOLD_FUTURES_COMEX", "open_interest", 500.0, 1700000000)]
    bf.apply_rows(db, rows, backup=True, tag="t", backup_slice=True)
    backup = sorted((tmp_path / "backups").glob("*.slice.*.db"))[0]
    conn = sqlite3.connect(backup)
    try:
        got = conn.execute("SELECT source, sub_category FROM mm_metrics").fetchall()
    finally:
        conn.close()
    assert got == [("cftc_cot", "GOLD_FUTURES_COMEX")]
