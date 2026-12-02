"""RED/GREEN: #3 因子级聚合 shadow 对比（FIXLIST-cross-validation-mult-degraded-20261202 #3）.

背景：共识期 head_multipliers 恒 1.0，`aggregate_attention` 对每 head 沿因子维求和
（softmax 行和恒 1）→ 每 head strength=1.0 → dim_strengths 恒为先验
(0.375, 0.375, 0.25)，A_dim 恒 technical，无判别力。

本测试验证新增的「因子级聚合」侧车字段：
  - 跨 head 求和得到每因子总注意力质量，按因子归属的 3 维归一化；
  - 共识期（mult 均匀）下，当注意力质量集中在 macro 因子时，
    head-sum 仍为先验 technical，而 factor_level 判别为 macro —— 证明判别力差异。

纯观测字段，不改变生产 `_a_dim` 选择。
"""

from __future__ import annotations

from dreambuddy_evolution.core import attention_shadow as ash
from dreambuddy_evolution.core.dimension_mapping import FACTOR_INDEX_TO_3

N_FACTORS = 36
N_HEADS = 8


def _bh1n(rows):
    """构造 (B=1, H, 1, N) nested list 权重；rows 为 H 个长度 N 的列表."""
    batch0 = [[list(r)] for r in rows]  # 每个 head = [row]，长度 1
    return [batch0]


def _uniform_rows(peak_idx, peak_mass=0.9):
    """每个 head 把 peak_mass 放在 peak_idx，其余均分；每行和 = 1.0."""
    rows = []
    rest = (1.0 - peak_mass) / (N_FACTORS - 1)
    for _ in range(N_HEADS):
        row = [rest] * N_FACTORS
        row[peak_idx] = peak_mass
        rows.append(row)
    return rows


class TestFactorLevelAggregation:
    def test_factor_index_to_3_resolves(self):
        """FACTOR_INDEX_TO_3 必须解析为长度 36 的 3 维标签列表."""
        assert FACTOR_INDEX_TO_3 is not None, "torch 不可用导致映射未构建"
        assert len(FACTOR_INDEX_TO_3) == N_FACTORS
        # C4=index18 → macro, C2=index7 → technical, C1=index0 → fundamental
        assert FACTOR_INDEX_TO_3[0] == "fundamental"
        assert FACTOR_INDEX_TO_3[7] == "technical"
        assert FACTOR_INDEX_TO_3[18] == "macro"
        assert FACTOR_INDEX_TO_3[31] == "macro"
        assert all(d in ("technical", "fundamental", "macro") for d in FACTOR_INDEX_TO_3)

    def test_consensus_headsum_stuck_at_prior_but_factorlevel_discriminates(self):
        """共识期(uniform)：head-sum 恒先验 technical，factor_level 识别 macro 焦点."""
        # 注意力质量集中在 factor 18 (C4 → macro)
        weights = _bh1n(_uniform_rows(peak_idx=18, peak_mass=0.9))

        head_sum = ash.aggregate_attention(weights)
        assert head_sum["available"] is True
        # head-sum：每 head 和 =1.0 → 先验 (technical 3, fundamental 3, macro 2)
        assert head_sum["A_dim"] == "technical"

        factor_level = ash.aggregate_attention_factor_level(weights)
        assert factor_level["available"] is True, factor_level.get("error")
        assert factor_level["A_dim"] == "macro", factor_level
        assert factor_level["dim_strengths"]["macro"] > 0.5

    def test_factorlevel_technical_focus(self):
        """注意力集中在 technical 因子 (C2 index7) → factor_level A_dim=technical."""
        weights = _bh1n(_uniform_rows(peak_idx=7, peak_mass=0.9))
        fl = ash.aggregate_attention_factor_level(weights)
        assert fl["available"] is True
        assert fl["A_dim"] == "technical"
        assert fl["dim_strengths"]["technical"] > 0.5

    def test_factorlevel_available_false_on_none(self):
        assert ash.aggregate_attention_factor_level(None)["available"] is False

    def test_factorlevel_length_mismatch_failopen(self):
        """N 与 factor_dims 长度不符 → FAIL-OPEN available=False，不抛异常."""
        short = _bh1n([[0.5, 0.5]] * N_HEADS)  # N=2 ≠ 36
        fl = ash.aggregate_attention_factor_level(short)
        assert fl["available"] is False
        assert "error" in fl

    def test_compute_shadow_emits_factor_level_sidecar(self):
        """compute_a_dim_shadow 必须返回 factor_level 侧车块，且不污染主字段."""
        weights = _bh1n(_uniform_rows(peak_idx=18, peak_mass=0.9))
        shadow = ash.compute_a_dim_shadow({"dimension": "C4"}, attn_weights=weights)
        # 主字段（head-sum）保持现有行为
        assert shadow["available"] is True
        assert shadow["a_dim_attention"] == "technical"  # head-sum 先验
        # 侧车块存在且自描述
        assert "factor_level" in shadow
        fl = shadow["factor_level"]
        assert fl["available"] is True
        assert fl["A_dim"] == "macro"
        assert fl["agreement_with_identifier"] is True  # identifier=C4→macro
        assert "agreement_with_headsum" in fl
        assert "entropy" in fl

    def test_compute_shadow_factor_level_unavailable_when_no_weights(self):
        ash.clear_last_attn_weights()
        shadow = ash.compute_a_dim_shadow({"dimension": "C1"})
        assert shadow["available"] is False
        assert shadow["factor_level"]["available"] is False
