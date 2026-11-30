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

from l1agg.cross_correlation import CrossCorrelationError, scan  # noqa: E402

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
