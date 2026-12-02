"""RED/GREEN: #4 Phase A MoE shadow 权重三策略对照（FIXLIST #4）.

背景：`_MoEDriftNet.forward` 循环 3 个 expert，每个 expert 内部调
`record_last_attn_weights` 覆盖全局 `_LAST_ATTN_WEIGHTS` → shadow 只看到
最后一个 expert (expert2)，与 router 实际路由无关。生产 `enable_attention_a_dim=True`
下这会扭曲裁决 A_dim。

Phase A（不切生产）：instrument MoE 记录 per-expert 权重 + router 权重，
在 `compute_a_dim_shadow` 追加 `moe_policy_compare` 侧车块，同一份权重下算
三种策略的 A_dim：last_expert（当前/buggy）/ weighted_avg / router_top1，
跑一轮后离线对比再选策略。生产 `_LAST_ATTN_WEIGHTS`（=last expert）语义不变。
"""

from __future__ import annotations

import pytest

torch = pytest.importorskip("torch")

from dreambuddy_evolution.core import attention_shadow as ash  # noqa: E402
from dreambuddy_evolution.core.neural_sde_model import _MoEDriftNet  # noqa: E402

N_HEADS = 8


def _head_weights(values):
    """构造 (B=1, H=8, 1, N=1) 权重；每个 head 单因子值 = values[h]."""
    batch0 = [[[float(v)]] for v in values]  # 每个 head = [row]，row=[v]
    return [batch0]


# 三个 expert 的注意力分布（head-sum 口径）：
#   DEFAULT_C_DIMENSIONS = (C1,C2,C3,C4,C6,C7,C8,news)
#   fundamental ← heads 0,2,4 ; technical ← 1,5,7 ; macro ← 3,6
EXP0_TECH = [0.1, 0.9, 0.1, 0.1, 0.1, 0.9, 0.1, 0.9]  # → technical
EXP1_MACRO = [0.1, 0.1, 0.1, 0.9, 0.1, 0.1, 0.9, 0.1]  # → macro
EXP2_FUND = [0.9, 0.1, 0.9, 0.1, 0.9, 0.1, 0.1, 0.1]  # → fundamental


class TestMoePolicyCompare:
    def test_policies_pick_correct_experts(self):
        experts = [_head_weights(EXP0_TECH), _head_weights(EXP1_MACRO), _head_weights(EXP2_FUND)]
        router = [0.8, 0.1, 0.1]  # top1 = expert0
        cmp = ash.aggregate_moe_policy_compare(experts, router)
        assert cmp["available"] is True, cmp.get("reason")
        policies = cmp["policies"]
        assert policies["last_expert"]["A_dim"] == "fundamental"  # expert2
        assert policies["router_top1"]["A_dim"] == "technical"  # expert0
        assert policies["router_top1"]["expert_idx"] == 0
        # weighted_avg 由 router 主导 → 也应偏 technical（top1 权重 0.8）
        assert policies["weighted_avg"]["A_dim"] == "technical"

    def test_top1_differs_from_last(self):
        """当 top1 ≠ last expert 时，两策略 A_dim 必须不同（证明对照有意义）."""
        experts = [_head_weights(EXP0_TECH), _head_weights(EXP1_MACRO), _head_weights(EXP2_FUND)]
        cmp = ash.aggregate_moe_policy_compare(experts, [0.8, 0.1, 0.1])
        pol = cmp["policies"]
        assert pol["router_top1"]["A_dim"] != pol["last_expert"]["A_dim"]

    def test_router_stats(self):
        experts = [_head_weights(EXP0_TECH) for _ in range(3)]
        cmp = ash.aggregate_moe_policy_compare(experts, [0.5, 0.3, 0.2])
        r = cmp["router"]
        assert r["n_experts"] == 3
        assert abs(r["max_w"] - 0.5) < 1e-9
        assert abs(r["top1_gap"] - 0.2) < 1e-9  # 0.5 - 0.3
        assert r["top1_idx"] == 0
        assert r["near_deterministic"] is False  # max_w < 0.8
        assert r["entropy"] > 0

    def test_router_near_deterministic_flag(self):
        experts = [_head_weights(EXP0_TECH) for _ in range(3)]
        cmp = ash.aggregate_moe_policy_compare(experts, [0.9, 0.05, 0.05])
        assert cmp["router"]["near_deterministic"] is True  # max_w >= 0.8

    def test_unavailable_when_no_experts(self):
        cmp = ash.aggregate_moe_policy_compare(None, None)
        assert cmp["available"] is False

    def test_compute_shadow_emits_moe_sidecar(self):
        """record MoE 缓存后，compute_a_dim_shadow 必须带 moe_policy_compare 侧车."""
        ash.clear_last_moe_weights()
        experts = [_head_weights(EXP0_TECH), _head_weights(EXP1_MACRO), _head_weights(EXP2_FUND)]
        ash.record_last_moe_expert_weights(experts)
        ash.record_last_moe_router_weights([0.8, 0.1, 0.1])
        shadow = ash.compute_a_dim_shadow(
            {"dimension": "C2"}, attn_weights=_head_weights(EXP2_FUND)
        )
        assert "moe_policy_compare" in shadow
        mpc = shadow["moe_policy_compare"]
        assert mpc["available"] is True
        assert mpc["policies"]["router_top1"]["A_dim"] == "technical"
        # 主字段（last_expert = 当前生产行为）不受影响
        assert shadow["a_dim_attention"] == "fundamental"

    def test_compute_shadow_moe_sidecar_absent_without_cache(self):
        ash.clear_last_moe_weights()
        ash.clear_last_attn_weights()
        shadow = ash.compute_a_dim_shadow({"dimension": "C2"})
        assert shadow["moe_policy_compare"]["available"] is False


class TestMoEDriftRecordsPerExpert:
    """集成：真实 _MoEDriftNet forward 后必须填充 3 个 expert 权重 + router 权重."""

    def _build(self):
        return _MoEDriftNet(
            n_experts=3,
            use_cross_attention=True,
            exogenous_factor_dim=6,
            cross_attn_dim=32,
            cross_attn_heads=N_HEADS,
        )

    def test_forward_records_moe_caches(self):
        moe = self._build()
        moe.eval()
        ash.clear_last_moe_weights()
        with torch.no_grad():
            y = torch.randn(4, 1)
            ef = torch.randn(4, 6, 1)
            moe(torch.tensor(0.0), y, None, None, None, None, ef)
        experts = ash.get_last_moe_expert_weights()
        router = ash.get_last_moe_router_weights()
        assert experts is not None and len(experts) == 3
        assert router is not None
        # 三策略对照可用
        cmp = ash.aggregate_moe_policy_compare(experts, router)
        assert cmp["available"] is True
        assert cmp["router"]["n_experts"] == 3
