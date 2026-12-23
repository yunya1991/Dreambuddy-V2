"""R1 门控（``scripts/r1_gate.py``）单测：τ 只在 valid 选，test 数据不参与。

硬口径覆盖：
    1. 同一份 valid 上换个 test 集合，选出的 ``tau_hi`` 必须**完全不变**
       （只影响 test 指标）——即 test 数据不得参与选 τ；
    2. valid 上达不到 precision ≥ 0.60 → 取最大 F1 的 τ 并标
       ``tau_hi_precision_unmet``（不许悄悄放宽门槛）；
    3. **两态**指标口径手算可核（vol_high / rest 的 coverage / precision / recall），
       且**不再产出** ``tau_lo``（2026-12-23 用户裁决：接受两态）；
    4. 校准器选择规则：单窗 BSS < −5% 一票否决；两者都过且均值差 <1pp 取 platt。

测试只用合成数组，不训练 LightGBM、不读真实样本。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "r1_gate.py"


def _mod():
    spec = importlib.util.spec_from_file_location("r1_gate", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# valid 合成：p ≥ 0.3 起 precision 恰好 ≥ 0.60（5/8）；p ≤ 0.5 起低波动判对率 0.80
VALID_PROBS = [0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 0.95]
VALID_LABELS = [0, 0, 0, 0, 1, 1, 0, 1, 1, 1]


def test_tau_is_selected_on_valid_only() -> None:
    """换 test 集合（分布完全相反）不改变 τ：τ 只由 valid 选。"""
    mod = _mod()
    test_a_probs, test_a_labels = [0.90, 0.80, 0.10], [1, 1, 0]
    test_b_probs, test_b_labels = [0.05, 0.15, 0.95], [0, 0, 0]

    first = mod.evaluate_window_gate(VALID_PROBS, VALID_LABELS, test_a_probs, test_a_labels)
    second = mod.evaluate_window_gate(VALID_PROBS, VALID_LABELS, test_b_probs, test_b_labels)

    assert first["tau_hi"] == second["tau_hi"] == 0.30, "test 变化不得影响 tau_hi"
    assert first["valid"] == second["valid"], "valid 侧指标也不受 test 影响"
    assert (
        first["test"]["precision_high"] != second["test"]["precision_high"]
    ), "test 指标应随 test 数据变化（说明只影响指标、不影响选参）"


def test_tau_hi_falls_back_to_max_f1_and_marks_degraded() -> None:
    """valid 上 precision 永远达不到 0.60 → 取最大 F1 的 τ，并明确标降级。"""
    mod = _mod()
    # 正例全落在低分位（模型完全反着排），任何 τ 的 precision 都 < 0.60
    probs = [0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80]
    labels = [1, 1, 1, 0, 0, 0, 0, 0]

    result = mod.select_taus(probs, labels)

    assert "tau_hi_precision_unmet" in result["degraded"]
    assert result["valid"]["precision_high"] < mod.TAU_HI_PRECISION_MIN
    assert result["tau_hi"] > 0.0


def test_gate_metrics_are_hand_checkable() -> None:
    """两态指标口径手算可核：vol_high（p ≥ τ）与 rest（p < τ）各自的覆盖/精确/召回。"""
    mod = _mod()
    probs = [0.90, 0.80, 0.20, 0.10]
    labels = [1, 0, 0, 0]

    metrics = mod.gate_metrics(probs, labels, 0.75)

    assert metrics["n_test"] == 4
    assert metrics["coverage_high"] == 0.5
    assert metrics["precision_high"] == 0.5
    assert metrics["recall_high"] == 1.0
    assert metrics["coverage_rest"] == 0.5
    assert metrics["precision_rest"] == 1.0


def test_gate_is_two_state_and_produces_no_tau_lo() -> None:
    """两态定版（2026-12-23 用户裁决）：只产 ``tau_hi``，``tau_lo`` 恒为 None、无 calm 态。"""
    mod = _mod()
    result = mod.select_taus(VALID_PROBS, VALID_LABELS)

    assert result["gate_mode"] == "two_state"
    assert result["tau_hi"] == 0.30
    assert result["tau_lo"] is None, "两态下不得再产出 tau_lo"
    assert "tau_lo_selected" not in result
    assert not [
        item for item in result["degraded"] if item.startswith("tau_lo")
    ], "tau_lo 相关降级标记必须一并消失"
    assert "three_states" not in mod.RULE and "tau_lo" in mod.RULE
    assert "two_state" in mod.RULE["gate_mode"]


def test_calibrator_rule_veto_and_tiebreak() -> None:
    """校准器规则：单窗 < −5% 一票否决；都过且均值差 <1pp 取 platt。"""
    mod = _mod()

    def run(bss: list[float]) -> dict:
        return {"by_window": [{"trained": True, "bss": value} for value in bss]}

    vetoed = mod.select_calibrator(
        {
            "platt": run([0.10, 0.09, 0.11, 0.10]),
            "isotonic": run([0.12, 0.13, -0.06, 0.13]),
        }
    )
    assert vetoed["chosen"] == "platt", "isotonic 有一窗 BSS < −5%，必须被一票否决"

    tie = mod.select_calibrator(
        {
            "platt": run([0.10, 0.09, 0.11, 0.10]),
            "isotonic": run([0.10, 0.096, 0.10, 0.10]),
        }
    )
    assert tie["chosen"] == "platt", "均值差 <1pp 取 platt"

    clear = mod.select_calibrator(
        {
            "platt": run([0.10, 0.09, 0.11, 0.10]),
            "isotonic": run([0.20, 0.19, 0.21, 0.20]),
        }
    )
    assert clear["chosen"] == "isotonic", "均值更高且无否决时取更高者"
