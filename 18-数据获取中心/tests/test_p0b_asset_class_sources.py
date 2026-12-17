"""P0-B 多资产类别 own 源单测：CBOE put/call、SEC companyfacts、GDELT 关键词扩展。

不触网：解析器用固定文本/固定 JSON，collector 用 monkeypatch 打桩端点。
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from data_center.cli import backfill_asset_class_sources_to_dal as bf
from data_center.collectors.finance.cboe_put_call_collector import CboePutCallCollector
from data_center.collectors.finance.sec_edgar_companyfacts_collector import (
    SecEdgarCompanyfactsCollector,
)

_CBOE_CSV = (
    "Volume and Put/Call Ratio data is compiled for the convenience of site visitors...\n"
    ", PRODUCT: TOTAL,,EXCHANGE: Cboe,\n"
    "DATE,CALLS,PUTS,TOTAL,P/C Ratio\n"
    "11/1/2006,1401036,1271445,2672481,0.91\n"
    "10/04/2019, 2175006, 2289715, 4464721, 1.05\n"
)

_CBOE_PAGE = (
    '<input type="text" value="16 December 2026"/>'
    '[{"\\"name\\":\\"TOTAL PUT/CALL RATIO\\",\\"value\\":\\"1.04\\"},'
    '{"\\"name\\":\\"INDEX PUT/CALL RATIO\\",\\"value\\":\\"1.15\\"},'
    '{"\\"name\\":\\"EQUITY PUT/CALL RATIO\\",\\"value\\":\\"0.67\\"}]'
)


def _epoch(y: int, m: int, d: int, hh: int, mm: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, tzinfo=timezone.utc).timestamp())


# ---------------------------------------------------------------------------
# CBOE
# ---------------------------------------------------------------------------


def test_cboe_csv_parser_handles_disclaimer_and_spaces():
    rows = CboePutCallCollector._parse_csv(_CBOE_CSV)
    assert [d for d, _ in rows] == ["2006-11-01", "2019-10-04"]
    assert rows[0][1] == {
        "calls": 1401036.0,
        "puts": 1271445.0,
        "total_volume": 2672481.0,
        "pc_ratio": 0.91,
    }
    # 后期行带空格仍可解析
    assert rows[-1][1]["pc_ratio"] == 1.05


def test_cboe_page_parser_extracts_date_and_ratios():
    day, ratios = CboePutCallCollector._parse_page(_CBOE_PAGE)
    assert day == "2026-12-16"
    assert ratios == {
        "TOTAL PUT/CALL RATIO": 1.04,
        "INDEX PUT/CALL RATIO": 1.15,
        "EQUITY PUT/CALL RATIO": 0.67,
    }


def test_cboe_non_trading_day_page_has_no_ratios():
    day, ratios = CboePutCallCollector._parse_page('<input value="13 December 2026"/>')
    assert day == "2026-12-13"
    assert ratios == {}


def test_cboe_collector_history_and_latest(monkeypatch):
    monkeypatch.setattr(CboePutCallCollector, "_fetch_csv", staticmethod(lambda key: _CBOE_CSV))
    monkeypatch.setattr(CboePutCallCollector, "_fetch_page", staticmethod(lambda day: _CBOE_PAGE))
    col = CboePutCallCollector()

    history = col.fetch({"history": True, "product": "index"})
    assert [r.sub_category for r in history] == ["CBOE_INDEX_PUT_CALL"] * 2
    assert [r.metrics["date"] for r in history] == ["2006-11-01", "2019-10-04"]

    latest = col.fetch({"product": "total", "date": "2026-12-16"})
    assert len(latest) == 1
    assert latest[0].sub_category == "CBOE_TOTAL_PUT_CALL"
    assert latest[0].metrics == {"date": "2026-12-16", "pc_ratio": 1.04}


def test_cboe_rows_release_next_day_noon():
    rec = CboePutCallCollector._build_record(
        {"sub_category": "CBOE_TOTAL_PUT_CALL"},
        "2019-10-04",
        {"calls": 1.0, "puts": 2.0, "total_volume": 3.0, "pc_ratio": 2.0},
    )
    rows = bf.cboe_rows([rec])
    assert len(rows) == 4
    assert {r[4] for r in rows} == {_epoch(2019, 10, 5, 12)}
    assert {r[2] for r in rows} == set(bf.CBOE_METRICS)


# ---------------------------------------------------------------------------
# SEC EDGAR
# ---------------------------------------------------------------------------


def _sec_entry(start: str, end: str, val: float, filed: str, form="10-Q", fp="Q1"):
    return {"start": start, "end": end, "val": val, "filed": filed, "form": form, "fp": fp}


def _sec_facts() -> dict:
    return {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            # Q1 两次披露（重述）→ 保留 filed 最新的 210
                            _sec_entry("2025-02-01", "2025-04-30", 200, "2025-06-01"),
                            _sec_entry("2025-02-01", "2025-04-30", 210, "2025-07-01"),
                            _sec_entry("2025-05-01", "2025-07-31", 250, "2025-09-01", fp="Q2"),
                            _sec_entry("2025-08-01", "2025-10-31", 300, "2025-12-01", fp="Q3"),
                            # FY2025 年度（10-K）→ Q4 = 1000 - (210+250+300)
                            _sec_entry(
                                "2025-02-01",
                                "2026-01-31",
                                1000,
                                "2026-03-01",
                                form="10-K",
                                fp="FY",
                            ),
                            # 更老的年度（无季度配对）不派生 Q4
                            _sec_entry(
                                "2019-02-01",
                                "2020-01-31",
                                500,
                                "2020-03-01",
                                form="10-K",
                                fp="FY",
                            ),
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            _sec_entry("2025-02-01", "2025-04-30", 42, "2025-07-01"),
                        ]
                    }
                },
            }
        }
    }


def test_sec_quarter_extraction_derives_q4_and_margins():
    quarters = SecEdgarCompanyfactsCollector()._quarter_metrics(_sec_facts())
    assert sorted(quarters) == [
        "2025-04-30",
        "2025-07-31",
        "2025-10-31",
        "2026-01-31",
    ]
    q1 = quarters["2025-04-30"]
    assert q1["revenue"] == 200.0  # 同季度保留**最早**申报（首次披露，PIT 快照）
    assert q1["net_income"] == 42.0
    assert q1["net_margin_pct"] == pytest.approx(21.0)
    q4 = quarters["2026-01-31"]
    assert q4["revenue"] == 250.0  # 1000 - (200+250+300)
    assert q4["fp"] == "Q4"
    assert q4["filed"] == "2026-03-01"


def test_sec_collector_latest_only_and_history(monkeypatch):
    monkeypatch.setattr(
        SecEdgarCompanyfactsCollector, "_fetch_facts", staticmethod(lambda cik: _sec_facts())
    )
    col = SecEdgarCompanyfactsCollector()

    latest = col.fetch({"symbol": "NVDA"})
    assert len(latest) == 1
    assert latest[0].sub_category == "SEC_FUNDAMENTALS_NVDA"
    assert latest[0].metrics["date"] == "2026-01-31"

    history = col.fetch({"symbol": "NVDA", "history": True})
    assert len(history) == 4

    assert col.fetch({"symbol": "UNKNOWN"}) == []


def test_sec_rows_release_after_filed_date():
    rec = SecEdgarCompanyfactsCollector._build_record(
        "NVDA",
        "2026-01-31",
        {
            "revenue": 1000.0,
            "net_income": 100.0,
            "net_margin_pct": 10.0,
            "filed": "2026-03-01",
            "form": "10-K",
            "fp": "FY",
        },
    )
    rows = bf.sec_rows([rec])
    assert {r[4] for r in rows} == {_epoch(2026, 3, 2, 12)}
    assert {r[2] for r in rows} == {"revenue", "net_income", "net_margin_pct"}
    assert {r[1] for r in rows} == {"SEC_FUNDAMENTALS_NVDA"}


def test_sec_rows_offset_quarters_sharing_filed_date():
    """同一申报日披露多期（10-K 分季度表）→ 分钟偏移，主键不互相覆盖。"""
    mk = SecEdgarCompanyfactsCollector._build_record
    records = [
        mk("MSFT", "2025-09-30", {"revenue": 300.0, "filed": "2025-10-29"}),
        mk("MSFT", "2025-06-30", {"revenue": 200.0, "filed": "2025-10-29"}),
    ]
    rows = bf.sec_rows(records)
    stamps = sorted({r[4] for r in rows})
    assert len(stamps) == 2
    assert stamps[1] - stamps[0] == 60  # 季度先后 → +1 分钟
    assert stamps[0] == _epoch(2025, 10, 30, 12)


# ---------------------------------------------------------------------------
# 调度注册 + GDELT label
# ---------------------------------------------------------------------------


def test_scheduler_registers_p0b_tasks():
    from data_center.scheduler import CollectionScheduler

    tasks = {t.name: t for t in CollectionScheduler.default_tasks()}

    assert tasks["cboe_put_call"].source == "cboe"
    assert tasks["cboe_put_call"].params == {}
    assert tasks["cboe_put_call"].interval_sec == 21600

    for symbol in ("NVDA", "AAPL", "MSFT", "TSLA", "GOOGL", "META"):
        task = tasks[f"sec_edgar_{symbol.lower()}"]
        assert task.source == "sec_edgar"
        assert task.params == {"symbol": symbol}
        assert task.interval_sec == 604800

    for label in ("gold", "copper", "oil", "equities"):
        task = tasks[f"gdelt_{label}"]
        assert task.source == "gdelt"
        assert task.params["label"] == label
        assert task.params["query"]

    # US500 的 COT 主合约
    assert tasks["cftc_cot_sp500"].params == {"market": "sp500"}


def test_gdelt_label_overrides_sub_category(monkeypatch):
    from data_center.collectors.news.gdelt_collector import GdeltCollector

    class _Resp:
        @staticmethod
        def json():
            return {"articles": [{"title": "Gold hits record", "url": "https://x"}]}

    monkeypatch.setattr(
        "data_center.collectors.news.gdelt_collector.requests.get",
        lambda *a, **k: _Resp(),
    )
    recs = GdeltCollector().fetch({"query": "gold price bullion", "label": "gold"})
    assert recs and recs[0].sub_category == "gold"
