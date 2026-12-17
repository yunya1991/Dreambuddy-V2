"""18 域跨资产采集扩展回归测试（2026-12-05）。

覆盖：
  - CFTC COT 商品参数化（gold/silver/platinum/palladium/copper/wti/natgas）
  - farside ETF 解析（多表选择、Total 行剔除、ETH 独立 sub_category、按日幂等）
  - scheduler 新增任务（商品 COT / ETH ETF / 库存 FRED / 黄金供需）
"""

from __future__ import annotations

from data_center.collectors.chain.gold_supply_demand_collector import (
    GoldSupplyDemandCollector,
)
from data_center.collectors.finance.cftc_cot_collector import _MARKETS, CftcCotCollector
from data_center.collectors.finance.etf_flow_collector import EtfFlowCollector
from data_center.collectors.finance.westmetall_lme_collector import (
    _METALS,
    WestmetallLmeCollector,
)
from data_center.core.dispatcher import DataCenter
from data_center.scheduler import CollectionScheduler

# ---------------------------------------------------------------------------
# CFTC COT
# ---------------------------------------------------------------------------


def _cot_row(exchange: str, contract: str, date: str = "2026-12-01", oi: int = 500) -> dict:
    return {
        "market_and_exchange_names": exchange,
        "contract_market_name": contract,
        "report_date_as_yyyy_mm_dd": f"{date}T00:00:00.000",
        "noncomm_positions_long_all": "100",
        "noncomm_positions_short_all": "40",
        "comm_positions_long_all": "30",
        "comm_positions_short_all": "70",
        "open_interest_all": str(oi),
    }


def test_cftc_gold_picks_main_contract_not_micro():
    rows = [
        _cot_row("GOLD - COMMODITY EXCHANGE INC.", "GOLD"),
        _cot_row("MICRO GOLD - COMMODITY EXCHANGE INC.", "MICRO GOLD", oi=9),
    ]
    recs = CftcCotCollector._build_records(rows, "gold", _MARKETS["gold"])

    assert len(recs) == 1
    assert recs[0].sub_category == "GOLD_FUTURES_COMEX"
    assert recs[0].metrics["noncomm_net"] == 60
    assert recs[0].metrics["open_interest"] == 500
    assert recs[0].metrics["date"] == "2026-12-01"


def test_cftc_natgas_uses_nyme_contract():
    rows = [
        _cot_row("NAT GAS NYME - NEW YORK MERCANTILE EXCHANGE", "NAT GAS NYME"),
        _cot_row("HENRY HUB - NEW YORK MERCANTILE EXCHANGE", "HENRY HUB", oi=7),
    ]
    recs = CftcCotCollector._build_records(rows, "natgas", _MARKETS["natgas"])

    assert len(recs) == 1
    assert recs[0].sub_category == "NAT_GAS_FUTURES_NYMEX"


def test_cftc_history_flag_keeps_all_report_periods():
    rows = [_cot_row("GOLD - COMMODITY EXCHANGE INC.", "GOLD", "2026-12-02")]
    rows.append(_cot_row("GOLD - COMMODITY EXCHANGE INC.", "GOLD", "2026-12-09"))
    records = CftcCotCollector._build_records(rows, "gold", _MARKETS["gold"], latest_only=False)
    assert len(records) == 2
    assert {r.metrics["date"] for r in records} == {"2026-12-02", "2026-12-09"}


def test_cftc_platinum_and_palladium_history_keep_report_dates(monkeypatch):
    expected = {
        "platinum": "PLATINUM_FUTURES_NYMEX",
        "palladium": "PALLADIUM_FUTURES_NYMEX",
    }
    for market, sub_category in expected.items():
        contract = market.upper()
        rows = [
            _cot_row(
                f"{contract} - NEW YORK MERCANTILE EXCHANGE",
                contract,
                date="2026-12-08",
            ),
            _cot_row(
                f"{contract} - NEW YORK MERCANTILE EXCHANGE",
                contract,
                date="2026-12-01",
                oi=450,
            ),
        ]
        monkeypatch.setattr(
            CftcCotCollector,
            "_fetch_rows",
            staticmethod(lambda _limit, _commodity, rows=rows: rows),
        )
        recs = CftcCotCollector().fetch({"market": market, "history": True})

        assert len(recs) == 2
        assert {rec.sub_category for rec in recs} == {sub_category}
        assert [rec.metrics["date"] for rec in recs] == ["2026-12-08", "2026-12-01"]


def test_valuation_backfill_plan_includes_platinum_and_palladium_cot():
    from data_center.scripts.backfill_valuation_inputs import build_plan

    plan = build_plan(["cot"])
    targets = {item["target"] for item in plan}
    assert {"platinum", "palladium"} <= targets
    for item in plan:
        if item["target"] in {"platinum", "palladium"}:
            assert item["params"] == {"market": item["target"], "history": True}


def test_cftc_unknown_market_returns_empty_without_network():
    assert CftcCotCollector().fetch({"market": "not_a_market"}) == []


# ---------------------------------------------------------------------------
# ETF flow
# ---------------------------------------------------------------------------

_ETF_HTML = """
<html><body>
<table>
  <tr><th>Date</th><th>Total</th></tr>
  <tr><td>2026-12-04</td><td>0</td></tr>
</table>
<table>
  <tr><th>Date</th><th>IBIT</th><th>FBTC</th><th>Total</th></tr>
  <tr><td>2026-12-03</td><td>10</td><td>-5</td><td>5</td></tr>
  <tr><td>2026-12-04</td><td>20</td><td>-</td><td>20</td></tr>
  <tr><td>Total</td><td>30</td><td>-5</td><td>25</td></tr>
</table>
</body></html>
"""


