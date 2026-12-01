"""WashoutTriggerGate.diagnose + WashoutDetector 未触发原因 的可观测性测试。"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # memory_l4

from bcrm2.washout_detector import WashoutDetector, WashoutLabel  # noqa: E402
from bcrm2.washout_trigger_gate import WashoutTriggerGate  # noqa: E402


def _df(prices: list[float]) -> pd.DataFrame:
    close = pd.Series(prices, dtype=float)
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": 1.0,
        }
    )


def _rally_pullback() -> pd.DataFrame:
    # 前 370 根 100，最后 30 根：101..129 再回落到 120
    prices = [100.0] * 370 + [float(i) for i in range(101, 130)] + [120.0]
    return _df(prices)


def test_diagnose_pass_all_conditions():
    diag = WashoutTriggerGate().diagnose(_rally_pullback())
    assert diag["activated"] is True
    assert diag["fail_reasons"] == []
    assert diag["runup"] >= 0.15
    assert diag["drawdown"] >= 0.05
    assert diag["above_ma200"] is True


def test_diagnose_runup_fail_reason():
    # 最后 30 根仅从 100 涨到 110，再回落 108 → 涨幅约 11% < 15%
    prices = [100.0] * 370 + [float(100 + i * 0.33) for i in range(1, 30)] + [108.0]
    diag = WashoutTriggerGate().diagnose(_df(prices))
    assert diag["activated"] is False
    assert "runup" in diag["fail_reasons"]


def test_diagnose_drawdown_fail_reason():
    # 一路涨到最后不回落 → 回撤 < 5%
    prices = [100.0] * 370 + [float(i) for i in range(101, 131)]
    diag = WashoutTriggerGate().diagnose(_df(prices))
    assert diag["activated"] is False
    assert "drawdown" in diag["fail_reasons"]


def test_diagnose_ma200_fail_reason():
    # 前 370 根 200，最后 30 根冲到 240 再回落 190 → MA200 附近约 199，end<ma200
    prices = [200.0] * 370 + [200.0 + i * 1.4 for i in range(1, 30)] + [190.0]
    diag = WashoutTriggerGate().diagnose(_df(prices))
    assert diag["activated"] is False
    assert "ma200" in diag["fail_reasons"]


def test_diagnose_insufficient_rows():
    diag = WashoutTriggerGate().diagnose(_df([100.0] * 10))
    assert diag["activated"] is False
    assert "insufficient_rows" in diag["fail_reasons"]


def test_detector_reason_exposes_gate_failure():
    # 触发门未过时，reason 不再是含糊的 unknown_fallback，而是带失败条件
    detector = WashoutDetector(enable=True)
    verdict = detector.run("BTC/USDT", _df([100.0] * 50), {})
    assert verdict.label is WashoutLabel.UNKNOWN
    assert verdict.trigger_activated is False
    assert verdict.reason.startswith("trigger_gate_not_met")
    assert "insufficient_rows" in verdict.reason or "runup" in verdict.reason
