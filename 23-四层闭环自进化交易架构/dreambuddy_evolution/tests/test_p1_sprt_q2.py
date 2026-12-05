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


def _compare(gate, symbol, g_dim, a_dim, **kwargs):
    return gate.compare(
        G_dim=g_dim,
        G_conf=0.9,
        A_dim=a_dim,
        A_strength=0.8,
        structural_break=kwargs.pop("structural_break", {}),
        symbol=symbol,
        **kwargs,
    )


def test_symbol_state_isolated_during_alternating_cycles(tmp_path):
    """A/B 交替周期不得共享分歧计数、baseline 或 head 累积状态."""
    from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

    gate = CrossValidationGate(persistence_threshold=5, state_path=str(tmp_path / "state.json"))
    _compare(gate, "BTC", "fundamental", "fundamental")
    _compare(gate, "ETH", "macro", "macro")

    btc_1 = _compare(gate, "BTC", "fundamental", "macro")
    eth_1 = _compare(gate, "ETH", "macro", "technical")
    btc_2 = _compare(gate, "BTC", "fundamental", "macro")

    assert (btc_1["divergence_count"], eth_1["divergence_count"], btc_2["divergence_count"]) == (
        1,
        1,
        2,
    )

    # 同一标的单独运行应得到完全相同的 head 轨迹；不同维度可能共享 head 索引。
    btc_only = CrossValidationGate(persistence_threshold=5)
    _compare(btc_only, "BTC", "fundamental", "fundamental")
    _compare(btc_only, "BTC", "fundamental", "macro")
    expected_btc = _compare(btc_only, "BTC", "fundamental", "macro")
    eth_only = CrossValidationGate(persistence_threshold=5)
    _compare(eth_only, "ETH", "macro", "macro")
    expected_eth = _compare(eth_only, "ETH", "macro", "technical")
    assert btc_2["head_adjustment"] == expected_btc["head_adjustment"]
    assert eth_1["head_adjustment"] == expected_eth["head_adjustment"]
    assert gate._baseline_dim == "fundamental"
    _compare(gate, "ETH", "macro", "macro")
    assert gate._baseline_dim == "macro"


def test_symbol_state_persists_and_legacy_state_does_not_leak(tmp_path):
    """新版按 symbol 持久化；旧版混合状态仅供无 symbol 的兼容调用."""
    from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

    state = tmp_path / "state.json"
    state.write_text(
        json.dumps({"baseline_dim": "technical", "head_multipliers": {"0": 1.2}}),
        encoding="utf-8",
    )
    gate = CrossValidationGate(state_path=str(state))
    assert gate._baseline_dim == "technical"
    _compare(gate, "BTC", "fundamental", "fundamental")
    _compare(gate, "ETH", "macro", "macro")

    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["symbols"]["BTC"]["baseline_dim"] == "fundamental"
    assert saved["symbols"]["ETH"]["baseline_dim"] == "macro"

    restored = CrossValidationGate(state_path=str(state))
    _compare(restored, "BTC", None, "fundamental")
    assert restored._baseline_dim == "fundamental"
    _compare(restored, "ETH", None, "macro")
    assert restored._baseline_dim == "macro"


def test_compare_persist_false_preserves_state_content_and_mtime(tmp_path):
    """只读回放即使复用带生产路径的门禁，也不得创建或改写状态."""
    from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

    state = tmp_path / "state.json"
    original = b'{"baseline_dim":"fundamental","head_multipliers":{"0":1.2}}\n'
    state.write_bytes(original)
    before = state.stat().st_mtime_ns
    gate = CrossValidationGate(state_path=str(state))

    result = _compare(gate, "BTC", "macro", "macro", persist=False)

    assert result["confidence_mult"] == 1.15
    assert state.read_bytes() == original
    assert state.stat().st_mtime_ns == before

    missing = tmp_path / "missing.json"
    replay_gate = CrossValidationGate(state_path=str(missing))
    _compare(replay_gate, "ETH", "macro", "macro", persist=False)
    assert not missing.exists()


def test_q2_loaded_heads_are_finite_valid_and_bounded(tmp_path):
    """损坏状态不得穿透到 NeuralSDE；合法值保留，越界值截断，非法项丢弃."""
    import math

    from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

    state = tmp_path / "state.json"
    state.write_text(
        json.dumps(
            {
                "baseline_dim": "fundamental",
                "head_multipliers": {
                    "0": 100.0,
                    "1": -3.0,
                    "2": float("nan"),
                    "3": float("inf"),
                    "4": 1.25,
                    "-1": 1.3,
                    "999": 1.4,
                    "bad": 1.5,
                },
            }
        ),
        encoding="utf-8",
    )
    gate = CrossValidationGate(
        state_path=str(state),
        enable_head_multipliers_mean_reversion=True,
    )

    assert gate._head_multipliers[0] == gate._head_ceiling
    assert gate._head_multipliers[1] == gate._head_floor
    assert gate._head_multipliers[4] == 1.25
    assert not {2, 3, -1, 999}.intersection(gate._head_multipliers)
    assert all(math.isfinite(v) for v in gate._head_multipliers.values())

    result = _compare(gate, None, "fundamental", "fundamental")
    heads = result["head_adjustment"]
    assert heads
    assert all(
        math.isfinite(v) and gate._head_floor <= v <= gate._head_ceiling for v in heads.values()
    )
    arr = gate.head_adjustment_to_array(heads)
    assert all(gate._head_floor <= float(v) <= gate._head_ceiling for v in arr)


def test_q2_corrupted_state_fails_open(tmp_path):
    """损坏 JSON / 非对象 root 安全重置，不阻断后续比较."""
    from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

    for index, content in enumerate(("{broken", "[]", "null")):
        state = tmp_path / f"broken-{index}.json"
        state.write_text(content, encoding="utf-8")
        gate = CrossValidationGate(state_path=str(state))
        assert gate._baseline_dim is None
        assert gate._head_multipliers == {}
        result = _compare(gate, None, "macro", "macro")
        assert result["confidence_mult"] == 1.15
