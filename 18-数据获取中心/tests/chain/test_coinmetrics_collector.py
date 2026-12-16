"""Coin Metrics 长历史市值采集器测试（P0-B）。

覆盖：
* mcap_hist 路由写入独立子类 ``mcap_hist_<coin_id>``，绝不写 ``chart_<coin_id>``；
* 分页（next_page_url）合并、日期去重与排序；
* 未登记资产（SOL 无社区 API 权限）不发请求；
* HTTP 403 / 空数据 fail-open 返回空列表。
"""

import pytest
from data_center.core.contract import DataRecord

COINMETRICS_MOD = "data_center.collectors.chain.coinmetrics_collector.requests"


class _Resp:
    def __init__(self, json_body, status_code=200, ok=True):
        self._json = json_body
        self.status_code = status_code
        self.ok = ok

    def json(self):
        return self._json


def _page(rows, next_url=None):
    body = {"data": rows}
    if next_url:
        body["next_page_url"] = next_url
    return body


def test_mcap_hist_route_writes_dedicated_sub_category(mocker):
    from data_center.collectors.chain.coinmetrics_collector import CoinMetricsCollector

    m = mocker.patch(COINMETRICS_MOD)
    m.get.return_value = _Resp(
        _page(
            [
                {
                    "asset": "uni",
                    "time": "2020-09-18T00:00:00.000000000Z",
                    "CapMrktCurUSD": "6995452038.24",
                },
                {
                    "asset": "uni",
                    "time": "2020-09-19T00:00:00.000000000Z",
                    "CapMrktCurUSD": "7100000000.0",
                },
            ]
        )
    )

    records = CoinMetricsCollector().fetch({"route": "mcap_hist", "coin_id": "uniswap"})

    assert len(records) == 1
    record = records[0]
    assert isinstance(record, DataRecord)
    assert record.source == "coinmetrics"
    assert record.category == "coin"
    assert record.sub_category == "mcap_hist_uniswap"
    assert record.sub_category != "chart_uniswap"
    assert record.metrics["points"] == 2
    assert record.timeseries[0] == {
        "date": "2020-09-18",
        "market_cap": pytest.approx(6995452038.24),
    }
    url = m.get.call_args[0][0]
    assert "assets=uni" in url
    assert "CapMrktCurUSD" in url


def test_mcap_hist_follows_next_page_and_sorts(mocker):
    from data_center.collectors.chain.coinmetrics_collector import CoinMetricsCollector

    m = mocker.patch(COINMETRICS_MOD)
    m.get.side_effect = [
        _Resp(
            _page(
                [{"time": "2020-09-19T00:00:00.000000000Z", "CapMrktCurUSD": "2.0"}],
                next_url="https://example.test/page2",
            )
        ),
        _Resp(_page([{"time": "2020-09-18T00:00:00.000000000Z", "CapMrktCurUSD": "1.0"}])),
    ]

    records = CoinMetricsCollector().fetch({"route": "mcap_hist", "coin_id": "bitcoin"})

    assert len(records) == 1
    assert [point["date"] for point in records[0].timeseries] == ["2020-09-18", "2020-09-19"]
    assert m.get.call_args_list[1][0][0] == "https://example.test/page2"


def test_mcap_hist_skips_unsupported_asset_without_network(mocker):
    from data_center.collectors.chain.coinmetrics_collector import CoinMetricsCollector

    m = mocker.patch(COINMETRICS_MOD)

    records = CoinMetricsCollector().fetch({"route": "mcap_hist", "coin_id": "solana"})

    assert records == []
    m.get.assert_not_called()


def test_mcap_hist_fail_open_on_http_error(mocker):
    from data_center.collectors.chain.coinmetrics_collector import CoinMetricsCollector

    m = mocker.patch(COINMETRICS_MOD)
    m.get.return_value = _Resp({}, status_code=403, ok=False)

    assert CoinMetricsCollector().fetch({"route": "mcap_hist", "coin_id": "aave"}) == []


def test_mcap_hist_empty_payload_returns_empty(mocker):
    from data_center.collectors.chain.coinmetrics_collector import CoinMetricsCollector

    m = mocker.patch(COINMETRICS_MOD)
    m.get.return_value = _Resp(_page([]))

    assert CoinMetricsCollector().fetch({"route": "mcap_hist", "coin_id": "aave"}) == []


def test_unknown_route_returns_empty(mocker):
    from data_center.collectors.chain.coinmetrics_collector import CoinMetricsCollector

    m = mocker.patch(COINMETRICS_MOD)

    assert CoinMetricsCollector().fetch({"route": "other"}) == []
    m.get.assert_not_called()


def test_backfill_plan_limits_mcap_hist_to_registered_coins():
    from data_center.scripts.backfill_valuation_inputs import build_plan

    plan = build_plan(["mcap_hist"], protocols=["UNI", "AAVE"])

    assert plan == [
        {
            "task": "mcap_hist",
            "target": "UNI",
            "params": {"route": "mcap_hist", "coin_id": "uniswap"},
        },
        {
            "task": "mcap_hist",
            "target": "AAVE",
            "params": {"route": "mcap_hist", "coin_id": "aave"},
        },
    ]
    # SOL 无社区 API 权限，不得出现在计划里
    assert all(item["target"] != "SOL" for item in build_plan(["mcap_hist"]))
