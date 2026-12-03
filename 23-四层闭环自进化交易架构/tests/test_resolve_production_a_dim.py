"""RED/GREEN: #3 生产 _a_dim 切换 — resolve_production_a_dim 决策契约.

规格：attention 开启且可用时，优先取 factor_level A_dim（有判别力）；
factor_level 关闭/不可用则回退 head-sum；再回退 identifier/legacy。
"""

from __future__ import annotations

from dreambuddy_evolution.core.attention_shadow import resolve_production_a_dim


def _shadow(available=True, head="technical", fl_available=True, fl="fundamental"):
    return {
        "available": available,
        "a_dim_attention": head,
        "factor_level": {"available": fl_available, "A_dim": fl},
        "dim_strengths": {"technical": 0.375, "fundamental": 0.375, "macro": 0.25},
    }


class TestResolveProductionADim:
    def test_prefers_factor_level_when_available(self):
        adim, src = resolve_production_a_dim(_shadow(), legacy="macro")
        assert adim == "fundamental"
        assert src == "attention_factor_level"

    def test_rollback_switch_uses_head_sum(self):
        adim, src = resolve_production_a_dim(_shadow(), legacy="macro", factor_level_enabled=False)
        assert adim == "technical"  # head-sum
        assert src == "attention_head_sum"

    def test_factor_level_unavailable_falls_back_head_sum(self):
        adim, src = resolve_production_a_dim(_shadow(fl_available=False), legacy="macro")
        assert adim == "technical"
        assert src == "attention_head_sum"

    def test_attention_unavailable_uses_identifier(self):
        adim, src = resolve_production_a_dim(
            _shadow(available=False), identifier_3="macro", legacy="technical"
        )
        assert adim == "macro"
        assert src == "identifier_c_to_3"

    def test_all_off_uses_legacy(self):
        adim, src = resolve_production_a_dim(
            None, identifier_3=None, legacy="technical", attention_enabled=False
        )
        assert adim == "technical"
        assert src == "legacy"

    def test_attention_enabled_false_ignores_shadow(self):
        """attention 总开关关闭时，即使 shadow 有 factor_level 也不采用."""
        adim, src = resolve_production_a_dim(
            _shadow(), identifier_3="macro", legacy="technical", attention_enabled=False
        )
        assert adim == "macro"
        assert src == "identifier_c_to_3"
