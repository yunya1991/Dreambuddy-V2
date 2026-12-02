# -*- coding: utf-8 -*-
"""P1-8：default_ratio 门禁（冻结阈值 0.40、覆盖率折扣、不可伪装中性）。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension import signal_publisher  # noqa: E402

_NOW = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)


class _Stub:
    def __init__(self, default_ratio, score=60):
        self._dr = default_ratio
        self._score = score

    def compute_for_symbol(self, coin_data, asset_class, system_state=None, symbol=None):
        return {
            "scores": dict.fromkeys(("dao", "tian", "di", "jiang", "fa"), self._score),
            "default_ratio": self._dr,
            "defaulted_submetrics": [],
            "fa_unavailable": False,
        }


def _data():
    return {
        "symbol": "ETH",
        "pair": "ETH/USDT",
        "asset_class": "crypto_usdt",
        "coin_data": {"ma200_distance_percentile": 0.6},
        "inputs": {
            "ma200": {"available": True, "source": "local_ma200"},
            "washout": {"available": True, "source": "40-washout"},
            "kline": {"available": True},
        },
        "skipped_reason": None,
    }


def test_threshold_is_frozen_at_040():
    assert signal_publisher.STRATEGIC_DEFAULT_RATIO_MAX == 0.40


def test_boundary_040_publishes():
    sig, skipped = signal_publisher.build_per_token_signal(_data(), computer=_Stub(0.40), now=_NOW)
    assert skipped is None
    assert sig["payload"]["default_ratio"] == 0.40


def test_above_040_skips_not_neutralized():
    """超过阈值必须不发信号，不能降级成 neutral 混入裁决。"""
    sig, skipped = signal_publisher.build_per_token_signal(
        _data(), computer=_Stub(0.4001), now=_NOW
    )
    assert sig is None
    assert skipped["skipped_reason"] == "default_ratio_exceeded"


def test_confidence_discount_monotonic():
    """default_ratio 越高，confidence_final 越低（覆盖率折扣不可取消）。"""
    full, _ = signal_publisher.build_per_token_signal(_data(), computer=_Stub(0.0), now=_NOW)
    half, _ = signal_publisher.build_per_token_signal(_data(), computer=_Stub(0.2), now=_NOW)
    assert full["confidence"] > half["confidence"]
    assert half["confidence"] == round(full["confidence"] * 0.8, 4)
