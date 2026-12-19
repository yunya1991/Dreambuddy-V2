# -*- coding: utf-8 -*-
"""4y 减半理论曲线测试（40 唯一计算源）。

覆盖：黄金样本数值、产物红线（无方向量/价格目标）、契约 fail-open、P1b 集成。
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_DOMAIN = Path(__file__).resolve().parents[1]
_SCRIPTS = _DOMAIN / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def halving():
    return _load("halving_theory", _SCRIPTS / "halving_theory.py")


@pytest.fixture(scope="module")
def p1b(halving):
    return _load("p1b_theory_cycle", _SCRIPTS / "p1b_theory_cycle.py")


def _contract(tmp_path: Path) -> Path:
    contract = {
        "schema": "theory_contract.v1",
        "version": "0.6.0",
        "reviewed_by": "zhangjiangtao",
        "reviewed_at": "2026-12-19",
        "cycles": {
            "kondratieff": {
                "phase_table_version": "kd.v1",
                "phase_table": {
                    "disputed": True,
                    "phases": [{"phase": "depression", "from": "2019", "to": "2030"}],
                },
            },
            "kuznets": {"compute_policy": {"allowed": ["phase_prior"]}},
            "juglar": {"compute_policy": {"allowed": ["phase_prior"]}},
            "kitchin": {"compute_policy": {"allowed": ["shadow_record_only"]}},
            "halving": {
                "parent_cycle": "kitchin",
                "is_branch": True,
                "canonical_source": {
                    "domain": "40-周期神经网络系统",
                    "module": "scripts/halving_theory.py::cycle4y_theory",
                    "artifact": "40-周期神经网络系统/theory_cycle.json#halving",
                },
            },
        },
    }
    path = tmp_path / "theory_contract.v1.json"
    path.write_text(json.dumps(contract), encoding="utf-8")
    return path


def test_golden_sample_2026_12_19(halving):
    """与 11 旧实现逐点等价（P4 删除前固化的黄金样本）。"""
    block = halving.cycle4y_theory(today="2026-12-19")
    assert block["total_days"] == 1460
    assert block["t_rel_current"] == 973
    assert block["progress"] == 0.6664
    assert block["current_stage_name"] == "恐慌"
    assert -3.3 < block["current_level"] < -3.1
    assert block["computed_by_40"] is True
    assert block["counts_weight"] is False
    assert block["direction"] is None
    assert block["degraded"] is None
    assert len(block["milestones"]) == 11
    assert block["milestones"][0] == {"t_rel": 0, "label": "减半复苏", "date": "2024-04-20"}
    assert len(block["series"]["t_rel"]) == 365
    assert block["series"]["t_rel"][0] == 0
    assert block["series"]["t_rel"][-1] == 1460


def test_no_price_target_or_direction_fields(halving):
    text = json.dumps(halving.cycle4y_theory(today="2026-12-19"), ensure_ascii=False).lower()
    for banned in ("target", "price", "forecast", "direction_vote", "预期收益"):
        assert banned not in text


def test_param_ranges_pchip_anchor_values(halving):
    # 锚点处 level 与 11 旧实现一致（PCHIP 过锚点）
    assert abs(halving.level_at(0) - 0.0) < 1e-6
    assert abs(halving.level_at(480) - 3.8) < 1e-6
    assert abs(halving.level_at(866) - -3.8) < 1e-6


def test_stage_of_level_boundaries(halving):
    stages = halving.load_params()["regime_stages"]
    assert halving.stage_of_level(3.0, stages) == "极端狂热"
    assert halving.stage_of_level(1.3, stages) == "繁荣过热"
    assert halving.stage_of_level(-2.0, stages) == "深度衰退"
    assert halving.stage_of_level(-3.9, stages) == "恐慌"


def test_p1b_halving_layer_computes_and_has_no_direction(p1b, tmp_path):
    contract, reason = p1b.load_contract(_contract(tmp_path), 180)
    assert reason is None
    block = p1b.halving_layer(contract, dal_path=tmp_path / "missing.db")
    assert block["computed_by_40"] is True
    assert block["mode"] == "shadow_record_only"
    assert block["counts_weight"] is False
    assert block["direction"] is None
    assert block["parent_cycle"] == "kitchin"
    assert block["is_branch"] is True
    assert block["series"]["level"]
    assert block["canonical_source"]["domain"] == "40-周期神经网络系统"


def test_p1b_halving_layer_fail_open_without_contract(p1b):
    block = p1b.halving_layer(None, "contract_missing")
    assert block["computed_by_40"] is False
    assert block["degraded"] == "contract_missing"
    assert block["series"] == {"t_rel": [], "level": []}
    assert block["direction"] is None


def _shifted_closes(halving, theory, shift_days=100, n=970):
    """按理论形态平移 shift_days 构造收盘价，用于验证偏差/校准机制。"""
    import math
    from datetime import datetime, timedelta

    start = datetime.strptime(halving, "%Y-%m-%d")
    closes = {}
    for t in range(n + 1):
        lv = halving_module_level(theory, t - shift_days)
        day = (start + timedelta(days=t)).strftime("%Y-%m-%d")
        closes[day] = 100.0 * math.exp(0.5 * lv)
    return closes


def halving_module_level(theory, t_rel):
    """理论 level 的插值（复用已算好的 param_ranges，避免依赖模块内部函数）。"""
    import numpy as np
    from scipy.interpolate import PchipInterpolator

    rows = sorted(theory["param_ranges"], key=lambda r: r["t_rel_mean"])
    xs = [float(r["t_rel_mean"]) for r in rows]
    ys = [float(r["level_mean"]) for r in rows]
    for i in range(1, len(xs)):
        if xs[i] <= xs[i - 1]:
            xs[i] = xs[i - 1] + 0.01
    return float(np.clip(PchipInterpolator(xs, ys)(float(t_rel)), -4.0, 4.0))


def test_market_alignment_detects_phase_lag_and_calibrates(halving):
    theory = halving.cycle4y_theory(today="2026-12-19")
    closes = _shifted_closes(theory["anchor"]["halving_date"], theory, shift_days=100)
    out = halving.market_alignment(theory, closes)

    assert out["actual"]["degraded"] is None
    assert out["actual"]["trough"]["t_rel"] == 966  # 理论底 866 + 100d
    assert out["calibration"]["theory_trough"]["t_rel"] == 866
    assert out["calibration"]["phase_lag_days"] == 100
    assert out["calibration"]["applied"] is True
    assert abs(out["calibration"]["phase_shift_days"] - 100) <= 5
    assert abs(out["calibration"]["level_offset"]) <= 0.15
    assert out["calibration"]["mae_calibrated"] < out["calibration"]["mae_raw"]
    assert out["calibration"]["calibrated_series"]["t_rel"]
    assert len(out["deviation"]["series"]["gap"]) == len(out["deviation"]["series"]["t_rel"])
    assert out["deviation"]["max_abs_gap"] >= abs(out["deviation"]["current_gap"])
    assert out["actual"]["series"]["close"][0] > 0


def test_market_alignment_bounds_are_capped(halving):
    theory = halving.cycle4y_theory(today="2026-12-19")
    closes = _shifted_closes(theory["anchor"]["halving_date"], theory, shift_days=400)
    out = halving.market_alignment(theory, closes)
    cal = out["calibration"]
    assert abs(cal["phase_shift_days"]) <= 120
    assert abs(cal["level_offset"]) <= 0.15
    assert cal["at_bound"] is True


def test_market_alignment_fail_open_without_prices(halving):
    theory = halving.cycle4y_theory(today="2026-12-19")
    out = halving.market_alignment(theory, {})
    assert out["actual"]["degraded"] == "insufficient_price_history"
    assert out["deviation"] is None
    assert out["calibration"] is None


def test_p1b_artifact_degrades_halving_when_contract_missing(p1b):
    params = p1b.load_params()
    artifact = p1b.build_artifact(params, None, {}, "contract_missing", {})
    assert artifact["halving"]["computed_by_40"] is False
    assert artifact["halving"]["degraded"] == "contract_missing"
    assert "halving:contract_missing" in artifact["data_quality"]["degraded"]
