"""Deribit DVOL 路由 + OI 加权 PCR 测试（T2/T4）。"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from data_center.collectors.chain.deribit_options_collector import DeribitOptionsCollector

_CLOSED_MS = int(datetime(2024, 1, 2, tzinfo=timezone.utc).timestamp() * 1000)


def _bar(ts_ms: int, o: float, h: float, lo: float, c: float) -> list:
    return [ts_ms, o, h, lo, c]


def test_dvol_route_emits_closed_days_only(monkeypatch):
    col = DeribitOptionsCollector()
    now_ms = int(time.time() * 1000)
    bars = [
        _bar(_CLOSED_MS, 50.0, 55.0, 48.0, 52.5),
        _bar(now_ms, 60.0, 61.0, 59.0, 60.5),  # 当日未收盘 → 丢弃
    ]
    monkeypatch.setattr(col, "_get_dvol", lambda *a, **k: bars)

    recs = col.fetch({"route": "dvol", "currency": "BTC"})

    assert len(recs) == 1
    rec = recs[0]
    assert rec.source == "deribit"
    assert rec.sub_category == "deribit_dvol"
    assert rec.timestamp == "2024-01-02T23:59:59+00:00"
    assert rec.metrics["close"] == 52.5
    assert rec.metrics["open"] == 50.0
    assert rec.metrics["high"] == 55.0
    assert rec.metrics["low"] == 48.0


def test_dvol_route_fail_open_on_empty(monkeypatch):
    col = DeribitOptionsCollector()
    monkeypatch.setattr(col, "_get_dvol", lambda *a, **k: [])
    assert col.fetch({"route": "dvol"}) == []


def test_dvol_route_fail_open_on_exception(monkeypatch):
    col = DeribitOptionsCollector()

    def _boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(col, "_get_dvol", _boom)
    assert col.fetch({"route": "dvol"}) == []


def test_option_put_call_oi_ratio_is_oi_weighted(monkeypatch):
    """3 个 call（OI 10/20/30）+ 2 个 put（OI 60/60）：张数比 2/3 ≠ OI 比 120/60。"""
    summary = [
        {"instrument_name": "BTC-28JUN26-70000-C", "open_interest": 10.0, "volume": 1.0},
        {"instrument_name": "BTC-28JUN26-75000-C", "open_interest": 20.0, "volume": 1.0},
        {"instrument_name": "BTC-28JUN26-80000-C", "open_interest": 30.0, "volume": 1.0},
        {"instrument_name": "BTC-28JUN26-60000-P", "open_interest": 60.0, "volume": 1.0},
        {"instrument_name": "BTC-28JUN26-65000-P", "open_interest": 60.0, "volume": 1.0},
    ]
    col = DeribitOptionsCollector()
    monkeypatch.setattr(col, "_get_book_summary", lambda *a, **k: summary)
    monkeypatch.setattr(col, "_get_index_price", lambda *a, **k: 70000.0)

    rec = col.fetch({"currency": "BTC"})[0]

    assert rec.metrics["call_count"] == 3
    assert rec.metrics["put_count"] == 2
    # 旧口径（张数比）保留但 deprecated
    assert rec.metrics["put_call_ratio"] == round(2 / 3, 4)
    # 新口径：Σput OI / Σcall OI = 120 / 60
    assert rec.metrics["opt_put_call_oi_ratio"] == 2.0


def test_option_route_default_unchanged(monkeypatch):
    col = DeribitOptionsCollector()
    summary = [{"instrument_name": "BTC-28JUN26-70000-C", "open_interest": 5.0, "volume": 2.0}]
    monkeypatch.setattr(col, "_get_book_summary", lambda *a, **k: summary)
    monkeypatch.setattr(col, "_get_index_price", lambda *a, **k: 70000.0)

    rec = col.fetch({})[0]
    assert rec.sub_category == "options"
    assert "total_oi" in rec.metrics
