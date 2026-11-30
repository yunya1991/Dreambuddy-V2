"""G-09 A/B/C/D/E/F 分层回放单元测试（可计算代理 §6）。

口径：
    A=矩阵；B=A+统计；C=B+LLM（现有准入）；
    D=B+credibility；E=D+capacity；F=E+positioning/regime；
    * 每层只乘强度因子，不改方向；缺失字段因子=1（FAIL-OPEN，不臆造）；
    * C 准入判定与既有口径完全一致（llm_live_allowed 不变）；
    * 各组输出 Brier/命中/误平成本；F 额外按 regime 分层。

本文件为 RED 阶段：D/E/F 不存在时失败。
"""

from __future__ import annotations  # noqa: I001

import pytest


def _mod():
    import event_driven.abc_replay as m

    return m


def _sample(**kw):
    base = {
        "event_id": kw.pop("event_id", "e1"),
        "asset_class": "crypto_l1l2",
        "matrix_score": 0.8,
        "stat": {"score": 0.8, "usable": True},
        "llm": None,
        "forward_return": 0.02,
        "close_cost": 0.001,
    }
    base.update(kw)
    return base


# ================================================================
# A. 分层分数
# ================================================================


def test_layered_variants_monotone_with_factors():
    m = _mod()
    plain = m.variant_scores([_sample()])
    low = m.variant_scores([_sample(credibility=0.0, capacity=0.0, positioning=0.95)])
    assert low["b"][0] == pytest.approx(plain["b"][0])
    assert low["d"][0] < plain["d"][0]
    assert low["e"][0] < low["d"][0]
    assert low["f"][0] < low["e"][0]


def test_missing_factors_no_change():
    m = _mod()
    scores = m.variant_scores([_sample()])
    # 缺 credibility/capacity/positioning → D=E=F=B（不臆造）
    assert scores["d"][0] == pytest.approx(scores["b"][0])
    assert scores["e"][0] == pytest.approx(scores["b"][0])
    assert scores["f"][0] == pytest.approx(scores["b"][0])


def test_all_six_variants_present():
    m = _mod()
    scores = m.variant_scores([_sample()])
    assert set(scores) == {"a", "b", "c", "d", "e", "f"}
    assert all(len(v) == 1 for v in scores.values())


def test_direction_sign_preserved():
    m = _mod()
    scores = m.variant_scores([_sample(matrix_score=-0.8, stat={"score": -0.8, "usable": True})])
    assert scores["b"][0] < 0
    assert scores["d"][0] < 0
    assert scores["f"][0] < 0


# ================================================================
# B. evaluate 输出与 C 准入不变
# ================================================================


def test_evaluate_returns_layer_metrics_and_regime_breakdown():
    rows = [
        _sample(event_id=f"e{i}", credibility=0.9, capacity=0.9, positioning=0.5, regime="risk_on")
        for i in range(40)
    ]
    result = _mod().evaluate_samples(rows)
    for key in ("d", "e", "f"):
        assert key in result
        assert {"brier", "hit_rate", "wrong_close_cost"} <= set(result[key])
    assert "f_by_regime" in result
    assert "risk_on" in result["f_by_regime"]


def test_llm_admission_unchanged_by_layers():
    rows = [
        _sample(event_id=f"e{i}", credibility=0.2, capacity=0.2, positioning=0.9, regime="crisis")
        for i in range(40)
    ]
    result = _mod().evaluate_samples(rows)
    # 样本仍不足 LLM 改善 → 与旧口径一致：不允许
    assert result["llm_live_allowed"] is False
    assert any("brier_gain_below" in reason for reason in result["reasons"])
    # 分层不改变 C 的准入原因来源
    assert result["brier_gain_c_vs_b"] is not None
