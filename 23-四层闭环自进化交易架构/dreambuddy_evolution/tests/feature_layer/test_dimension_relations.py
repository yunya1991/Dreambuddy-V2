"""维度内关系 + 维度力量×价格 契约测试（只读，样本不足只出证据不出标签）。"""

from __future__ import annotations

import numpy as np

from dreambuddy_evolution.feature_layer import dimension_relations as DR
from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import price_relation as PR

DAY = 86400
BASE = 1700000000


def _ts(n: int) -> np.ndarray:
    return np.array([BASE + i * DAY for i in range(n)], dtype=np.int64)


def _levels_from_changes(changes: np.ndarray) -> np.ndarray:
    return 100.0 * np.exp(np.cumsum(changes))


def _leader_from_returns(rets: np.ndarray) -> dict[int, float]:
    prices = 100.0 * np.exp(np.cumsum(np.concatenate([[0.0], rets])))
    return {BASE // DAY + i: float(p) for i, p in enumerate(prices)}


def _sem(name: str) -> S.FactorSemantics:
    return S.FACTOR_SEMANTICS[name]


def _item(name, display, values, n, sem_name=None):
    return (name, display, np.asarray(values, float), _ts(n), _sem(sem_name or name))


def test_is_directional_only_definite_polarity():
    # 已声明条件规则的 conditional 因子可定向；未声明规则的仍不硬编码符号
    assert DR.is_directional(_sem("long_short_ratio")) is True
    assert DR.is_directional(_sem("open_interest")) is True
    assert DR.is_directional(_sem("funding_rate")) is True
    assert DR.is_directional(_sem("liq_long_24h")) is True
    assert DR.is_directional(_sem("fed_hold_prob")) is False
    assert DR.is_directional(_sem("exchange_inflow_24h")) is True


def test_factor_signal_applies_opposite_polarity():
    n = 120
    change = np.linspace(0.001, 0.02, n)
    vals = _levels_from_changes(change)
    sig = DR.factor_signal_by_day(vals, _ts(n), _sem("exchange_inflow_24h"))
    days = sorted(sig)
    assert len(days) > 80
    # opposite_sign：因子上升 → 维度信号为负
    assert sig[days[-1]] < sig[days[0]]


def test_dimension_strength_is_equal_weight_signal_mean():
    n = 120
    change = np.linspace(-0.01, 0.01, n)
    vals = _levels_from_changes(change)
    item = _item("exchange_inflow_24h", "净流入", vals, n)
    strength = DR.dimension_strength_by_day([item, item])
    single = DR.dimension_strength_by_day([item])
    for day in single:
        assert abs(strength[day] - single[day]) < 1e-9


def test_intra_dimension_relations_finds_correlated_pair():
    n = 200
    rng = np.random.default_rng(7)
    base = rng.normal(0.0, 0.01, n)
    a = _levels_from_changes(base + rng.normal(0.0, 0.0005, n))
    b = _levels_from_changes(base + rng.normal(0.0, 0.0005, n))
    items = [
        _item("open_interest", "未平仓合约", a, n),
        _item("long_short_ratio", "多空账户比", b, n),
    ]
    rels = DR.intra_dimension_relations(items)
    assert len(rels) == 1
    rel = rels[0]
    assert {rel["a"], rel["b"]} == {"open_interest", "long_short_ratio"}
    assert rel["corr"] is not None and abs(rel["corr"]) > 0.5
    assert rel["required_samples"] == 120
    assert rel["lag_curve"], "top 关系必须带证据曲线"


def test_intra_relation_insufficient_still_returns_curve():
    n = 40
    base = np.linspace(-0.01, 0.01, n)
    a = _levels_from_changes(base)
    b = _levels_from_changes(base[::-1])
    rels = DR.intra_dimension_relations(
        [_item("open_interest", "OI", a, n), _item("long_short_ratio", "LSR", b, n)]
    )
    assert rels and rels[0]["insufficient"] is True
    assert rels[0]["note"] == "insufficient_samples"
    assert rels[0]["lag_curve"]


def test_dimension_price_relations_payload_and_directional_coverage():
    n = 200
    rng = np.random.default_rng(11)
    rets = rng.normal(0.0, 0.01, n - 1)
    leader = _leader_from_returns(rets)
    # 净流入为 opposite_sign：构造与收益负相关的因子变化
    change = np.concatenate([[0.0], -rets]) + rng.normal(0.0, 0.0002, n)
    vals = _levels_from_changes(change)
    items = [
        _item("exchange_inflow_24h", "交易所净流入", vals, n),
        _item("open_interest", "OI（conditional，不参与定向）", vals, n),
    ]
    out = DR.dimension_price_relations({"C1": items}, leader)
    assert "C1" in out
    rel = out["C1"]
    assert rel["dimension"] == "C1"
    assert rel["n_factors"] == 2
    assert rel["n_directional"] == 2
    assert rel["n_endogenous"] == 1  # OI 四象限用 t-1 价格定向
    assert rel["required_samples"] == 120
    assert rel["lag_curve"]
    assert rel["corr"] is not None
    # 前端「各维×价格」图直接消费：力量序列与同日收盘价
    assert rel["series"], "必须下发维度力量×价格序列"
    assert set(rel["series"][0]) == {"t", "strength", "close"}
    assert any(p["close"] is not None for p in rel["series"])


def test_dimension_price_relation_skips_non_directional_dimension():
    n = 60
    vals = _levels_from_changes(np.zeros(n))
    out = DR.dimension_price_relations(
        {"C1": [_item("long_short_ratio", "LSR", vals, n)]},
        _leader_from_returns(np.zeros(n - 1)),
    )
    assert out == {}


def test_relation_from_day_series_public_reuse():
    x = {i: float(i) for i in range(130)}
    y = {i: float(i) for i in range(130)}
    rel = PR.relation_from_day_series(x, y)
    assert rel.corr is not None and rel.corr > 0.99
    assert rel.required_samples == 120


def test_extreme_reversal_lsr_normal_positive_tail_negative():
    n = 140
    vals = 1.2 + 0.05 * np.sin(np.arange(n))
    vals[-10:] = 2.6  # 极端多头一致
    sig = DR.factor_signal_by_day(vals, _ts(n), _sem("long_short_ratio"))
    days = sorted(sig)
    assert sig[days[60]] > 0, "常态：多头账户占优 → 正信号"
    assert sig[days[-1]] < 0, "尾部：极端一致 → 反转负信号"


def test_extreme_reversal_funding_low_tail_flips_positive():
    n = 140
    vals = -0.001 + 0.001 * np.sin(np.arange(n))
    vals[-10:] = -0.20  # 极端负费率（空头拥挤）
    sig = DR.factor_signal_by_day(vals, _ts(n), _sem("funding_rate"))
    days = sorted(sig)
    assert sig[days[60]] < 0, "常态：负费率 → 空头占优"
    assert sig[days[-1]] > 0, "尾部：空头拥挤 → 轧空反转"


def test_oi_quadrant_direction_follows_lagged_price():
    n = 140
    rets = np.where(np.arange(n - 1) % 2 == 0, 0.01, -0.01)
    leader = {}
    price = 100.0
    leader[BASE // DAY] = price
    for i, r in enumerate(rets, start=1):
        price *= float(np.exp(r))
        leader[BASE // DAY + i] = price
    vals = _levels_from_changes(np.linspace(0.002, 0.01, n))  # OI 持续上升（加杠杆）
    sem = _sem("open_interest")
    sig = DR.factor_signal_by_day(vals, _ts(n), sem, leader)
    assert sig, "有滞后价格时应产出四象限信号"
    assert all(abs(v) <= 2.0 for v in sig.values())
    # 方向 = sign(t-1 日收益)
    for day, value in list(sig.items())[5:20]:
        prev_ret = np.log(leader[day - 1] / leader[day - 2])
        assert np.sign(value) == np.sign(prev_ret)


def test_oi_quadrant_is_pit_safe_when_future_prices_change():
    n = 140
    rets = np.where(np.arange(n - 1) % 2 == 0, 0.01, -0.01)
    leader_a, price = {}, 100.0
    leader_a[BASE // DAY] = price
    for i, r in enumerate(rets, start=1):
        price *= float(np.exp(r))
        leader_a[BASE // DAY + i] = price
    trend_day = BASE // DAY + 120
    leader_b = dict(leader_a)
    p = leader_b[trend_day]
    for d in range(trend_day + 1, trend_day + 30):
        p *= 1.05
        leader_b[d] = p
    vals = _levels_from_changes(np.linspace(0.002, 0.01, n))
    sem = _sem("open_interest")
    sig_a = DR.factor_signal_by_day(vals, _ts(n), sem, leader_a)
    sig_b = DR.factor_signal_by_day(vals, _ts(n), sem, leader_b)
    for d in range(trend_day - 2, trend_day + 1):
        assert sig_a.get(d) == sig_b.get(d), "t 日信号不得使用 t 日之后价格"


def test_liq_change_rule_normal_pressure_and_tail_exhaustion():
    """liq_long：上升=强制卖出（常态负），极端上升=抛压衰竭（尾段反转正）。"""
    n = 160
    rng = np.random.default_rng(3)
    steps = rng.normal(5e4, 3e4, n)
    steps[-10:] += 3e6
    vals = 1e6 + np.cumsum(steps)
    sem = _sem("liq_long_24h")
    sig = DR.factor_signal_by_day(vals, _ts(n), sem)
    days = sorted(sig)
    assert sig[days[60]] < 0, "常态：清算上升是卖出压力"
    assert sig[days[-1]] > 0, "尾段：极端清算后反转看多"
    assert sum(v < 0 for v in sig.values()) > sum(v > 0 for v in sig.values())


def test_liq_change_rule_works_with_short_history():
    """C1 清算只有 ~24 天变化样本时也必须能定向（尾段分位最小历史 10）。"""
    n = 20
    rng = np.random.default_rng(7)
    vals = 1e6 + np.cumsum(rng.normal(2e4, 1e4, n))
    sig = DR.factor_signal_by_day(vals, _ts(n), _sem("liq_long_24h"))
    assert sig, "短历史也应产出方向"
    assert set(np.sign(list(sig.values()))).issubset({-1.0, 1.0})
