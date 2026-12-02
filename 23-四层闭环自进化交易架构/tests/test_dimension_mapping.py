"""c_dim_to_three 维度口径兼容测试（FIXLIST #5）。

primary_contradiction.dimension 有时直接是 3 维标签（如 'fundamental'），
c_dim_to_three 此前只认 C1/C2 等子维度 → 返回 None →
attention_shadow.a_dim_identifier 恒 None，shadow 对比 agreement 失效。
"""

from dreambuddy_evolution.core.dimension_mapping import c_dim_to_three


def test_c_subdims_map_to_three():
    assert c_dim_to_three("C1") == "fundamental"
    assert c_dim_to_three("C2") == "technical"
    assert c_dim_to_three("C4") == "macro"
    assert c_dim_to_three("news") == "technical"


def test_three_dim_labels_pass_through():
    """已是 3 维标签的输入必须原样返回，而不是 None。"""
    assert c_dim_to_three("fundamental") == "fundamental"
    assert c_dim_to_three("technical") == "technical"
    assert c_dim_to_three("macro") == "macro"


def test_unknown_and_non_string_fail_open():
    assert c_dim_to_three("C99") is None
    assert c_dim_to_three(None) is None
    assert c_dim_to_three(123) is None
    assert c_dim_to_three("") is None
