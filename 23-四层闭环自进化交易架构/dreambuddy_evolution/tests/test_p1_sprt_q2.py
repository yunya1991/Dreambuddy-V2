"""P1 测试：SPRT 参数校准 + baseline/Q2 状态持久化."""

from __future__ import annotations

import json


def test_sprt_defaults_calibrated_to_065_050():
    from dreambuddy_evolution.core.sprt_monitor import SPRTMonitor

    m = SPRTMonitor()
    assert m.p0 == 0.65
    assert m.p1 == 0.50


def test_gate_uses_calibrated_sprt():
    from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

    gate = CrossValidationGate()
    assert gate._sprt.p0 == 0.65
    assert gate._sprt.p1 == 0.50


def test_baseline_persists_across_instances(tmp_path):
    from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

    state = tmp_path / "cv_gate_state.json"
    gate = CrossValidationGate(state_path=str(state))
    gate.compare(
        G_dim="fundamental",
        G_conf=0.9,
        A_dim="fundamental",
        A_strength=0.8,
        structural_break={},
    )
    assert gate._baseline_dim == "fundamental"
    assert state.exists()

    gate2 = CrossValidationGate(state_path=str(state))
    assert gate2._baseline_dim == "fundamental"


def test_q2_head_multipliers_persist_and_mean_revert(tmp_path):
    from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

    state = tmp_path / "cv_gate_state.json"
    gate = CrossValidationGate(state_path=str(state), enable_head_multipliers_mean_reversion=True)
    gate.compare(
        G_dim="fundamental",
        G_conf=0.9,
        A_dim="macro",
        A_strength=0.7,
        structural_break={},
    )
    assert gate._head_multipliers, "分歧轮必须写入 _head_multipliers 状态"

    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["head_multipliers"], "head_multipliers 应持久化"

    gate2 = CrossValidationGate(state_path=str(state), enable_head_multipliers_mean_reversion=True)
    assert gate2._head_multipliers == gate._head_multipliers

    # 一致轮触发 mean reversion：状态向 1.0 收敛，而不是保持不动
    before = dict(gate2._head_multipliers)
    gate2.compare(
        G_dim="fundamental",
        G_conf=0.9,
        A_dim="fundamental",
        A_strength=0.8,
        structural_break={},
    )
    for h, val in before.items():
        if val > 1.0:
            assert gate2._head_multipliers[h] < val
        elif val < 1.0:
            assert gate2._head_multipliers[h] > val
