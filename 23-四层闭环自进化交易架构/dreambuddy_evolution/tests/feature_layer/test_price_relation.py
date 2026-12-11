"""价格关系契约测试：领先/共振/滞后/不稳定、样本不足与非方向因子。"""

from __future__ import annotations

import numpy as np

from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import price_relation as PR

DAY = 86400
BASE_TS = 1700000000 - (1700000000 % DAY)
BASE_DAY = BASE_TS // DAY
N_DAYS = 400


def _sem(axis: str = S.AXIS_DIRECTIONAL) -> S.FactorSemantics:
    if axis == S.AXIS_NON_DIRECTIONAL:
        polarity = S.POLARITY_NONE
        level = S.LEVEL_NONE
        level_rule = ""
        extremum = S.EXTREMUM_NA
        expr = "attention_only"
    elif axis == S.AXIS_POSITIONAL:
        polarity = S.POLARITY_NONE
        level = S.LEVEL_INVERSE
        level_rule = "高分位卖压、低分位买盘"
        extremum = S.EXTREMUM_REVERSAL
        expr = "position_band"
    else:
        polarity = S.POLARITY_SAME
        level = S.LEVEL_NONE
        level_rule = ""
        extremum = S.EXTREMUM_CONTINUATION
        expr = "sign(change)"
    return S.FactorSemantics(
        factor_name="probe",
        dimension="C3",
        display_name="探针",
        economic_meaning="测试因子",
        force_channel=S.CHANNEL_ACTIVITY,
        force_axis=axis,
        direction_polarity=polarity,
        direction_rule="上升为多",
        extremum_reading=extremum,
        extremum_rule="极值延续",
        force_expression=expr,
        transmission="测试传导",
        traditional_analog="动量",
        statistic_basis="分位",
        caveats=("测试用",),
        data_form=S.DATA_STOCK,
        level_polarity=level,
        level_direction_rule=level_rule,
    )


def _leader(days: int = N_DAYS, seed: int | None = None) -> dict[int, float]:
    if seed is None:
        ret = 0.01 * np.sin(np.arange(days) / 7.0)
    else:
        ret = np.random.RandomState(seed).normal(0.0, 0.01, size=days)
    close = 100.0 * np.exp(np.cumsum(ret))
    return {BASE_DAY + i: float(close[i]) for i in range(days)}


def _factor_from_change(desired: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """构造原始水平，使 7 日差分（默认 StrengthPolicy.horizon_days）等于 desired。"""
    vals = np.zeros(desired.size, dtype=float)
    for i in range(desired.size):
        if i >= 7:
            vals[i] = vals[i - 7] + desired[i]
    ts = BASE_TS + np.arange(desired.size, dtype=np.int64) * DAY
    return vals, ts


def _returns(days: int = N_DAYS) -> np.ndarray:
    return 0.01 * np.sin(np.arange(days) / 7.0)


def test_leading_relation():
    r = _returns()
    desired = np.zeros(N_DAYS)
    desired[:-5] = r[5:]  # x[t] = r[t+5] → 因子先行 5 天
    vals, ts = _factor_from_change(desired)

    rel = PR.evaluate_price_relation(vals, ts, semantics=_sem(), leader_close=_leader())

    assert rel.label == PR.LABEL_LEADING
    assert rel.lag_days == -5
    assert rel.corr is not None and rel.corr > 0.5
    assert rel.stability is not None
    assert rel.sample_n <= PR.RelationPolicy().sample_window


def test_lagging_relation():
    r = _returns()
    desired = np.zeros(N_DAYS)
    desired[5:] = r[:-5]  # x[t] = r[t-5] → 因子滞后 5 天
    vals, ts = _factor_from_change(desired)

    rel = PR.evaluate_price_relation(vals, ts, semantics=_sem(), leader_close=_leader())

    assert rel.label == PR.LABEL_LAGGING
    assert rel.lag_days == 5
    assert rel.corr is not None and rel.corr > 0.3


def test_weak_relation_has_no_label():
    rng = np.random.RandomState(0)
    desired = rng.normal(0.0, 1.0, size=N_DAYS)
    vals, ts = _factor_from_change(desired)

    rel = PR.evaluate_price_relation(vals, ts, semantics=_sem(), leader_close=_leader())

    assert rel.label is None
    assert rel.note == "below_threshold"


def test_insufficient_samples():
    # 30 天、有波动但远少于 120 对：只给证据曲线，不给方向标签。
    desired = 0.01 * np.sin(np.arange(30) / 3.0) + 0.001 * np.cos(np.arange(30))
    vals, ts = _factor_from_change(desired)

    rel = PR.evaluate_price_relation(vals, ts, semantics=_sem(), leader_close=_leader())

    # 2026-12-11：统计标签仍要求 120 对，但证据曲线在低门槛下照常下发，
    # 前端显示「积累中 n/120」而不是空白。
    assert rel.label is None
    assert rel.note == "insufficient_samples"
    assert rel.required_samples == 120
    assert rel.sample_n > 0
    assert rel.lag_curve, "样本不足也必须下发可算的 lag 证据曲线"
    assert rel.corr is not None


def test_accumulating_series_returns_evidence_without_label():
    """真实 C1 场景：约 35 天日频，只能出证据曲线，不能出方向标签。"""
    days = 35
    r = _returns(days)
    desired = np.zeros(days)
    desired[:-3] = r[3:]
    vals, ts = _factor_from_change(desired)
    rel = PR.evaluate_price_relation(vals, ts, semantics=_sem(), leader_close=_leader(days))

    assert rel.label is None
    assert rel.note == "insufficient_samples"
    assert 0 < rel.sample_n < rel.required_samples
    assert rel.lag_curve


def test_non_directional_skipped():
    vals, ts = _factor_from_change(np.ones(N_DAYS) * 0.01)

    rel = PR.evaluate_price_relation(
        vals, ts, semantics=_sem(S.AXIS_NON_DIRECTIONAL), leader_close=_leader()
    )

    assert rel.label is None
    assert rel.sample_n == 0
    assert rel.note == "non_directional"


def test_payload_keys():
    vals, ts = _factor_from_change(np.zeros(N_DAYS))
    rel = PR.evaluate_price_relation(vals, ts, semantics=_sem(), leader_close=_leader())
    payload = rel.payload()

    assert set(payload) == {
        "label",
        "lag_days",
        "corr",
        "stability",
        "sample_n",
        "as_of",
        "lag_curve",
        "note",
        "required_samples",
    }
    assert isinstance(payload["lag_curve"], list)  # 全滞后曲线（可能为空）
    assert "window" not in payload  # 契约红线：样本量用 sample_n
    assert "formula" not in payload  # 契约红线：禁止 formula/threshold/window
