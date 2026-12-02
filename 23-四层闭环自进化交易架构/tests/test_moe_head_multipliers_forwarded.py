"""RED: _MoEDriftNet.forward 必须把 head_multipliers 透传给每个 expert。

背景（FIXLIST-cross-validation-mult-degraded-20261202 #1）：
云端 16 天 15308 条 cv 记录中，gate 产出 2196 条非均匀 head_adjustment，
但 dim_strengths 恒为 head 数先验 (0.375, 0.375, 0.25)。
根因：_MoEDriftNet.forward 调用 expert 时未透传第 8 参 head_multipliers，
每个 expert 的 cross_attn 收到 None → FAIL-OPEN → 权重恒均匀。

断言口径：cross_attn 内 weights = softmax(scores) * mult，
last_attn_weights 保存的是 mult 之后的权重，因此每个 head 沿因子维求和
应等于该 head 的 mult 值（softmax 行和为 1）。
"""

from __future__ import annotations

import pytest

torch = pytest.importorskip("torch")

from dreambuddy_evolution.core import attention_shadow as ash  # noqa: E402
from dreambuddy_evolution.core.neural_sde_model import _MoEDriftNet  # noqa: E402

N_HEADS = 8
MULT = [1.06, 0.96, 1.06, 1.0, 1.06, 0.96, 1.0, 0.96]


def _build_moe() -> _MoEDriftNet:
    return _MoEDriftNet(
        n_experts=3,
        use_cross_attention=True,
        exogenous_factor_dim=6,
        cross_attn_dim=32,
        cross_attn_heads=N_HEADS,
    )


def _forward(moe: _MoEDriftNet, head_multipliers):
    y = torch.randn(4, 1)
    ef = torch.randn(4, 6, 1)
    t = torch.tensor(0.0)
    return moe(t, y, None, None, None, None, ef, head_multipliers=head_multipliers)


def test_moe_forwards_head_multipliers_to_every_expert():
    moe = _build_moe()
    moe.eval()
    with torch.no_grad():
        _forward(moe, torch.tensor(MULT, dtype=torch.float32))
    mult = torch.tensor(MULT)
    for i, expert in enumerate(moe.experts):
        w = expert.cross_attn.last_attn_weights
        assert w is not None, f"expert {i} cross_attn 未产生权重"
        sums = w.sum(dim=-1).reshape(-1, N_HEADS)
        # 每个样本每个 head 的和都应等于对应 mult
        expected = mult.unsqueeze(0).expand(sums.size(0), -1)
        assert torch.allclose(
            sums, expected, atol=1e-5
        ), f"expert {i} 未收到 head_multipliers：per-head sums={sums[0].tolist()}"


def test_moe_mult_breaks_uniform_dim_strengths():
    """mult 经 MoE 透传后，aggregate_attention 的 dim_strengths 必须偏离先验。"""
    moe = _build_moe()
    moe.eval()
    with torch.no_grad():
        _forward(moe, torch.tensor(MULT, dtype=torch.float32))
    agg = ash.aggregate_attention(moe.experts[-1].cross_attn.last_attn_weights)
    assert agg["available"], agg.get("error")
    ds = agg["dim_strengths"]
    prior = {"technical": 0.375, "fundamental": 0.375, "macro": 0.25}
    assert any(
        abs(ds[k] - prior[k]) > 1e-3 for k in prior
    ), f"dim_strengths 仍为 head 数先验，mult 未生效: {ds}"


def test_moe_none_mult_keeps_uniform_failopen():
    """对照：mult=None 时保持 FAIL-OPEN 均匀先验（确保测试本身有判别力）。"""
    moe = _build_moe()
    moe.eval()
    with torch.no_grad():
        _forward(moe, None)
    agg = ash.aggregate_attention(moe.experts[-1].cross_attn.last_attn_weights)
    assert agg["available"]
    ds = agg["dim_strengths"]
    assert abs(ds["technical"] - 0.375) < 1e-4
    assert abs(ds["fundamental"] - 0.375) < 1e-4
    assert abs(ds["macro"] - 0.25) < 1e-4
