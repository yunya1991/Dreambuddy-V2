"""RED/GREEN: #3/#4 回放样本聚合 -> 决策报告契约测试.

回放脚本 (scripts/replay_shadow_backtest.py) 逐窗口调用模型 forecast 后，
用 compute_a_dim_shadow 收割 shadow 样本；本测试锁定 summarize_samples 的语义：

#3 核心判据（回答「factor_level 是否比 head-sum 有判别力」）：
  - head-sum 在共识期卡死先验 -> 跨样本 A_dim 唯一值=1、strength 跨样本 std≈0
  - factor_level 随样本变化 -> 跨样本 A_dim 唯一值>1、strength 跨样本 std≫0

#4 核心判据（回答「last / weighted_avg / top1 是否分化」）：
  - router 近确定性比例、top1 与 last_expert 的 A_dim 分歧率
  - weighted_avg 与 top1 的 A_dim 分歧率（hard routing 时应趋于 0）
"""

from __future__ import annotations

import math

import pytest
from dreambuddy_evolution.scripts.replay_shadow_backtest import summarize_samples


def _shadow(
    head_adim="technical",
    head_dims=(0.375, 0.375, 0.25),
    fl_adim="fundamental",
    fl_dims=(0.5, 0.3, 0.2),
    last="technical",
    avg="technical",
    top1="technical",
    max_w=0.333,
    near_det=False,
):
    return {
        "available": True,
        "a_dim_attention": head_adim,
        "dim_strengths": {
            "technical": head_dims[0],
            "fundamental": head_dims[1],
            "macro": head_dims[2],
        },
        "factor_level": {
            "available": True,
            "A_dim": fl_adim,
            "dim_strengths": {
                "technical": fl_dims[0],
                "fundamental": fl_dims[1],
                "macro": fl_dims[2],
            },
            "entropy": 1.0,
        },
        "moe_policy_compare": {
            "available": True,
            "policies": {
                "last_expert": {
                    "available": True,
                    "A_dim": last,
                    "factor_level": {"available": True, "A_dim": last},
                },
                "weighted_avg": {
                    "available": True,
                    "A_dim": avg,
                    "factor_level": {"available": True, "A_dim": avg},
                },
                "router_top1": {
                    "available": True,
                    "A_dim": top1,
                    "factor_level": {"available": True, "A_dim": top1},
                },
            },
            "router": {"max_w": max_w, "near_deterministic": near_det, "top1_idx": 0},
        },
    }


class TestSummarizeSamples:
    def test_head_sum_stuck_but_factor_level_discriminates(self):
        """head-sum 恒先验 (A_dim 唯一=1, std≈0)；factor_level 三相随样本变化."""
        samples = [
            _shadow(fl_adim="technical", fl_dims=(0.6, 0.25, 0.15)),
            _shadow(fl_adim="fundamental", fl_dims=(0.2, 0.65, 0.15)),
            _shadow(fl_adim="macro", fl_dims=(0.2, 0.25, 0.55)),
        ]
        rep = summarize_samples(samples)
        hs, fl = rep["head_sum"], rep["factor_level"]
        assert rep["n_samples"] == 3
        assert hs["adim_unique"] == 1  # 卡死
        assert fl["adim_unique"] == 3  # 有判别力
        assert hs["strength_std_max"] < 1e-6  # 跨样本几乎不变
        assert fl["strength_std_max"] > 0.1  # 跨样本显著变化
        assert rep["factor_level_vs_headsum"]["adim_diff_rate"] == pytest.approx(2 / 3)
        assert rep["factor_level_vs_headsum"]["strength_std_gain"] > 0.1

    def test_divergence_rate_and_unique_counts(self):
        """head-sum A_dim 部分变化时 adim_unique 与 diff_rate 正确统计."""
        samples = [
            _shadow(head_adim="technical", fl_adim="technical"),
            _shadow(head_adim="technical", fl_adim="fundamental"),
            _shadow(head_adim="macro", fl_adim="fundamental"),
            _shadow(head_adim="macro", fl_adim="fundamental"),
        ]
        rep = summarize_samples(samples)
        assert rep["head_sum"]["adim_unique"] == 2
        # factor_level 与 head_sum A_dim 相同仅 1/4 (第1条)，其余 3 条不同
        assert math.isclose(rep["factor_level_vs_headsum"]["adim_diff_rate"], 0.75)

    def test_moe_policy_differentiation(self):
        """非均匀 router：top1 与 last 分化；weighted_avg 跟 top1."""
        samples = [
            _shadow(last="technical", avg="macro", top1="macro", max_w=0.8, near_det=True),
            _shadow(last="fundamental", avg="macro", top1="macro", max_w=0.7, near_det=False),
        ]
        rep = summarize_samples(samples)
        moe = rep["moe"]
        assert moe["available_rate"] == 1.0
        assert math.isclose(moe["top1_vs_last_adim_diff_rate"], 1.0)
        assert math.isclose(moe["weighted_avg_vs_top1_adim_diff_rate"], 0.0)
        assert math.isclose(moe["router_near_deterministic_rate"], 0.5)
        assert moe["policy_adim_unique"]["last_expert"] == 2
        assert moe["policy_adim_unique"]["router_top1"] == 1
        # factor_level 口径同样分化（且与 head-sum 口径一致方向）
        assert math.isclose(moe["top1_vs_last_factorlevel_diff_rate"], 1.0)
        assert math.isclose(moe["weighted_avg_vs_top1_factorlevel_diff_rate"], 0.0)

    def test_handles_unavailable_and_empty(self):
        assert summarize_samples([])["n_samples"] == 0

        bad = {
            "available": False,
            "dim_strengths": {},
            "factor_level": {"available": False, "A_dim": None, "dim_strengths": {}},
            "moe_policy_compare": {"available": False, "policies": {}, "router": {}},
        }
        rep = summarize_samples([bad])
        assert rep["n_samples"] == 1
        assert rep["head_sum"]["available_rate"] == 0.0
        assert rep["factor_level"]["available_rate"] == 0.0
        assert rep["moe"]["available_rate"] == 0.0
