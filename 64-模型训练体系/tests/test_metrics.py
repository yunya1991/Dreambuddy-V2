"""T3 RED — 指标口径测试（先红后绿）。

关键防线：口径必须与 29 域现存实现逐位对齐。
做法不是抄公式，而是用 AST 从 29 源码里原样取出 ``_brier`` / ``_balanced_accuracy``
两个函数执行，与 64 实现同数据比对（差异 ≤1e-9）。29 改了，测试会自动跟上。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
SOURCE_29 = BASE.parent / "29-事件驱动策略系统" / "event_driven" / "m1_model.py"

TOL = 1e-9

PROBS = [0.9, 0.8, 0.7, 0.6, 0.4, 0.3, 0.2, 0.1]
LABELS = [1, 1, 0, 1, 0, 0, 1, 0]
THRESHOLD = 0.55


def _load_29_functions(*names: str) -> dict:
    """从 29 域源码抽取纯函数执行，不 import 整个模块（避免重依赖与相对导入）。"""
    assert SOURCE_29.is_file(), f"29 源码不存在: {SOURCE_29}"
    tree = ast.parse(SOURCE_29.read_text(encoding="utf-8"))
    picked = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    missing = set(names) - {node.name for node in picked}
    assert not missing, f"29 源码缺少函数: {sorted(missing)}"
    namespace: dict = {}
    module = ast.Module(body=picked, type_ignores=[])
    exec(compile(module, str(SOURCE_29), "exec"), namespace)
    return namespace


@pytest.fixture(scope="module")
def ref29():
    return _load_29_functions("_brier", "_balanced_accuracy")


# ---------------------------------------------------------------- 与 29 逐位对齐


def test_brier_matches_29(metrics_mod, ref29):
    assert abs(metrics_mod.brier(PROBS, LABELS) - ref29["_brier"](PROBS, LABELS)) <= TOL


def test_brier_matches_29_on_extremes(metrics_mod, ref29):
    for probs, labels in [([0.0, 1.0], [0, 1]), ([0.5], [1]), ([1.0], [1])]:
        assert abs(metrics_mod.brier(probs, labels) - ref29["_brier"](probs, labels)) <= TOL


def test_balanced_accuracy_matches_29(metrics_mod, ref29):
    ours = metrics_mod.balanced_accuracy(PROBS, LABELS, THRESHOLD)
    theirs = ref29["_balanced_accuracy"](PROBS, LABELS, THRESHOLD)
    assert abs(ours - theirs) <= TOL


# ---------------------------------------------------------------- Brier


def test_brier_empty_returns_zero(metrics_mod):
    assert metrics_mod.brier([], []) == 0.0


def test_brier_perfect_is_zero(metrics_mod):
    assert metrics_mod.brier([1.0, 0.0], [1, 0]) == 0.0


def test_brier_known_value(metrics_mod):
    assert abs(metrics_mod.brier([0.9, 0.1], [1, 0]) - 0.01) <= TOL


def test_brier_weights_concentrate_on_subset(metrics_mod):
    probs, labels, weights = [0.9, 0.2], [0, 1], [1.0, 0.0]
    assert abs(metrics_mod.brier(probs, labels, weights) - 0.81) <= TOL


def test_brier_rejects_length_mismatch(metrics_mod):
    with pytest.raises(ValueError):
        metrics_mod.brier([0.5, 0.5], [1])


# ---------------------------------------------------------------- AUC


def test_auc_perfect_separation(metrics_mod):
    assert metrics_mod.auc([0.9, 0.8, 0.2, 0.1], [1, 1, 0, 0]) == 1.0


def test_auc_reversed_separation(metrics_mod):
    assert metrics_mod.auc([0.1, 0.2, 0.8, 0.9], [1, 1, 0, 0]) == 0.0


def test_auc_all_ties_is_half(metrics_mod):
    assert metrics_mod.auc([0.5, 0.5, 0.5, 0.5], [1, 0, 1, 0]) == 0.5


def test_auc_single_class_is_degenerate_half(metrics_mod):
    assert metrics_mod.auc([0.9, 0.8, 0.7], [1, 1, 1]) == 0.5


def test_auc_partial_tie_handled(metrics_mod):
    # 4 个正负对：3 胜 + 1 平 → (3 + 0.5) / 4 = 0.875
    probs, labels = [0.5, 0.5, 0.9, 0.1], [1, 0, 1, 0]
    assert abs(metrics_mod.auc(probs, labels) - 0.875) <= TOL


# ---------------------------------------------------------------- 命中率


def test_direction_hit_threshold_is_inclusive(metrics_mod):
    assert metrics_mod.direction_hit([0.55, 0.54], [1, 0], 0.55) == 1.0


def test_direction_hit_constant_up_equals_base_rate(metrics_mod):
    labels = [1] * 55 + [0] * 45
    probs = [0.9] * 100
    assert abs(metrics_mod.direction_hit(probs, labels, 0.5) - 0.55) <= TOL


# ---------------------------------------------------------------- 校准分箱


def test_reliability_bins_returns_ten_bins(metrics_mod):
    bins = metrics_mod.reliability_bins(PROBS, LABELS, bins=10)
    assert len(bins) == 10
    lowers = [item["lower"] for item in bins]
    assert lowers == sorted(lowers)
    assert bin_lowest(bins) == 0.0
    assert abs(bin_highest(bins) - 1.0) <= TOL


def test_reliability_bins_observed_rate(metrics_mod):
    probs = [0.95] * 100
    labels = [1] * 90 + [0] * 10
    bins = metrics_mod.reliability_bins(probs, labels, bins=10)
    top = bins[-1]
    assert top["n"] == 100
    assert abs(top["observed_rate"] - 0.9) <= TOL
    assert abs(top["mean_prob"] - 0.95) <= TOL
    assert abs(top["gap"] - (-0.05)) <= TOL


def test_reliability_bins_marks_empty_bins(metrics_mod):
    bins = metrics_mod.reliability_bins([0.05], [1], bins=10)
    assert bins[0]["n"] == 1
    for item in bins[1:]:
        assert item["n"] == 0
        assert item["mean_prob"] is None


def bin_lowest(bins):
    return min(item["lower"] for item in bins)


def bin_highest(bins):
    return max(item["upper"] for item in bins)


# ---------------------------------------------------------------- 成对胜率（§15.4）


def test_paired_win_rate_identical_is_half(metrics_mod):
    assert abs(metrics_mod.paired_win_rate(PROBS, PROBS, LABELS) - 0.5) <= TOL


def test_paired_win_rate_better_candidate(metrics_mod):
    base = [0.5] * len(LABELS)
    assert metrics_mod.paired_win_rate(PROBS, base, LABELS) > 0.5


def test_paired_win_rate_ties_count_half(metrics_mod):
    # 两个样本完全同分 → 胜率 0.5
    assert abs(metrics_mod.paired_win_rate([0.3, 0.3], [0.3, 0.3], [1, 0]) - 0.5) <= TOL


# ---------------------------------------------------------------- 退化输入不炸


def test_degenerate_inputs_have_defined_behavior(metrics_mod):
    assert metrics_mod.auc([], []) == 0.5
    assert metrics_mod.direction_hit([], [], 0.5) == 0.0
    assert metrics_mod.paired_win_rate([], [], []) == 0.5
    assert metrics_mod.balanced_accuracy([], [], 0.5) == 0.0
