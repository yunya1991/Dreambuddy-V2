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
    # C1 核心因子多为 conditional：不能硬编码多空符号
    assert DR.is_directional(_sem("long_short_ratio")) is False
    assert DR.is_directional(_sem("open_interest")) is False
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
    assert rel["n_directional"] == 1
    assert rel["required_samples"] == 120
    assert rel["lag_curve"]
    assert rel["corr"] is not None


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
