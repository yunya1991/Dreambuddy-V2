"""P0-4 数据源治理：同 metric 多 source 混排时的白名单/优先级裁剪。

覆盖：
- 未登记指标保持原行为（全部按时间排序）；
- single 模式取最高优先级源，主源缺失时按序兜底；
- concat_dedupe 模式拼接 farside + etf_flow 并按时间戳去重（高优先级覆盖）；
- 端到端：build_exogenous_factors_for_cross_attention 真正应用策略。
"""

from datetime import datetime, timedelta, timezone

import numpy as np

from dreambuddy_evolution.core.exogenous_data_bridge import (
    build_exogenous_factors_for_cross_attention,
    select_source_series,
)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _row(source: str, metric: str, value: float, ts: datetime) -> tuple:
    return (source, metric, value, ts)


def test_default_keeps_all_sources_sorted():
    rows = [
        _row("b", "m", 2.0, T0 + timedelta(hours=1)),
        _row("a", "m", 1.0, T0),
    ]
    out = select_source_series(rows, "unknown_sub", "unknown_metric")
    assert out == [(T0, 1.0), (T0 + timedelta(hours=1), 2.0)]


def test_single_source_prefers_primary():
    rows = [
        _row("okx", "long_short_ratio", 9.0, T0),
        _row("long_short_ratio", "long_short_ratio", 1.0, T0),
        _row("okx", "long_short_ratio", 8.0, T0 + timedelta(hours=1)),
        _row("long_short_ratio", "long_short_ratio", 2.0, T0 + timedelta(hours=1)),
    ]
    out = select_source_series(rows, "long_short_ratio", "long_short_ratio")
    assert [v for _, v in out] == [1.0, 2.0]


def test_single_source_falls_back_to_next():
    rows = [_row("okx", "long_short_ratio", 5.0, T0)]
    out = select_source_series(rows, "long_short_ratio", "long_short_ratio")
    assert out == [(T0, 5.0)]


def test_concat_dedupe_merges_and_prefers_high_priority():
    rows = [
        _row("farside", "total_flow", 10.0, T0),
        _row("etf_flow", "total_flow", 11.0, T0),  # 同 ts，farside 优先
        _row("etf_flow", "total_flow", 12.0, T0 + timedelta(hours=1)),
    ]
    out = select_source_series(rows, "etf_flow", "total_flow")
    assert out == [(T0, 10.0), (T0 + timedelta(hours=1), 12.0)]


class _Repo:
    def __init__(self, rows):
        self._rows = rows

    def query_metric_by_time(self, sub, metric, start, end):
        return self._rows.get((sub, metric), [])


class _Bridge:
    def __init__(self, repo):
        self._repo = repo

    def get_repo(self):
        return self._repo

    def get_fomc_calendar(self):
        return []


def test_builder_applies_source_policy():
    ts = [T0, T0 + timedelta(hours=1), T0 + timedelta(hours=2)]
    key = ("long_short_ratio", "long_short_ratio")
    rows = {
        key: [
            _row("long_short_ratio", "long_short_ratio", 1.0, ts[0]),
            _row("long_short_ratio", "long_short_ratio", 2.0, ts[1]),
            _row("long_short_ratio", "long_short_ratio", 3.0, ts[2]),
            _row("okx", "long_short_ratio", 100.0, ts[0]),
            _row("okx", "long_short_ratio", 200.0, ts[1]),
            _row("okx", "long_short_ratio", 300.0, ts[2]),
        ]
    }
    factors, names = build_exogenous_factors_for_cross_attention(
        ts, bridge=_Bridge(_Repo(rows)), factor_names=["long_short_ratio"]
    )
    assert names == ["long_short_ratio"]
    np.testing.assert_allclose(factors[:, 0], [1.0, 2.0, 3.0])


def test_reserve_risk_overridden_by_price_derived_halving_cos():
    """C6 占位列 reserve_risk 应被价格派生的 halving_cos 覆盖（列宽/列名不变）。

    即便 DAL 返回真实 reserve_risk 值（999），也应改用价格派生 cos。
    """
    from dreambuddy_evolution.core.cycle_price_features import halving_phase

    ts = [T0 + timedelta(hours=i) for i in range(6)]
    key = ("cycle_signals", "bottom_reserve-risk_value")
    rows = {key: [_row("panewslab", "bottom_reserve-risk_value", 999.0, t) for t in ts]}
    factors, names = build_exogenous_factors_for_cross_attention(
        ts, bridge=_Bridge(_Repo(rows)), factor_names=["reserve_risk"]
    )
    assert names == ["reserve_risk"]
    expected = np.asarray(halving_phase(ts)["cos"], dtype=np.float64)
    np.testing.assert_allclose(factors[:, 0], expected)
