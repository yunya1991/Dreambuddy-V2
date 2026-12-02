# -*- coding: utf-8 -*-
"""regime 缺口：移植 23 ADX/波动率判定，黄金向量冻结 + 43 口径映射。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.golden_vectors import assert_golden  # noqa: E402
from strategic_extension.regime_classifier import (  # noqa: E402
    classify_market_regime,
    detect_regime,
)

_VECTORS = Path(__file__).resolve().parent / "golden" / "vectors_23_regime.json"


def test_detect_regime_golden():
    data = json.loads(_VECTORS.read_text(encoding="utf-8"))["functions"]["detect_regime"]
    for vector in data["vectors"]:
        assert_golden(
            detect_regime,
            "detect_regime",
            vector["inputs"],
            params_version=data["params_version"],
            path=_VECTORS,
        )


def _trend(n=60, step=1.0):
    closes = [100.0 + step * i for i in range(n)]
    return {
        "close": closes,
        "high": [c + 0.5 for c in closes],
        "low": [c - 0.5 for c in closes],
    }


def test_classify_maps_trend_direction():
    up = _trend(step=1.0)
    assert classify_market_regime(up) == "trend_up"
    down = _trend(step=-1.0)
    assert classify_market_regime(down) == "trend_down"


def test_flat_maps_to_ranging():
    closes = [100.0 + (i % 2) * 0.05 for i in range(80)]
    flat = {"close": closes, "high": [c + 0.4 for c in closes], "low": [c - 0.4 for c in closes]}
    assert classify_market_regime(flat) == "ranging"


def test_insufficient_bars_returns_none():
    assert classify_market_regime({"close": [100.0] * 10, "high": [], "low": []}) is None
    assert classify_market_regime({}) is None


def test_collector_regime_uses_classifier_when_washout_unknown():
    from datetime import datetime, timezone

    from strategic_extension.macro_collector import MacroEvidenceCollector

    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    bars = []
    for i in range(320):
        close = 100.0 + i * 0.5
        bars.append(
            {
                "ts_ms": int((now.timestamp() - (320 - i) * 86400) * 1000),
                "open": close - 0.2,
                "high": close + 1.0,
                "low": close - 1.0,
                "close": close,
                "volume": 1000 + (i % 7) * 10,
            }
        )
    collector = MacroEvidenceCollector(
        price_fetcher=lambda symbol, days=400: bars,
        macro_reader=type("R", (), {"snapshot": lambda self: {}})(),
        washout_reader=lambda symbol, bars: {"label": "unknown"},
        now=now,
    )
    out = collector.collect("BTC", "crypto_usdt")
    assert out["coin_data"]["regime"] == "trend_up"


def test_collector_washout_event_overrides_classifier():
    from datetime import datetime, timezone

    from strategic_extension.macro_collector import MacroEvidenceCollector

    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    bars = []
    for i in range(320):
        close = 100.0 + i * 0.5
        bars.append(
            {
                "ts_ms": int((now.timestamp() - (320 - i) * 86400) * 1000),
                "open": close - 0.2,
                "high": close + 1.0,
                "low": close - 1.0,
                "close": close,
                "volume": 1000,
            }
        )
    collector = MacroEvidenceCollector(
        price_fetcher=lambda symbol, days=400: bars,
        macro_reader=type("R", (), {"snapshot": lambda self: {}})(),
        washout_reader=lambda symbol, bars: {"label": "washout"},
        now=now,
    )
    out = collector.collect("BTC", "crypto_usdt")
    assert out["coin_data"]["regime"] == "ranging"
