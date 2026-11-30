# -*- coding: utf-8 -*-
"""跨资产相关性扫描（P1）纯函数测试：排序 / 稳定性 / 样本门禁。"""

from __future__ import annotations

import math
import os
import sys
from datetime import date, timedelta

import pytest

_MODULE_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg.cross_correlation import (  # noqa: E402
    CrossCorrelationError,
    event_window_correlation,
    lead_lag_scan,
    scan,
)

_START = date(2026, 1, 1)


def _series(n, fn):
    return {(_START + timedelta(days=i)).isoformat(): float(fn(i)) for i in range(n)}


def _wave(amp, phase=0.0, base=100.0, drift=0.001):
    return lambda i: base * (1 + drift) ** i * (1 + amp * math.sin(i / 5.0 + phase))


def test_scan_ranks_positive_negative_and_weakest():
    target = _series(200, _wave(0.02))
    same = _series(200, _wave(0.03))
    inverse = _series(200, _wave(0.03, phase=math.pi))
    noise = _series(200, lambda i: 10.0 + 0.3 * math.cos(i * 1.7))
    out = scan("T", {"T": target, "SAME": same, "INV": inverse, "NOISE": noise})

    assert out["capability"] == "cross_asset_correlation"
    assert out["scanned"] == 3
    assert out["top_positive"][0]["symbol"] == "SAME"
    assert out["top_negative"][0]["symbol"] == "INV"
    assert out["least_related"][0]["symbol"] == "NOISE"
    row = out["top_positive"][0]
    assert row["sample_n"] == 199
    assert 0.0 < row["r"] <= 1.0
    assert row["q_value"] is not None
    assert row["sign_stability"] is not None
    assert "正相关最强" in out["text"] and "负相关最强" in out["text"]


def test_scan_reports_skipped_when_common_days_too_few():
    target = _series(200, _wave(0.02))
    short = _series(30, _wave(0.02))
    with pytest.raises(CrossCorrelationError):
        scan("T", {"T": target, "SHORT": short})
    # 混入一个足样本标的时，不足的标的进 skipped 而不是静默丢弃
    ok = _series(200, _wave(0.03))
    out = scan("T", {"T": target, "SHORT": short, "OK": ok})
    assert out["scanned"] == 1
    assert out["skipped"][0]["symbol"] == "SHORT"
    assert "未纳入" in out["text"]


def test_scan_rejects_missing_or_thin_target():
    with pytest.raises(CrossCorrelationError):
        scan("T", {"OTHER": _series(200, _wave(0.02))})
    with pytest.raises(CrossCorrelationError):
        scan("T", {"T": _series(10, _wave(0.02))})


def _price_panel(n=300):
    """构造日收益面板：T 的收益滞后 P 两天；NOISE 独立。返回 (days, {symbol: {day: px}})。"""
    days = [(_START + timedelta(days=i)).isoformat() for i in range(n)]
    rets = [((i * 2654435761) % 1000) / 1000.0 - 0.5 for i in range(n)]
    prices = {"P": [100.0], "T": [50.0], "NOISE": [20.0]}
    for i in range(1, n):
        prices["P"].append(prices["P"][-1] * (1 + 0.01 * rets[i]))
        lag = i - 2
        prices["T"].append(prices["T"][-1] * (1 + (0.01 * rets[lag] if lag >= 0 else 0.0)))
        prices["NOISE"].append(prices["NOISE"][-1] * (1 + 0.01 * rets[n - i - 1]))
    return {sym: dict(zip(days, px, strict=False)) for sym, px in prices.items()}


def test_lead_lag_scan_detects_leader_direction():
    series = _price_panel(300)
    out = lead_lag_scan("T", series, max_lag=5, min_n=100)

    assert out["capability"] == "lead_lag_scan"
    top = out["top"][0]
    assert top["symbol"] == "P"
    assert top["lag"] == 2
    assert top["direction"] == "P 领先 T 2 日"
    assert abs(top["ccf"]) > 0.8
    # 目标领先其余标的（负 lag）与同步（lag=0）都允许出现在 top 里，但方向文案必须自洽
    for row in out["top"]:
        if row["lag"] > 0:
            assert row["direction"].startswith(f"{row['label']} 领先")
        elif row["lag"] < 0:
            assert row["direction"].startswith("T 领先")
        else:
            assert row["direction"] == "同步（lag=0）"
    assert "领先滞后扫描" in out["text"]


def test_event_window_correlation_detects_shift():
    n = 300
    event_idx = 200
    days = [(_START + timedelta(days=i)).isoformat() for i in range(n)]
    rets = [((i * 40503) % 997) / 997.0 - 0.5 for i in range(n)]
    x_px, y_px = [100.0], [80.0]
    for i in range(1, n):
        r = 0.01 * rets[i]
        flip = -1.0 if i >= event_idx else 1.0
        x_px.append(x_px[-1] * (1 + r))
        y_px.append(y_px[-1] * (1 + flip * r))
    x_map = dict(zip(days, x_px, strict=False))
    y_map = dict(zip(days, y_px, strict=False))
    event_ts = _epoch(days[event_idx])

    out = event_window_correlation(x_map, y_map, [{"ts": event_ts, "title": "FOMC"}], window=20)

    row = out["events"][0]
    assert row["r_pre"] > 0.8
    assert row["r_post"] < -0.8
    assert row["delta"] < -1.0
    assert row["p_value"] is not None and row["p_value"] < 0.01
    assert "前后相关变化显著" in out["text"]


def _epoch(day: str) -> int:
    from datetime import datetime, timezone

    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def test_event_window_correlation_rejects_thin_pair():
    with pytest.raises(CrossCorrelationError):
        event_window_correlation(_series(30, _wave(0.02)), _series(30, _wave(0.02)), [{"ts": 0}])
