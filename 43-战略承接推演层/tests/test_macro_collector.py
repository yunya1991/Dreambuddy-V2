# -*- coding: utf-8 -*-
"""E1：道/天/地独立采集（18 价格/宏观 + 11 BCRM2 洗盘），缺失不猜测。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.evidence_provider import EvidenceProvider  # noqa: E402
from strategic_extension.macro_collector import (  # noqa: E402
    MacroEvidenceCollector,
    derive_price_evidence,
)

_NOW = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)


def _bars(n=320, start=100.0, step=0.5):
    bars = []
    base = _NOW - timedelta(days=n)
    for i in range(n):
        close = start + step * i
        bars.append(
            {
                "ts_ms": int((base + timedelta(days=i)).timestamp() * 1000),
                "open": close - 0.2,
                "high": close + 1.0,
                "low": close - 1.0,
                "close": close,
                "volume": 1000 + (i % 7) * 10,
            }
        )
    return bars


def _snapshot(as_of=None):
    as_of = as_of or _NOW.isoformat()
    fred = {
        "FEDFUNDS": [("2026-11-01", 3.5)],
        "INDPRO": [("2025-12", 100.0), ("2026-12", 103.0)],
        "CPIAUCSL": [("2025-12", 300.0), ("2026-12", 309.0)],
        "WALCL": [("2026-09-01", 7000.0), ("2026-12-01", 7700.0)],
        "M2SL": [("2026-09-01", 21000.0), ("2026-12-01", 21630.0)],
    }
    return {
        "as_of": as_of,
        "fred": fred,
        "stablecoin_total_bln": [("2026-11-25", 300.0), ("2026-12-02", 309.0)],
        "stablecoin_as_of": as_of,
        "fear_greed": (62.0, as_of),
    }


class _Reader:
    def __init__(self, snapshot=None, raises=False):
        self._snapshot = snapshot
        self._raises = raises

    def snapshot(self):
        if self._raises:
            raise RuntimeError("db down")
        return self._snapshot


def _collector(reader=None, price=None):
    return MacroEvidenceCollector(
        price_fetcher=lambda symbol, days=400: price or _bars(),
        macro_reader=reader or _Reader(_snapshot()),
        washout_reader=lambda symbol, bars: {"label": "washout", "as_of": _NOW.isoformat()},
        now=_NOW,
    )


def test_price_derived_evidence_is_real():
    out = _collector().collect("BTC", "crypto_usdt")
    coin = out["coin_data"]
    for key in (
        "ma200_distance_percentile",
        "atr_percentile",
        "price_amplitude",
        "atr",
        "cycle4y_t_rel",
        "spring_force_score",
        "ftd_signal",
        "regime",
    ):
        assert key in coin, key
    assert 0.0 <= coin["ma200_distance_percentile"] <= 1.0
    assert 0.0 <= coin["atr_percentile"] <= 1.0
    assert 0.0 <= coin["cycle4y_t_rel"] <= 1.0
    assert coin["regime"] == "ranging"


def test_price_below_ma200_scores_below_half():
    """18 日线跌破 MA200 时分位必须低于 0.5（旧公式会反向给高分）。"""
    bars = _bars(n=200, start=300.0, step=-1.0)
    ev = derive_price_evidence(bars)
    assert ev["ma200_distance_percentile"] < 0.5


def test_class_macro_payloads_are_declared_sources():
    out = _collector().collect("BTC", "crypto_usdt")
    payloads = out["source_payloads"]
    db = payloads["18-数据获取中心/data_center.db"]
    assert db["values"]["stablecoin_mcap_bln"] == 309.0
    assert db["values"]["fedfunds_rate"] == 3.5
    assert db["values"]["merrill_phase"] in {
        "recovery",
        "overheat",
        "stagflation",
        "reflation",
    }
    assert 0.0 <= db["values"]["liquidity_score"] <= 1.0
    assert 0.0 <= db["values"]["policy_sentiment_score"] <= 1.0
    assert round(db["values"]["stablecoin_change_rate"], 6) == round(0.03, 6)


def test_collect_feeds_evidence_provider_without_dao_tian_defaults():
    c = _collector()
    out = c.collect("BTC", "crypto_usdt")
    ev = EvidenceProvider(now=_NOW).assemble(
        "BTC",
        "crypto_usdt",
        coin_data=out["coin_data"],
        source_payloads=out["source_payloads"],
    )
    defaulted = set(ev["defaulted"])
    assert not (defaulted & {"stablecoin_mcap_bln", "merrill_phase", "fedfunds_rate"})
    assert "regime" not in defaulted
    assert "atr_percentile" not in defaulted
    assert ev["params_version"]


def test_macro_reader_failure_degrades_to_defaults():
    out = _collector(reader=_Reader(raises=True)).collect("BTC", "crypto_usdt")
    ev = EvidenceProvider(now=_NOW).assemble(
        "BTC", "crypto_usdt", coin_data=out["coin_data"], source_payloads=out["source_payloads"]
    )
    assert "stablecoin_mcap_bln" in ev["defaulted"]
    assert "stablecoin_mcap_bln" not in ev["coin_data"]
    assert "ma200_distance_percentile" not in ev["defaulted"]


def test_stale_macro_snapshot_not_used():
    old = (_NOW - timedelta(days=5)).isoformat()
    out = _collector(reader=_Reader(_snapshot(old))).collect("BTC", "crypto_usdt")
    ev = EvidenceProvider(now=_NOW).assemble(
        "BTC", "crypto_usdt", coin_data=out["coin_data"], source_payloads=out["source_payloads"]
    )
    assert ev["provenance"]["stablecoin_mcap_bln"]["status"] == "stale"
    assert "stablecoin_mcap_bln" not in ev["coin_data"]


def test_price_fetcher_failure_keeps_macro_and_no_fake_price():
    c = MacroEvidenceCollector(
        price_fetcher=lambda symbol, days=400: (_ for _ in ()).throw(RuntimeError("no bars")),
        macro_reader=_Reader(_snapshot()),
        washout_reader=lambda symbol, bars: {"label": "unknown"},
        now=_NOW,
    )
    out = c.collect("BTC", "crypto_usdt")
    assert "ma200_distance_percentile" not in out["coin_data"]
    assert "atr_percentile" not in out["coin_data"]
    assert (
        out["source_payloads"]["18-数据获取中心/data_center.db"]["values"]["stablecoin_mcap_bln"]
        == 309.0
    )
