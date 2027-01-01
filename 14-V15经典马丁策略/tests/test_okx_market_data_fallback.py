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
