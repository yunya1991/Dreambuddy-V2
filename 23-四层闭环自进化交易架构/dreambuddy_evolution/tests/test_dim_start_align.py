"""P0-2 维度起点对齐 walk-forward 的单测。"""

import numpy as np

from dreambuddy_evolution.core.dimension_mapping import dim_start_aligned_train_end


def test_all_dims_start_at_zero_uses_base_fraction():
    presence = np.ones((1000, 2))
    end = dim_start_aligned_train_end(presence, 0.7, min_train_samples=100, min_oos_samples=100)
    assert end == 700


def test_late_dim_extends_train_end_to_include_its_window():
    presence = np.zeros((1000, 2))
    presence[:, 0] = 1.0  # 全程可用
    presence[800:, 1] = 1.0  # 800 之后才有数据
    end = dim_start_aligned_train_end(presence, 0.7, min_train_samples=100, min_oos_samples=100)
    # base=700，晚维起点 800 + 100 = 900；OOS 预留 100 → 上限 900
    assert end == 900


def test_alignment_never_eats_oos_budget():
    presence = np.zeros((1000, 1))
    presence[980:, 0] = 1.0  # 极晚起点
    end = dim_start_aligned_train_end(presence, 0.7, min_train_samples=100, min_oos_samples=100)
    assert end == 900  # 980+100=1080 被 N-min_oos=900 截断


def test_no_oos_reserve_keeps_full_range():
    presence = np.zeros((1000, 1))
    presence[950:, 0] = 1.0
    end = dim_start_aligned_train_end(presence, 0.7, min_train_samples=10, min_oos_samples=0)
    assert end == 960


def test_empty_presence_returns_zero():
    end = dim_start_aligned_train_end(np.zeros((0, 2)), 0.7, 100, 100)
    assert end == 0
