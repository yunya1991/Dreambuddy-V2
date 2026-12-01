"""A1: p3 洗盘 weakness 影子分支接入测试（SPEC-M5 §4.1）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

_MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "p3_washout_integration.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("p3_washout_integration", _MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ohlcv(closes) -> pd.DataFrame:
    closes_arr = np.asarray(closes, dtype=float)
    n = len(closes_arr)
    return pd.DataFrame(
        {
            "close": closes_arr,
            "high": closes_arr * 1.005,
            "low": closes_arr * 0.995,
            "volume": np.full(n, 1000.0),
        }
    )


def _weakness_df() -> pd.DataFrame:
    base = np.linspace(100.0, 220.0, 300)
    drop = np.linspace(220.0, 150.0, 30)
    return _ohlcv(np.concatenate([base, drop]))


def _strong_df() -> pd.DataFrame:
    return _ohlcv(np.linspace(100.0, 260.0, 330))


def test_disabled_keeps_verdict_untouched():
    module = _load_module()
    verdict = {"label": "unknown", "confidence": 0.0, "reason": "trigger_gate_not_met:runup"}
    out = module.apply_weakness_branch(verdict, _weakness_df(), enabled=False)
    assert out == verdict
    assert "source_branch" not in out


def test_enabled_unknown_matches_weakness():
    module = _load_module()
    verdict = {"label": "unknown", "confidence": 0.0, "reason": "trigger_gate_not_met:runup"}
    out = module.apply_weakness_branch(verdict, _weakness_df(), enabled=True)
    assert out["label"] == "weakness"
    assert out["source_branch"] == "weakness_branch"
    assert out["confidence"] > 0.0


def test_enabled_unknown_without_weakness_marks_trigger_gate():
    module = _load_module()
    verdict = {"label": "unknown", "confidence": 0.0, "reason": "trigger_gate_not_met:null"}
    out = module.apply_weakness_branch(verdict, _strong_df(), enabled=True)
    assert out["label"] == "unknown"
    assert out["source_branch"] == "trigger_gate"


def test_enabled_non_unknown_not_overridden():
    module = _load_module()
    verdict = {"label": "washout", "confidence": 0.8, "reason": "ok"}
    out = module.apply_weakness_branch(verdict, _weakness_df(), enabled=True)
    assert out["label"] == "washout"
    assert out["source_branch"] == "trigger_gate"
