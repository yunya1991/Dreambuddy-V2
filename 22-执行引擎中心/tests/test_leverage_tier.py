# -*- coding: utf-8 -*-
"""22 杠杆档位映射（T0.2）：fixed 模式恒 3x；tiered 模式按分位数；异常一律回 3x。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))  # noqa: guard-sys-path — 22 域非包化，测试需直插模块目录

import leverage_tier  # noqa: E402


def _write(tmp_path: Path, data: dict | str) -> Path:
    p = tmp_path / "leverage_tier_map.json"
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


_TIERED = {
    "version": 1,
    "mode": "tiered",
    "fixed": 3,
    "tiers": {"probe": 3, "low": 3, "mid": 5, "high": 7},
    "p40": 0.55,
    "p75": 0.70,
    "high_vol_downgrade": True,
}


def test_default_config_is_fixed_3():
    assert leverage_tier.resolve_leverage("trend", 0.9) == 3


def test_missing_file_returns_3(tmp_path):
    assert leverage_tier.resolve_leverage("trend", 0.9, config_path=tmp_path / "nope.json") == 3


def test_malformed_file_returns_3(tmp_path):
    p = _write(tmp_path, "{not json")
    assert leverage_tier.resolve_leverage("trend", 0.9, config_path=p) == 3


def test_probe_always_3(tmp_path):
    p = _write(tmp_path, _TIERED)
    assert leverage_tier.resolve_leverage("probe", 0.99, config_path=p) == 3


def test_tiered_confidence_bands(tmp_path):
    p = _write(tmp_path, _TIERED)
    assert leverage_tier.resolve_leverage("trend", 0.30, config_path=p) == 3
    assert leverage_tier.resolve_leverage("trend", 0.60, config_path=p) == 5
    assert leverage_tier.resolve_leverage("trend", 0.80, config_path=p) == 7


def test_tiered_without_confidence_returns_3(tmp_path):
    p = _write(tmp_path, _TIERED)
    assert leverage_tier.resolve_leverage("trend", None, config_path=p) == 3


def test_high_vol_downgrades_one_step(tmp_path):
    p = _write(tmp_path, _TIERED)
    assert leverage_tier.resolve_leverage("trend", 0.80, vol_regime="high", config_path=p) == 5
    assert leverage_tier.with_high_vol_downgrade(5) == 3


def test_unknown_tier_returns_3(tmp_path):
    p = _write(tmp_path, _TIERED)
    assert leverage_tier.resolve_leverage("unknown", 0.99, config_path=p) == 3


@pytest.mark.parametrize("bad", [-5, 0, 99, "x"])
def test_out_of_range_config_is_clamped(tmp_path, bad):
    cfg = dict(_TIERED, fixed=bad)
    p = _write(tmp_path, cfg)
    assert leverage_tier.resolve_leverage("trend", None, config_path=p) in (3,)
