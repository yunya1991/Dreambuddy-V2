"""P0-D D1 单测：CBOE GVZ/OVX（金/油 C2）+ Brent−WTI 价差（energy C6）。

不触网：解析器用固定文本，collector 用 monkeypatch 打桩端点。
"""

from __future__ import annotations

from datetime import datetime, timezone

from data_center.cli import backfill_asset_class_sources_to_dal as bf
from data_center.collectors.finance.cboe_vol_index_collector import (
    PRODUCTS,
    CboeVolIndexCollector,
)
from data_center.collectors.finance.energy_term_structure_collector import (
    SUB_CATEGORY,
    EnergyTermStructureCollector,
    build_spread_rows,
    parse_fred_pairs,
)
from data_center.collectors.finance.gdelt_timeline_collector import (
    PRODUCTS as PRODUCTS_NEWS,
)
from data_center.collectors.finance.gdelt_timeline_collector import (
    GdeltTimelineCollector,
)

_GVZ_CSV = "DATE,GVZ\n09/18/2009,22.620000\n12/15/2026,28.100000\n12/16/2026,29.340000\n"
_OVX_CSV = "DATE,OVX\n09/18/2009,41.670000\n12/16/2026,38.910000\n"

_WTI_CSV = "observation_date,DCOILWTICO\n2025-01-02,72.5\n2025-01-03,.\n2025-01-06,70.0\n"
_BRENT_CSV = "observation_date,DCOILBRENTEU\n2025-01-02,75.9\n2025-01-06,73.5\n2025-01-07,74.0\n"


def _epoch(y: int, m: int, d: int, hh: int, mm: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, tzinfo=timezone.utc).timestamp())


# ---------------------------------------------------------------------------
# CBOE GVZ / OVX
# ---------------------------------------------------------------------------


def test_cboe_vol_parse_csv_two_columns():
    rows = CboeVolIndexCollector._parse_csv(_GVZ_CSV)
    assert rows == [
        ("2009-09-18", 22.62),
        ("2026-12-15", 28.1),
        ("2026-12-16", 29.34),
    ]


def test_cboe_vol_parse_csv_ignores_non_positive_and_supports_iso_date():
    text = "DATE,OVX\n2026-12-15,0\n2026-12-16,38.91\n"
    assert CboeVolIndexCollector._parse_csv(text) == [("2026-12-16", 38.91)]


def test_cboe_vol_collector_history_and_latest(monkeypatch):
    payload = {"GVZ": _GVZ_CSV, "OVX": _OVX_CSV}
    monkeypatch.setattr(
        CboeVolIndexCollector, "_fetch_csv", staticmethod(lambda symbol: payload[symbol])
    )
    col = CboeVolIndexCollector()

    history = col.fetch({"product": "GVZ", "history": True})
    assert [r.sub_category for r in history] == ["CBOE_GVZ"] * 3
    assert history[-1].metrics == {"date": "2026-12-16", "close": 29.34}

    # 增量：每产品只落最新一个交易日
    latest = col.fetch({})
    assert [r.sub_category for r in latest] == ["CBOE_GVZ", "CBOE_OVX"]
    assert [r.metrics["date"] for r in latest] == ["2026-12-16", "2026-12-16"]


def test_cboe_vol_collector_fail_open(monkeypatch):
    def _boom(symbol: str) -> str:
        raise RuntimeError("network down")

    monkeypatch.setattr(CboeVolIndexCollector, "_fetch_csv", staticmethod(_boom))
    assert CboeVolIndexCollector().fetch({"history": True}) == []


def test_cboe_vol_rows_release_next_day_noon():
    rec = CboeVolIndexCollector._build_record(PRODUCTS["GVZ"], "2026-12-16", 29.34)
    rows = bf.cboe_vol_rows([rec])
    assert rows == [("cboe_vol", "CBOE_GVZ", "close", 29.34, _epoch(2026, 12, 17, 12))]


# ---------------------------------------------------------------------------
# Brent−WTI 价差
# ---------------------------------------------------------------------------


def test_parse_fred_pairs_skips_missing_values():
    assert parse_fred_pairs(_WTI_CSV) == {"2025-01-02": 72.5, "2025-01-06": 70.0}


def test_build_spread_rows_uses_intersection_only():
    wti = parse_fred_pairs(_WTI_CSV)
    brent = parse_fred_pairs(_BRENT_CSV)
    rows = build_spread_rows(wti, brent)
    # 2025-01-07 只有 Brent、2025-01-03 只有缺失值 → 都不进交集
    assert [r[0] for r in rows] == ["2025-01-02", "2025-01-06"]
    assert rows[0][1] == 3.4  # 75.9 - 72.5
    assert rows[1][1] == 3.5


