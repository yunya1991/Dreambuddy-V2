"""weight_calibration 单元测试（SPEC-29 P1-9：固定权重降为先验 + 月度滚动收缩）。

口径：
    * 融合权重 0.4/0.4/0.2 与 stat_baseline 内部 0.5/0.3/0.2 都是「先验」；
    * 用历史样本滚动拟合 → 向先验收缩 → 边界约束 → 样本外 Brier 改善 ≥5% 才接受；
    * 样本不足 / 数据缺失 → 原样返回先验（FAIL-OPEN）。

本文件为 RED 阶段：模块不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001


def _mod():
    import event_driven.weight_calibration as m

    return m


def _samples(n: int, *, matrix: float, stat: float, up: bool = True) -> list[dict]:
    forward = 0.01 if up else -0.01
    return [
        {
            "matrix_score": matrix,
            "stat": {"usable": True, "score": stat},
            "llm": None,
            "forward_return": forward,
            "close_cost": 0.001,
            "ts": f"2026-09-{1 + (i % 28):02d}T00:00:00+00:00",
        }
        for i in range(n)
    ]


# ================================================================
# A. 先验、边界与收缩
# ================================================================


def test_prior_weights_and_bounds():
    m = _mod()
    assert m.PRIOR_WEIGHTS == {"matrix": 0.40, "stat": 0.40, "llm": 0.20}
    assert m.PRIOR_STAT_WEIGHTS == {"car": 0.5, "pct_forward": 0.3, "zscore": 0.2}
    for name, (low, high) in m.WEIGHT_BOUNDS.items():
        assert low <= m.PRIOR_WEIGHTS[name] <= high


def test_shrink_moves_toward_prior():
    m = _mod()
    shrunk = m.shrink({"matrix": 0.6, "stat": 0.2, "llm": 0.2}, lam=0.15)
    assert shrunk["matrix"] == 0.57
    assert shrunk["stat"] == 0.23
    assert abs(sum(shrunk.values()) - 1.0) < 1e-9


def test_brier_prefers_confident_correct_prediction():
    m = _mod()
    good = [{"matrix_score": 1.0, "stat": {"score": 1.0}, "llm": None, "forward_return": 0.01}]
    bad = [{"matrix_score": -1.0, "stat": {"score": -1.0}, "llm": None, "forward_return": 0.01}]
    weights = {"matrix": 0.4, "stat": 0.4, "llm": 0.2}
    assert m.brier(weights, good) < m.brier(weights, bad)


# ================================================================
# B. 拟合与接受
# ================================================================


def test_fit_prefers_predictive_source():
    m = _mod()
    result = m.calibrate_weights(_samples(400, matrix=-0.2, stat=1.0))
    assert result["accepted"] is True
    assert result["weights"]["matrix"] <= 0.30
    assert result["weights"]["stat"] >= 0.50
    assert abs(sum(result["weights"].values()) - 1.0) < 1e-9


def test_insufficient_samples_keeps_prior():
    m = _mod()
    result = m.calibrate_weights(_samples(50, matrix=-0.2, stat=1.0))
    assert result["accepted"] is False
    assert result["weights"] == m.PRIOR_WEIGHTS
    assert "insufficient" in result["note"]


def test_holdout_split_and_brier_gain():
    m = _mod()
    result = m.calibrate_weights(_samples(400, matrix=-0.2, stat=1.0))
    window = result["window"]
    assert window["n_train"] + window["n_holdout"] == 400
    assert result["brier_calibrated"] <= result["brier_prior"]
    assert result["brier_gain"] >= 0.0


def test_no_signal_keeps_prior_after_acceptance_gate():
    m = _mod()
    # 矩阵与统计都无预测力：改善不足 5% → 不接受，权重回退先验
    result = m.calibrate_weights(_samples(400, matrix=0.0, stat=0.0))
    assert result["accepted"] is False
    assert result["weights"] == m.PRIOR_WEIGHTS


def test_calibrate_stat_weights_when_components_present():
    m = _mod()
    samples = []
    for i in range(300):
        samples.append(
            {
                "matrix_score": 0.0,
                "stat": {"usable": True, "score": 0.0},
                "stat_components": {"car": -1.0, "pct_forward": 1.0, "zscore": -1.0},
                "llm": None,
                "forward_return": 0.01,
                "ts": f"2026-09-{1 + (i % 28):02d}T00:00:00+00:00",
            }
        )
    result = m.calibrate_weights(samples)
    assert result["stat_weights"]["pct_forward"] >= 0.5
    assert abs(sum(result["stat_weights"].values()) - 1.0) < 1e-9
    assert result["stat_note"] == "stat_weights_calibrated"


def test_stat_weights_keep_prior_without_components():
    m = _mod()
    result = m.calibrate_weights(_samples(400, matrix=-0.2, stat=1.0))
    assert result["stat_weights"] == m.PRIOR_STAT_WEIGHTS
    assert "insufficient_component_samples" in result["stat_note"]


# ================================================================
# C. 持久化
# ================================================================


def test_save_and_load_roundtrip(tmp_path):
    m = _mod()
    result = m.calibrate_weights(_samples(400, matrix=-0.2, stat=1.0))
    path = tmp_path / "weight_prior.json"
    m.save_weights(result, path)
    loaded = m.load_weights(path)
    assert loaded is not None
    assert loaded["weights"] == result["weights"]
    assert loaded["version"] == result["version"]


def test_load_missing_or_corrupt_returns_none(tmp_path):
    m = _mod()
    assert m.load_weights(tmp_path / "missing.json") is None
    broken = tmp_path / "broken.json"
    broken.write_text("{bad", encoding="utf-8")
    assert m.load_weights(broken) is None


# ================================================================
# D. 融合层与基线接收权重（默认行为不变）
# ================================================================


def test_fusion_accepts_weights_and_default_unchanged():
    from event_driven.direction_fusion import fuse

    matrix = {"us_index": 0.5}
    stat = {"us_index": {"usable": True, "score": -0.5}}
    baseline = fuse(matrix, stat, None)["us_index"]["score"]
    assert baseline == 0.0  # 默认 0.5/0.5
    weighted = fuse(matrix, stat, None, weights={"matrix": 0.75, "stat": 0.25, "llm": 0.0})[
        "us_index"
    ]["score"]
    assert weighted == 0.25


def test_stat_baseline_accepts_weights_and_default_unchanged():
    from event_driven.stat_baseline import compute_stat_score

    evidence = [
        {"capability_id": "event_study", "value": 0.01},
        {"capability_id": "event_car_significance", "value": 2.0},
        {"capability_id": "percentile_forward", "value": 1.0},
        {"capability_id": "zscore", "value": 0.0},
    ]
    baseline = compute_stat_score(evidence)["score"]
    pct_only = compute_stat_score(
        evidence, weights={"car": 0.0, "pct_forward": 1.0, "zscore": 0.0}
    )["score"]
    assert pct_only == 1.0
    assert baseline != pct_only
