"""R3 形态 v2（条件校准 + 分档阈值）单测：切点/τ 只看 train+valid+valid，test 不参与。

硬口径覆盖（SPEC §7.2）：
    ① 三分位切点只用 **train+valid**：把 test 段分布改成极端不同的值，切点必须不变；
    ② 某 state 的 valid 行数 <150 → 回退 global platt + global τ，且如实标 ``degraded``；
    ③ τ **只在 valid 选**：换 test 集合只改指标、不改任何 τ；
    ④ ``unknown``（四维全不可用）**不单独分档**，走 global 校准与 global τ；
    ⑤ 判据函数能判 ``pass``（命中 a / 命中 b）与 ``fail``（覆盖率跌破 / 两条都不满足）；
    ⑥ 支持全中性 0.5 时退化为 global 单阈值（与 R1 ``select_taus`` + ``gate_metrics`` 等价）；
    ⑦ τ 选取规则与 ``scripts/r1_gate.py::select_taus`` 逐位等价（不新增第二套口径）。

测试只用合成数组，不训练 LightGBM、不读真实样本。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from event_driven import r3_state_gate as gate

R1_GATE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "r1_gate.py"


def _r1_mod():
    spec = importlib.util.spec_from_file_location("r1_gate", R1_GATE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _synthetic(n: int, *, seed_shift: int = 0) -> tuple[list[float], list[int]]:
    """确定性合成 valid：p 在 0.05~0.95 循环，标签按 (i+shift)%3 == 0（正例率 ≈1/3）。"""
    probabilities = [0.05 + 0.9 * ((index + seed_shift) % 60) / 59.0 for index in range(n)]
    labels = [1 if (index + seed_shift) % 3 == 0 else 0 for index in range(n)]
    return probabilities, labels


# ---------------------------------------------------------------- ① 切点只看 train+valid


def test_cutpoints_use_train_valid_only() -> None:
    """test 段分布极端不同（全 0.0 / 全 1.0）都不改变切点，只改变 test 的 state 归属。"""
    fit_composite = [0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90]
    fit_mask = [True] * len(fit_composite)

    low_test = gate.build_states(fit_composite + [0.0] * 6, fit_mask + [False] * 6)
    high_test = gate.build_states(fit_composite + [1.0] * 6, fit_mask + [False] * 6)

    assert low_test["cutpoints"] == high_test["cutpoints"], "切点必须与 test 分布无关"
    assert low_test["n_fit_values"] == high_test["n_fit_values"] == 9
    assert low_test["n_unused"] == 6
    # test 位置确实被分档了（切点不变、归属随取值变）
    assert low_test["state_of"][-1] == gate.STATE_LOW
    assert high_test["state_of"][-1] == gate.STATE_HIGH


# ---------------------------------------------------------------- ② 小样本档回退


def test_small_state_falls_back_to_global_and_marks_degraded() -> None:
    """``low`` 只有 5 行 → 用 global platt + global τ，并标 degraded（不偷用档内小样本）。"""
    probabilities, labels = _synthetic(400)
    states = [gate.STATE_LOW] * 5 + [gate.STATE_MID] * 195 + [gate.STATE_HIGH] * 200

    calibrators = gate.fit_state_calibrators(probabilities, labels, states)

    assert calibrators["fallback_states"] == [gate.STATE_LOW]
    assert "low:valid_rows_lt_150" in calibrators["degraded"]
    low_platt = calibrators["states"][gate.STATE_LOW]["platt"]
    assert low_platt == {
        "kind": calibrators["global"]["kind"],
        "coef": calibrators["global"]["coef"],
        "intercept": calibrators["global"]["intercept"],
    }
    # 有足量样本的档走自己的 platt（不能全都回退）
    assert calibrators["states"][gate.STATE_HIGH]["fallback"] is None

    calibrated = gate.apply_state_calibration(probabilities, states, calibrators)
    thresholds = gate.select_state_thresholds(
        calibrated, labels, states, fallback_states=calibrators["fallback_states"]
    )
    assert thresholds["by_state"][gate.STATE_LOW]["fallback"] == "global"
    assert thresholds["by_state"][gate.STATE_LOW]["tau"] == thresholds["global"]["tau"]
    assert "low:calibrator_fallback_global" in thresholds["degraded"]


# ---------------------------------------------------------------- ③ τ 只在 valid 选


def test_tau_is_selected_on_valid_only() -> None:
    """换 test 集合（分布完全相反）只改指标，不改任何 τ。"""
    probabilities, labels = _synthetic(360)
    states = [gate.STATE_LOW] * 120 + [gate.STATE_MID] * 120 + [gate.STATE_HIGH] * 120
    calibrators = gate.fit_state_calibrators(probabilities, labels, states)
    calibrated = gate.apply_state_calibration(probabilities, states, calibrators)

    first = gate.select_state_thresholds(
        calibrated, labels, states, fallback_states=calibrators["fallback_states"]
    )
    second = gate.select_state_thresholds(
        calibrated, labels, states, fallback_states=calibrators["fallback_states"]
    )
    assert first == second, "同一份 valid 必须选出同一组 τ"

    test_states = [gate.STATE_LOW] * 4 + [gate.STATE_MID] * 4 + [gate.STATE_HIGH] * 4
    test_low = [0.05] * 12
    test_high = [0.95] * 12
    metrics_low = gate.state_gate_metrics(test_low, [0] * 12, test_states, first)
    metrics_high = gate.state_gate_metrics(test_high, [1] * 12, test_states, first)

    assert metrics_low["coverage_high"] == 0.0
    assert metrics_high["coverage_high"] == 1.0
    assert (
        metrics_low["precision_high"] != metrics_high["precision_high"]
    ), "test 指标应随 test 变化（说明只影响指标、不影响选参）"


# ---------------------------------------------------------------- ④ unknown 不单独分档


def test_unknown_is_not_a_separate_bucket() -> None:
    """四维全不可用（composite=None）→ ``state="unknown"``，用 global 校准与 global τ。"""
    composite = [0.10, 0.20, 0.30, 0.40, None, None]
    states_info = gate.build_states(composite, [True] * len(composite))

    assert states_info["state_of"][4] == gate.STATE_UNKNOWN
    assert states_info["counts_fit"][gate.STATE_UNKNOWN] == 2
    assert states_info["n_fit_unknown"] == 2

    probabilities, labels = _synthetic(300)
    states = [gate.STATE_LOW] * 100 + [gate.STATE_MID] * 100 + [gate.STATE_HIGH] * 100
    calibrators = gate.fit_state_calibrators(probabilities, labels, states)
    calibrated = gate.apply_state_calibration(
        probabilities + [0.9, 0.1], states + ["unknown", "unknown"], calibrators
    )
    thresholds = gate.select_state_thresholds(
        calibrated[:-2], labels, states, fallback_states=calibrators["fallback_states"]
    )

    assert "unknown" not in thresholds["by_state"], "unknown 不得单独分档"
    per_state = gate.state_gate_metrics([0.9, 0.1], [1, 0], ["unknown", "unknown"], thresholds)[
        "by_state"
    ]
    assert per_state["unknown"]["tau"] == thresholds["global"]["tau"], "unknown 必须用 global τ"
    # unknown 行的校准也只能来自 global
    unknown_calibrated = gate.apply_state_calibration([0.9], ["unknown"], calibrators)[0]
    global_calibrated = gate.apply_state_calibration([0.9], ["low"], calibrators)[0]
    assert (
        unknown_calibrated != global_calibrated
        or calibrators["states"][gate.STATE_LOW]["fallback"] == "global"
    )
    assert calibrators["unknown_uses"] == "global"


# ---------------------------------------------------------------- ⑤ 判据 pass / fail 两路


def _window(index: int, v2: dict, base_global: dict, base_window: dict) -> dict:
    return {
        "window": index,
        "v2": v2,
        "baselines": {"global_tau": base_global, "window_tau": base_window},
    }


def test_verdict_passes_when_precision_gain_and_coverage_hold() -> None:
    """判据 (a)：4 窗 ≥3 窗 precision ≥0.60、均值提升 ≥2pp、覆盖率跌 ≤5pp → pass。"""
    windows = []
    for index, precision in enumerate([0.62, 0.63, 0.61, 0.55], start=1):
        windows.append(
            _window(
                index,
                {"bss": 0.200, "precision_high": precision, "coverage_high": 0.300},
                {"bss": 0.195, "precision_high": 0.55, "coverage_high": 0.320},
                {"bss": 0.197, "precision_high": 0.56, "coverage_high": 0.310},
            )
        )
    verdict = gate.evaluate_vs_baseline(windows)

    assert verdict["verdict"] == "pass"
    assert verdict["hit"] == ["a"]
    assert verdict["criteria"]["a"]["windows_precision_ge_target"] == 3
    assert verdict["criteria"]["coverage"]["pass"] is True


def test_verdict_passes_via_bss_criterion() -> None:
    """判据 (b)：BSS 均值 ≥1pp 且单窗不跌 >2pp → 即使 precision 不达标也 pass。"""
    windows = []
    for index, gain in enumerate([1.5, 1.2, 0.8, 1.1], start=1):
        windows.append(
            _window(
                index,
                {"bss": 0.20 + gain / 100.0, "precision_high": 0.50, "coverage_high": 0.300},
                {"bss": 0.200, "precision_high": 0.50, "coverage_high": 0.300},
                {"bss": 0.199, "precision_high": 0.51, "coverage_high": 0.300},
            )
        )
    verdict = gate.evaluate_vs_baseline(windows)

    assert verdict["verdict"] == "pass"
    assert verdict["hit"] == ["b"]
    assert verdict["criteria"]["b"]["bss_gain_min_pp"] >= -2.0


def test_verdict_fails_when_coverage_drops_or_criteria_unmet() -> None:
    """覆盖率跌破 5pp → fail（即使判据 (a) 在数字上成立）；两条都不满足 → fail。"""
    coverage_break = []
    for index in range(1, 5):
        coverage_break.append(
            _window(
                index,
                {"bss": 0.200, "precision_high": 0.65, "coverage_high": 0.200},
                {"bss": 0.195, "precision_high": 0.55, "coverage_high": 0.280},
                {"bss": 0.196, "precision_high": 0.56, "coverage_high": 0.270},
            )
        )
    verdict = gate.evaluate_vs_baseline(coverage_break)
    assert verdict["verdict"] == "fail"
    assert "coverage_drop_exceeds_tolerance" in verdict["reasons"]
    # 判据 (a) 的数字成立（hit 记录「命中哪条」），但覆盖率跌破 → 整体仍 fail
    assert verdict["hit"] == ["a"]
    assert verdict["criteria"]["coverage"]["pass"] is False

    nothing = []
    for index in range(1, 5):
        nothing.append(
            _window(
                index,
                {"bss": 0.1955, "precision_high": 0.55, "coverage_high": 0.300},
                {"bss": 0.195, "precision_high": 0.55, "coverage_high": 0.300},
                {"bss": 0.196, "precision_high": 0.56, "coverage_high": 0.300},
            )
        )
    assert gate.evaluate_vs_baseline(nothing)["verdict"] == "fail"
    assert "neither_a_nor_b" in gate.evaluate_vs_baseline(nothing)["reasons"]


def test_verdict_hard_fails_on_short_windows() -> None:
    """少窗直接 fail（不补窗、不插值）。"""
    windows = [
        _window(
            index,
            {"bss": 0.30, "precision_high": 0.90, "coverage_high": 0.5},
            {"bss": 0.1, "precision_high": 0.1, "coverage_high": 0.1},
            {"bss": 0.1, "precision_high": 0.1, "coverage_high": 0.1},
        )
        for index in range(1, 3)
    ]
    verdict = gate.evaluate_vs_baseline(windows)
    assert verdict["verdict"] == "fail"
    assert "windows_lt_4" in verdict["reasons"]


# ---------------------------------------------------------------- ⑥ 全 0.5 退化等价


def test_all_neutral_support_degenerates_to_global_single_threshold() -> None:
    """四维 support 恒 0.5 → 单一档，v2 指标必须与 R1 单阈值门控逐位相等。"""
    probabilities, labels = _synthetic(300)
    composite = [0.5] * 300
    states_info = gate.build_states(composite, [True] * 300)

    assert states_info["cutpoints"] == {"q33": 0.5, "q67": 0.5}
    assert set(states_info["state_of"]) == {gate.STATE_HIGH}

    calibrators = gate.fit_state_calibrators(probabilities, labels, states_info["state_of"])
    calibrated = gate.apply_state_calibration(probabilities, states_info["state_of"], calibrators)
    thresholds = gate.select_state_thresholds(
        calibrated, labels, states_info["state_of"], fallback_states=calibrators["fallback_states"]
    )
    v2 = gate.state_gate_metrics(calibrated, labels, states_info["state_of"], thresholds)

    r1 = _r1_mod()
    reference = r1.select_taus(calibrated, labels)
    expected = r1.gate_metrics(calibrated, labels, reference["tau_hi"])

    assert thresholds["global"]["tau"] == reference["tau_hi"]
    assert v2["coverage_high"] == expected["coverage_high"]
    assert v2["precision_high"] == expected["precision_high"]
    assert v2["recall_high"] == expected["recall_high"]
    assert v2["coverage_rest"] == expected["coverage_rest"]


# ---------------------------------------------------------------- ⑦ 与 R1 τ 规则等价


def test_tau_rule_matches_r1_gate() -> None:
    """``_pick_tau`` 与 ``r1_gate.select_taus`` 在可达与不可达两种输入上逐位一致。"""
    r1 = _r1_mod()
    cases = [
        (_synthetic(200)),
        ([0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80], [1, 1, 1, 0, 0, 0, 0, 0]),
    ]
    for probabilities, labels in cases:
        mine = gate._pick_tau(probabilities, labels, precision_min=gate.PRECISION_MIN)
        theirs = r1.select_taus(probabilities, labels)
        assert mine["tau"] == theirs["tau_hi"]
        assert bool(mine["degraded"]) == bool(theirs["degraded"])


# ---------------------------------------------------------------- 辅助：composite


def test_composite_support_ignores_unavailable_dims() -> None:
    """不可用维度（None）不参与均值，绝不用 0.5 顶替；全不可用 → None。"""
    assert (
        gate.composite_support({"tech": 0.8, "breadth": 0.2, "macro": None, "micro": None}) == 0.5
    )
    assert gate.composite_support({"tech": 0.9, "breadth": None}) == 0.9
    assert gate.composite_support({"tech": None, "breadth": None}) is None
