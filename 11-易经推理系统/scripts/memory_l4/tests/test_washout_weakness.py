"""A1: 洗盘 weakness 影子分支 TDD 测试（SPEC-M5 §4.1）。

覆盖：
  - 条件命中：close<MA200 + 30d 回撤≥20% + 30d 涨幅<15% → label=weakness
  - 三个条件任一不满足 → None
  - 数据不足 / 非法输入 → None（FAIL-OPEN）
  - confidence 落在 [0, 1]
  - 开关默认关闭，env=1 才开启
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _THIS_DIR.parent.parent  # 11-易经推理系统/scripts
sys.path.insert(0, str(_PROJECT_ROOT))

from scripts.memory_l4.bcrm2.washout_weakness import (  # noqa: E402
    ENV_FLAG,
    evaluate_weakness,
    is_weakness_branch_enabled,
)


def _make_ohlcv(closes, vols=None) -> pd.DataFrame:
    n = len(closes)
    closes_arr = np.asarray(closes, dtype=float)
    highs_arr = closes_arr * 1.005
    lows_arr = closes_arr * 0.995
    vols_arr = np.full(n, 1000.0) if vols is None else np.asarray(vols, dtype=float)
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    return pd.DataFrame(
        {"close": closes_arr, "high": highs_arr, "low": lows_arr, "volume": vols_arr},
        index=idx,
    )


def _weakness_series() -> pd.Series:
    """先横盘抬高 MA200，再持续下跌：close<MA200、30d 回撤≥20%、30d 涨幅<15%。"""
    base = np.linspace(100.0, 220.0, 300)  # 长牛抬升 MA200
    drop = np.linspace(220.0, 150.0, 30)  # 30d 内下跌 ~32%
    return pd.Series(np.concatenate([base, drop]))


class TestEvaluateWeakness:
    def test_matches_all_conditions(self):
        df = _make_ohlcv(_weakness_series())
        result = evaluate_weakness(df)
        assert result is not None
        assert result["label"] == "weakness"
        assert 0.0 <= result["confidence"] <= 1.0
        assert result["confidence"] > 0.0
        assert result["reason"].startswith("weakness_branch")
        snap = result["feature_snapshot"]
        assert snap["above_ma200"] == 0.0
        assert snap["drawdown"] >= 0.20
        assert snap["runup"] < 0.15

    def test_above_ma200_returns_none(self):
        df = _make_ohlcv(np.linspace(100.0, 200.0, 330))
        assert evaluate_weakness(df) is None

    def test_small_drawdown_returns_none(self):
        # 上涨 → 只回调 5%，且仍在 MA200 之上
        closes = np.concatenate([np.linspace(100.0, 200.0, 300), np.linspace(200.0, 190.0, 30)])
        assert evaluate_weakness(_make_ohlcv(closes)) is None

    def test_runup_too_high_returns_none(self):
        # close<MA200 且回撤够，但 30d 涨幅 ≥15%（先急涨后跌）
        closes = np.concatenate(
            [
                np.linspace(100.0, 180.0, 300),
                np.linspace(180.0, 250.0, 20),  # 30d 窗口内先涨 ~39%
                np.linspace(250.0, 190.0, 10),  # 再跌 24%
            ]
        )
        assert evaluate_weakness(_make_ohlcv(closes)) is None

    def test_insufficient_rows_returns_none(self):
        assert evaluate_weakness(_make_ohlcv(np.linspace(100.0, 90.0, 50))) is None

    def test_invalid_input_fail_open(self):
        assert evaluate_weakness(None) is None
        assert evaluate_weakness({"close": [1, 2, 3]}) is None

    def test_confidence_clamped(self):
        closes = np.concatenate([np.linspace(100.0, 300.0, 300), np.linspace(300.0, 60.0, 30)])
        result = evaluate_weakness(_make_ohlcv(closes))
        assert result is not None
        assert 0.0 <= result["confidence"] <= 1.0


class TestSwitch:
    def test_default_off(self, monkeypatch):
        monkeypatch.delenv(ENV_FLAG, raising=False)
        assert is_weakness_branch_enabled() is False

    def test_enabled_by_env(self, monkeypatch):
        monkeypatch.setenv(ENV_FLAG, "1")
        assert is_weakness_branch_enabled() is True

    def test_other_value_off(self, monkeypatch):
        monkeypatch.setenv(ENV_FLAG, "0")
        assert is_weakness_branch_enabled() is False