def test_energy_collector_history_and_lineage(monkeypatch):
    monkeypatch.setattr(
        "data_center.collectors.finance.energy_term_structure_collector._fred_csv_text",
        lambda series_id: _WTI_CSV if series_id == "DCOILWTICO" else _BRENT_CSV,
    )
    col = EnergyTermStructureCollector()
    history = col.fetch({"history": True})
    assert len(history) == 2
    assert history[0].sub_category == SUB_CATEGORY
    assert history[0].metrics == {
        "date": "2025-01-02",
        "brent_wti_spread": 3.4,
        "brent_usd": 75.9,
        "wti_usd": 72.5,
    }
    assert history[0].raw["lineage"] == {
        "wti_first": "2025-01-02",
        "wti_last": "2025-01-06",
        "brent_first": "2025-01-02",
        "brent_last": "2025-01-07",
        "overlap_points": 2,
    }

    latest = col.fetch({})
    assert len(latest) == 1
    assert latest[0].metrics["date"] == "2025-01-06"


def test_energy_collector_fail_open(monkeypatch):
    def _boom(series_id: str) -> str:
        raise RuntimeError("fred down")

    monkeypatch.setattr(
        "data_center.collectors.finance.energy_term_structure_collector._fred_csv_text", _boom
    )
    assert EnergyTermStructureCollector().fetch({"history": True}) == []


def test_energy_ts_rows_release_next_day_noon():
    rec = EnergyTermStructureCollector._build_record(
        "2025-01-02",
        3.4,
        75.9,
        72.5,
        {"overlap_points": 2},
    )
    rows = bf.energy_ts_rows([rec])
    assert {r[2] for r in rows} == set(bf.ENERGY_TS_METRICS)
    assert {r[4] for r in rows} == {_epoch(2025, 1, 3, 12)}
    assert {r[1] for r in rows} == {"CL_BZ_SPREAD"}


# ---------------------------------------------------------------------------
# 调度注册
# ---------------------------------------------------------------------------


def test_scheduler_registers_p0d_tasks():
    from data_center.scheduler import CollectionScheduler

    tasks = {t.name: t for t in CollectionScheduler.default_tasks()}

    assert tasks["cboe_vol_index"].source == "cboe_vol"
    assert tasks["cboe_vol_index"].interval_sec == 21600
    assert tasks["energy_term_structure"].source == "energy_term_structure"
    assert tasks["energy_term_structure"].interval_sec == 86400
    # D2：GDELT 关键词时间线 24h 增量
    assert tasks["gdelt_timeline_news"].source == "gdelt_timeline"
    assert tasks["gdelt_timeline_news"].interval_sec == 86400
    assert tasks["gdelt_timeline_news"].params["days"] == 30


# ---------------------------------------------------------------------------
# GDELT 关键词时间线（W2）
# ---------------------------------------------------------------------------


def test_gdelt_timeline_parse_points():
    payload = {
        "timeline": [
            {
                "series": "Article Count",
                "data": [
                    {"date": "20230101T000000Z", "value": 715},
                    {"date": "20230102000000", "value": 1044},
                    {"date": "bad", "value": 1},
                    {"date": "20230103T000000Z", "value": None},
                ],
            }
        ]
    }
    assert GdeltTimelineCollector.parse_timeline(payload) == {
        "2023-01-01": 715.0,
        "2023-01-02": 1044.0,
    }


def test_gdelt_timeline_merges_count_and_tone(monkeypatch):
    counts = {"2023-01-01": 715.0, "2023-01-02": 1044.0}
    tones = {"2023-01-01": -1.25}

    def _fake_timeline(self, query, mode, start_text, end_text):
        return counts if mode == "timelinevolraw" else tones

    monkeypatch.setattr(GdeltTimelineCollector, "_timeline", _fake_timeline)
    monkeypatch.setattr(
        "data_center.collectors.finance.gdelt_timeline_collector.time.sleep", lambda *_: None
    )
    recs = GdeltTimelineCollector().fetch({"product": "GOLD", "history": True, "days": 10})
    assert [r.sub_category for r in recs] == ["GDELT_GOLD"] * 2
    assert recs[0].metrics == {"date": "2023-01-01", "article_count": 715.0, "avg_tone": -1.25}
    assert recs[1].metrics == {"date": "2023-01-02", "article_count": 1044.0}


def test_gdelt_timeline_fail_open(monkeypatch):
    monkeypatch.setattr(GdeltTimelineCollector, "_timeline", lambda self, *a, **k: {})
    monkeypatch.setattr(
        "data_center.collectors.finance.gdelt_timeline_collector.time.sleep", lambda *_: None
    )
    assert GdeltTimelineCollector().fetch({"product": "OIL", "history": True}) == []


def test_gdelt_timeline_rows_release_next_day_noon():
    rec = GdeltTimelineCollector._build_record(
        PRODUCTS_NEWS["COPPER"],
        {"date": "2026-12-16", "article_count": 812.0, "avg_tone": 0.4},
    )
    rows = bf.gdelt_news_rows([rec])
    assert {(r[0], r[1], r[2]) for r in rows} == {
        ("gdelt_timeline", "GDELT_COPPER", "article_count"),
        ("gdelt_timeline", "GDELT_COPPER", "avg_tone"),
    }
    assert {r[4] for r in rows} == {_epoch(2026, 12, 17, 12)}