def test_etf_parse_prefers_largest_table_and_skips_total_row():
    items = EtfFlowCollector()._parse_html(_ETF_HTML)

    # 汇总表被丢弃；Total 行被剔除；'-' 视为 0 流量
    assert [i["date"] for i in items] == ["2026-12-03", "2026-12-04"]
    assert items[-1]["IBIT"] == 20
    assert items[-1]["FBTC"] == 0
    assert "Total" not in items[-1]


def test_etf_eth_uses_independent_sub_category_and_date():
    items = EtfFlowCollector()._parse_html(_ETF_HTML)
    rec = EtfFlowCollector()._build_records(items, "ETH")[0]

    assert rec.sub_category == "etf_flow_eth"
    assert rec.metrics["asset"] == "ETH"
    assert rec.metrics["total_flow"] == 20
    # date 进入 metrics 才能让 finance 去重键按日幂等
    assert rec.metrics["date"] == "2026-12-04"


_ETF_MD = """Title: Farside Investors

| Date | IBIT | FBTC | Total |
| --- | --- | --- | --- |
|  |
| 03 Dec 2026 | (95.1) | 10.0 | (85.1) |
| 04 Dec 2026 | 20.0 | - | 20.0 |
| Total | (75.1) | 10.0 | (65.1) |
"""


def test_etf_markdown_fallback_parses_parenthesised_outflows():
    items = EtfFlowCollector()._parse_markdown(_ETF_MD)

    assert [i["date"] for i in items] == ["03 Dec 2026", "04 Dec 2026"]
    assert items[0]["IBIT"] == -95.1  # (x) 视为流出
    assert items[1]["FBTC"] == 0.0
    assert "Total" not in items[-1]

    rec = EtfFlowCollector()._build_records(items, "BTC")[0]
    assert rec.metrics["date"] == "04 Dec 2026"
    assert rec.metrics["total_flow"] == 20.0


# ---------------------------------------------------------------------------
# Gold supply & demand
# ---------------------------------------------------------------------------


def test_gold_supply_demand_drops_none_and_sets_quarter_end_date(monkeypatch):
    collector = GoldSupplyDemandCollector()
    monkeypatch.setattr(collector, "_detect_latest_quarter", lambda: (3, 2026))
    monkeypatch.setattr(collector, "_fetch_section", lambda q, y, section: {"Total supply": 1.0})
    monkeypatch.setattr(
        collector,
        "_aggregate",
        lambda data, q, y: {"quarter": "Q3 2026", "total_supply": 100.0, "gold_etfs": None},
    )

    rec = collector.fetch({})[0]

    assert rec.category == "finance"
    assert rec.sub_category == "q3_2026"
    assert "gold_etfs" not in rec.metrics  # None 已剔除，否则契约校验失败
    assert rec.metrics["date"] == "2026-09-30"


def test_gold_supply_demand_registered():
    assert ("finance", "gold_supply_demand") in set(DataCenter().list_collectors())


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------


def test_scheduler_includes_new_cross_asset_tasks():
    tasks = {t.name: t for t in CollectionScheduler.default_tasks()}

    for market in ("gold", "silver", "platinum", "palladium", "copper", "wti", "natgas"):
        task = tasks[f"cftc_cot_{market}"]
        assert task.source == "cftc_cot"
        assert task.params == {"market": market}
        assert task.interval_sec == 86400

    eth = tasks["etf_flow_eth"]
    assert eth.source == "etf_flow"
    assert eth.params["asset"] == "ETH"

    # 2026-12-17：FRED 同 id 序列已下线（fredgraph.csv 404），改采 EIA 官方周表
    for series in ("wcestus1", "wgtstus1"):
        task = tasks[f"eia_{series}"]
        assert task.source == "eia"
        assert task.params["series"] == series.upper()

    assert tasks["gold_supply_demand"].category == "finance"
    assert tasks["westmetall_lme"].source == "westmetall_lme"

    # CME/NYMEX 商品期货（Yahoo 连续合约代理）
    for sym in ("si=f", "hg=f", "ng=f", "bz=f"):
        assert tasks[f"yfinance_{sym.replace('=', '_')}"].params["symbol"] == sym.upper()


# ---------------------------------------------------------------------------
# LME 库存
# ---------------------------------------------------------------------------

_LME_HTML = """
<table><thead><tr>
<th>date</th><th>LME Copper stock</th>
<th>LME Copper Cash-Settlement</th><th>LME Copper 3-month</th>
</tr></thead><tbody>
<tr><td>04. December 2026</td><td>343,825</td><td>12,106.50</td><td>12,175.00</td></tr>
<tr class="shaded"><th>date</th><th>LME Copper stock</th><th>cash</th><th>3m</th></tr>
<tr><td>03. December 2026</td><td>347,525</td><td>12,276.50</td><td>12,322.00</td></tr>
</tbody></table>
"""


def test_westmetall_parse_latest_row_and_spread():
    row = WestmetallLmeCollector._parse_latest(_LME_HTML)

    assert row == {
        "date": "2026-12-04",
        "stock": 343825.0,
        "cash_settlement": 12106.5,
        "three_month": 12175.0,
    }

    rec = WestmetallLmeCollector._build_record(_METALS["cu"], row)

    assert rec.sub_category == "LME_COPPER_STOCK"
    assert rec.metrics["spread_3m_cash"] == 68.5  # contango
    assert rec.metrics["date"] == "2026-12-04"


def test_westmetall_history_parser_keeps_multiple_rows():
    rows = WestmetallLmeCollector._parse_history(_LME_HTML)
    assert [row["date"] for row in rows] == ["2026-12-04", "2026-12-03"]
    assert rows[1]["stock"] == 347_525.0


def test_westmetall_registered():
    assert ("finance", "westmetall_lme") in set(DataCenter().list_collectors())
