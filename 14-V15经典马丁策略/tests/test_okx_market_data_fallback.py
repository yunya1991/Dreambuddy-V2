"""OKX K 线回退数据源与分页语义测试。"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import okx_market_data as omd  # noqa: E402


class _FakeResponse:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


def test_okx_swap_inst_id_and_interval_mapping():
    assert omd.to_okx_swap_inst_id("nvda") == "NVDA-USDT-SWAP"
    assert omd.to_okx_swap_inst_id("BTC-USDT-SWAP") == "BTC-USDT-SWAP"
    assert omd.to_okx_swap_inst_id("BTC-USDT") == "BTC-USDT-SWAP"
    assert omd.OKX_BAR_MAP["4h"] == "4H"
    assert omd.OKX_BAR_MAP["1d"] == "1D"
    assert omd.OKX_BAR_MAP["1w"] == "1W"


def test_parse_okx_candles_ascending_dedupes_by_timestamp():
    rows = [
        ["2000", "1", "3", "0.5", "2", "10"],
        ["1000", "1", "2", "0.8", "1.5", "11"],
        ["1000", "1", "2", "0.8", "1.5", "11"],
    ]
    parsed = omd.parse_okx_candles(rows)
    assert [x["t"] for x in parsed] == [1000, 2000]
    assert parsed[0] == {
        "t": 1000,
        "o": 1.0,
        "h": 2.0,
        "l": 0.8,
        "c": 1.5,
        "v": 11.0,
        "vol": 11.0,
    }


def test_fetch_okx_candles_paginates_earlier_using_oldest_timestamp():
    calls = []

    def fake_http_get(url, params, timeout):
        calls.append({"url": url, "params": dict(params), "timeout": timeout})
        after = params.get("after")
        if after is None:
            data = [
                ["4000", "4", "4", "4", "4", "1"],
                ["3000", "3", "3", "3", "3", "1"],
            ]
        elif after == "3000":
            data = [
                ["2000", "2", "2", "2", "2", "1"],
                ["1000", "1", "1", "1", "1", "1"],
            ]
        else:
            data = []
        return _FakeResponse({"code": "0", "data": data})

    candles = omd.fetch_okx_candles(
        "NVDA-USDT-SWAP",
        "4h",
        4,
        http_get=fake_http_get,
        page_size=2,
        request_interval=0,
    )

    assert [c["t"] for c in candles] == [1000, 2000, 3000, 4000]
    assert len(calls) == 2
    assert "after" not in calls[0]["params"]
    assert calls[0]["params"]["bar"] == "4H"
    assert calls[1]["params"]["after"] == "3000"
    assert calls[1]["params"]["bar"] == "4H"


def test_fetch_okx_candles_stops_when_oldest_cursor_does_not_move():
    calls = []

    def fake_http_get(url, params, timeout):
        calls.append(dict(params))
        # 错误实现会不断返回同一页；客户端必须靠唯一时间戳增长停滞止损。
        return _FakeResponse(
            {
                "code": "0",
                "data": [
                    ["2000", "2", "2", "2", "2", "1"],
                    ["1000", "1", "1", "1", "1", "1"],
                ],
            }
        )

    candles = omd.fetch_okx_candles(
        "NVDA-USDT-SWAP",
        "4h",
        1500,
        http_get=fake_http_get,
        page_size=2,
        max_pages=10,
        request_interval=0,
    )
    assert [c["t"] for c in candles] == [1000, 2000]
    assert len(calls) == 2


def test_fetch_klines_with_okx_fallback_prefers_primary():
    okx_calls = []

    def primary(coin, interval, limit):
        return [{"t": 1, "c": 100}]

    def okx(inst_id, interval, limit):
        okx_calls.append((inst_id, interval, limit))
        return [{"t": 2, "c": 200}]

    rows, source = omd.fetch_klines_with_okx_fallback(
        "BTC", "4h", 10, primary_fetch=primary, okx_fetch=okx
    )
    assert source == "hyperliquid"
    assert rows == [{"t": 1, "c": 100}]
    assert okx_calls == []


def test_fetch_klines_with_okx_fallback_uses_okx_on_empty_primary():
    def primary(coin, interval, limit):
        return []

    def okx(inst_id, interval, limit):
        assert inst_id == "NVDA-USDT-SWAP"
        assert interval == "4h"
        assert limit == 400
        return [{"t": 2, "c": 200}]

    rows, source = omd.fetch_klines_with_okx_fallback(
        "NVDA", "4h", 400, primary_fetch=primary, okx_fetch=okx
    )
    assert source == "okx"
    assert rows == [{"t": 2, "c": 200}]


def test_fetch_market_snapshot_builds_timeframes_and_sources():
    calls = []

    def primary(coin, interval, limit):
        calls.append((coin, interval, limit))
        return [] if interval != "4h" else [{"t": 1}]

    def okx(inst_id, interval, limit):
        return [{"t": 2, "c": 1}] if interval == "1d" else []

    data, sources = omd.fetch_market_snapshot(
        "NVDA",
        (("4h", 1500), ("1d", 400), ("1w", 200)),
        primary_fetch=primary,
        okx_fetch=okx,
    )

    assert data["4h"] == [{"t": 1}]
    assert data["1d"] == [{"t": 2, "c": 1}]
    assert data["1w"] == []
    assert sources == {"4h": "hyperliquid", "1d": "okx", "1w": "unavailable"}
    assert calls == [
        ("NVDA", "4h", 1500),
        ("NVDA", "1d", 400),
        ("NVDA", "1w", 200),
    ]


def test_fetch_klines_with_okx_fallback_returns_empty_source_when_both_empty():
    rows, source = omd.fetch_klines_with_okx_fallback(
        "UNKNOWN",
        "1d",
        10,
        primary_fetch=lambda *a: [],
        okx_fetch=lambda *a: [],
    )
    assert rows == []
    assert source == "unavailable"


def test_okx_index_inst_id_and_endpoint_fetch():
    assert omd.to_okx_index_inst_id("PANW-USDT-SWAP") == "PANW-USD"
    assert omd.to_okx_index_inst_id("btc") == "BTC-USD"

    calls = []

    def fake_http_get(url, params, timeout):
        calls.append({"url": url, "params": dict(params)})
        return _FakeResponse(
            {
                "code": "0",
                "data": [["2000", "1", "2", "0.5", "1.5"], ["1000", "1", "2", "0.8", "1"]],
            }
        )

    rows = omd.fetch_okx_index_candles(
        "PANW-USDT-SWAP",
        "1d",
        120,
        http_get=fake_http_get,
        page_size=100,
        request_interval=0,
    )

    assert [r["t"] for r in rows] == [1000, 2000]
    assert calls[0]["url"] == omd.OKX_INDEX_CANDLES_URL
    assert calls[0]["params"]["instId"] == "PANW-USD"
    assert calls[0]["params"]["bar"] == "1D"


def test_index_history_required_thresholds():
    assert omd.index_history_required([{}] * 72, [{}] * 11) is True
    # 120 仅是区间窗口；锚点 lookback 默认 180，因此 150 根仍需补长历史。
    assert omd.index_history_required([{}] * 150, [{}] * 30) is True
    assert omd.index_history_required([{}] * 200, [{}] * 30) is False
    assert omd.index_history_required([{}] * 200, [{}] * 10) is True
    # 最后一根未收盘 K 线需预留 1 根：180 根原始日 K 仍会请求指数源。
    assert omd.index_history_required([{}] * 180, [{}] * 21) is True
    assert omd.index_history_required([{}] * 181, [{}] * 21) is False


def test_fetch_risk_index_bundle_only_when_swap_history_short():
    daily_calls = []
    weekly_calls = []

    def daily_fetch(inst, interval, limit):
        daily_calls.append((inst, interval, limit))
        return [{"t": 1}] * 130

    def weekly_fetch(inst, interval, limit):
        weekly_calls.append((inst, interval, limit))
        return [{"t": 2}] * 30

    bundle = omd.fetch_risk_index_candle_bundle(
        "PANW",
        swap_daily=[{}] * 72,
        swap_weekly=[{}] * 11,
        daily_fetch=daily_fetch,
        weekly_fetch=weekly_fetch,
    )

    assert bundle["index_daily_candles"] == [{"t": 1}] * 130
    assert bundle["index_weekly_candles"] == [{"t": 2}] * 30
    assert bundle["index_fetch_attempted"] is True
    assert daily_calls[0][:2] == ("PANW-USD", "1d")
    assert weekly_calls[0][:2] == ("PANW-USD", "1w")

    skipped = omd.fetch_risk_index_candle_bundle(
        "BTC",
        swap_daily=[{}] * 200,
        swap_weekly=[{}] * 30,
        daily_fetch=daily_fetch,
        weekly_fetch=weekly_fetch,
    )
    assert skipped["index_daily_candles"] is None
    assert skipped["index_weekly_candles"] is None
    assert skipped["index_fetch_attempted"] is False


def test_fetch_risk_index_bundle_keeps_empty_result_on_failure():
    bundle = omd.fetch_risk_index_candle_bundle(
        "PANW",
        swap_daily=[{}] * 72,
        swap_weekly=[],
        daily_fetch=lambda *a, **k: [],
        weekly_fetch=lambda *a, **k: [],
    )
    assert bundle["index_daily_candles"] == []
    assert bundle["index_weekly_candles"] == []
    assert bundle["index_fetch_attempted"] is True


def test_fetch_risk_index_bundle_catches_fetch_exceptions_independently():
    def raise_daily(*args, **kwargs):
        raise RuntimeError("51001 index not listed")

    def weekly_ok(*args, **kwargs):
        return [{"t": 2}] * 30

    bundle = omd.fetch_risk_index_candle_bundle(
        "BADCOIN",
        swap_daily=[{}] * 72,
        swap_weekly=[],
        daily_fetch=raise_daily,
        weekly_fetch=weekly_ok,
    )

    assert bundle["index_daily_candles"] == []
    assert bundle["index_weekly_candles"] == [{"t": 2}] * 30
    assert bundle["index_fetch_attempted"] is True
    assert bundle["index_fetch_errors"]["daily"]

    def raise_weekly(*args, **kwargs):
        raise TimeoutError("weekly timeout")

    bundle2 = omd.fetch_risk_index_candle_bundle(
        "PANW",
        swap_daily=[{}] * 72,
        swap_weekly=[],
        daily_fetch=lambda *a, **k: [{"t": 1}] * 130,
        weekly_fetch=raise_weekly,
    )
    assert bundle2["index_daily_candles"] == [{"t": 1}] * 130
    assert bundle2["index_weekly_candles"] == []
    assert bundle2["index_fetch_errors"]["weekly"]
