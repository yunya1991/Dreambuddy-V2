"""dal_features 单元测试（TECHNICAL_DESIGN §7.1 P0-1/P0-2）。

覆盖：
* 严格 as_of：只用 ``ts <= t0`` 的数据，未来数据不得影响特征；
* zscore / 分位 / OI 7d / 爆仓不平衡的数值口径；
* 缺失 → 语义中性值且 ``dal_available_n`` 不虚增；
* DAL 不可用 / 查询异常 → FAIL-OPEN，不抛异常、不造数；
* 候选指标名兜底（主源为空时回退备源）；
* 非加密桶：positioning 中性，fedwatch 仍按市场级生效；
* 样本构建：``dal_features`` 落行 + coverage 计数。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.abc_sample_builder import build_samples
from event_driven.dal_features import (
    DAL_FEATURE_NAMES,
    DAL_NEUTRAL_VALUES,
    DalFeatureBuilder,
)

_UTC = timezone.utc
_START = datetime(2025, 1, 1, tzinfo=_UTC)


class FakeRepo:
    """按 (sub_category, metric_name) 返回测试序列的只读 repo。"""

    def __init__(self, series: dict[tuple[str, str], list[tuple[datetime, float]]]) -> None:
        self.series = series
        self.calls: list[tuple[str, str]] = []

    def query_metric_by_time(self, sub_category, metric_name, start_ts, end_ts):
        self.calls.append((sub_category, metric_name))
        points = self.series.get((sub_category, metric_name), [])
        return [
            ("test", metric_name, value, moment)
            for moment, value in points
            if start_ts <= moment < end_ts
        ]


class RaisingRepo:
    def query_metric_by_time(self, *args, **kwargs):
        raise RuntimeError("dal down")


def _daily(values: list[float], start: datetime = _START) -> list[tuple[datetime, float]]:
    return [(start + timedelta(days=index), float(value)) for index, value in enumerate(values)]


def _builder(repo, end: datetime | None = None) -> DalFeatureBuilder:
    return DalFeatureBuilder(repo, query_end=end or datetime(2026, 12, 2, tzinfo=_UTC))


def test_empty_repo_returns_neutral_and_zero_available():
    builder = _builder(FakeRepo({}))
    values, provided = builder.features_with_provenance("crypto_l1l2", _START + timedelta(days=30))
    assert values == DAL_NEUTRAL_VALUES
    assert provided == set()
    assert values["dal_available_n"] == 0.0


def test_fail_open_when_repo_raises():
    builder = _builder(RaisingRepo())
    values, provided = builder.features_with_provenance("crypto_l1l2", _START + timedelta(days=30))
    assert values == DAL_NEUTRAL_VALUES
    assert provided == set()
    assert values["dal_available_n"] == 0.0


def test_as_of_cuts_off_future_points():
    funding = _daily([1.0] * 20 + [100.0] * 20)
    repo = FakeRepo({("funding_rate", "funding_rate_pct"): funding})
    t0 = _START + timedelta(days=19)  # 未来 20 个 100.0 不可见
    builder = _builder(repo)
    values = builder.features("crypto_l1l2", t0)
    # 窗口全是 1.0 → 零方差 → z=0；若未来点泄漏则 z 会偏大或偏小
    assert values["dal_funding_z"] == 0.0
    assert values["dal_available_n"] >= 1.0


def test_funding_zscore_uses_last_30_observations():
    funding = _daily([0.0] * 29 + [1.0])
    repo = FakeRepo({("funding_rate", "funding_rate_pct"): funding})
    t0 = _START + timedelta(days=29)
    values, provided = _builder(repo).features_with_provenance("crypto_l1l2", t0)
    assert "dal_funding_z" in provided
    # 29 个 0 与 1 个 1：mean=1/30，总体标准差小 → z 有界且为正
    assert 1.0 < values["dal_funding_z"] <= 10.0


def test_long_short_percentile_and_oi_change():
    long_short = _daily([float(value) for value in range(1, 101)])
    oi = _daily([100.0] * 8 + [200.0] * 7)
    repo = FakeRepo(
        {
            ("long_short_ratio", "long_short_ratio"): long_short,
            ("derivatives_spot", "fut_open_interest_usd"): oi,
        }
    )
    t0 = _START + timedelta(days=99)
    values, provided = _builder(repo).features_with_provenance("crypto_l1l2", t0)
    assert values["dal_long_short_pct"] == pytest.approx(1.0)
    assert "dal_long_short_pct" in provided
    # OI 7 日前（第 92 天）无数据 → t0 相对 OI 序列已过期，不得回填
    assert values["dal_oi_change_7d"] == 0.0

    t0_oi = _START + timedelta(days=14)
    oi_values, oi_provided = _builder(repo).features_with_provenance("crypto_l1l2", t0_oi)
    # OI 7 日前 = 100（第 7 天），最新 = 200 → +100%
    assert oi_values["dal_oi_change_7d"] == pytest.approx(1.0)
    assert "dal_oi_change_7d" in oi_provided


def test_liquidation_imbalance():
    t0 = _START + timedelta(days=2)
    repo = FakeRepo(
        {
            ("derivatives_spot", "fut_liq_long_24h_usd"): _daily([10.0, 75.0]),
            ("derivatives_spot", "fut_liq_short_24h_usd"): _daily([10.0, 25.0]),
        }
    )
    values, provided = _builder(repo).features_with_provenance("crypto_l1l2", t0)
    assert values["dal_liq_imbalance"] == pytest.approx(0.5)
    assert "dal_liq_imbalance" in provided


def test_candidate_fallback_when_primary_empty():
    fallback = _daily([0.0] * 29 + [1.0])
    repo = FakeRepo({("okx_derivatives", "funding_rate_pct"): fallback})
    t0 = _START + timedelta(days=29)
    values, provided = _builder(repo).features_with_provenance("crypto_l1l2", t0)
    assert "dal_funding_z" in provided
    assert ("funding_rate", "funding_rate_pct") in repo.calls
    assert ("okx_derivatives", "funding_rate_pct") in repo.calls


def test_fedwatch_applies_to_non_crypto_but_positioning_stays_neutral():
    fed = _daily([0.55, 0.60])
    repo = FakeRepo(
        {
            ("fedwatch", "cut_prob"): fed,
            ("fedwatch", "hold_prob"): _daily([0.35, 0.30]),
            ("fedwatch", "hike_prob"): _daily([0.10, 0.10]),
            ("funding_rate", "funding_rate_pct"): _daily([0.01] * 40),
        }
    )
    t0 = _START + timedelta(days=1)
    values, provided = _builder(repo).features_with_provenance("us_index", t0)
    assert values["dal_fed_cut"] == pytest.approx(0.60)
    assert values["dal_fed_hold"] == pytest.approx(0.30)
    assert values["dal_fed_hike"] == pytest.approx(0.10)
    assert values["dal_funding_z"] == 0.0
    assert "dal_funding_z" not in provided
    assert provided == {"dal_fed_cut", "dal_fed_hold", "dal_fed_hike"}


def test_stale_fedwatch_not_counted():
    fed = _daily([0.6], start=datetime(2025, 1, 1, tzinfo=_UTC))
    repo = FakeRepo({("fedwatch", "cut_prob"): fed})
    t0 = datetime(2025, 2, 1, tzinfo=_UTC)  # 距今 31 天 > 7 天容忍
    values, provided = _builder(repo).features_with_provenance("us_index", t0)
    assert values["dal_fed_cut"] == 0.0
    assert provided == set()


def test_build_samples_writes_dal_features_and_coverage():
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    series = [(start + timedelta(hours=i), 100.0 + i) for i in range(72)]

    class FakeProvider:
        def features(self, bucket, t0):
            return {"dal_available_n": 1.0, "dal_fed_cut": 0.6}

    events = [
        {
            "ts": (start + timedelta(hours=2)).isoformat(),
            "event_type": "monetary_policy",
            "title": "美联储降息落地",
        }
    ]
    result = build_samples(
        events, {"crypto_l1l2": series}, forward_h=24, horizons=(4, 24), dal_provider=FakeProvider()
    )
    row = result["samples"][0]
    assert row["dal_features"] == {"dal_available_n": 1.0, "dal_fed_cut": 0.6}
    assert result["coverage"]["dal_enabled"] is True
    assert result["coverage"]["dal_rows_ok"] == 1
    assert result["coverage"]["dal_rows_failed"] == 0


def test_build_samples_fail_open_when_provider_raises():
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    series = [(start + timedelta(hours=i), 100.0 + i) for i in range(72)]

    class BrokenProvider:
        def features(self, bucket, t0):
            raise RuntimeError("boom")

    events = [
        {
            "ts": (start + timedelta(hours=2)).isoformat(),
            "event_type": "monetary_policy",
            "title": "美联储降息落地",
        }
    ]
    result = build_samples(
        events,
        {"crypto_l1l2": series},
        forward_h=24,
        horizons=(4, 24),
        dal_provider=BrokenProvider(),
    )
    row = result["samples"][0]
    assert row["dal_features"] == {}
    assert result["coverage"]["dal_rows_failed"] == 1


def test_feature_names_are_append_only_ordered():
    assert DAL_FEATURE_NAMES[-1] == "dal_available_n"
    assert set(DAL_NEUTRAL_VALUES) == set(DAL_FEATURE_NAMES)


def test_macro_surprise_latest_as_of_and_clamped():
    start = datetime(2025, 1, 1, tzinfo=_UTC)
    repo = FakeRepo(
        {
            ("us_macro_calendar", "us_cpi_yy_surprise_pct"): [(start, 0.25)],
            ("us_macro_calendar", "us_nfp_surprise_pct"): [(start, 50.0)],
            ("us_macro_calendar", "us_ppi_mm_surprise_pct"): [(start, -0.4)],
        }
    )
    t0 = start + timedelta(days=3)
    values, provided = _builder(repo).features_with_provenance("us_index", t0)
    assert values["dal_cpi_surprise"] == pytest.approx(0.25)
    assert values["dal_nfp_surprise"] == pytest.approx(10.0)  # clamp ±10
    assert values["dal_ppi_surprise"] == pytest.approx(-0.4)
    assert {"dal_cpi_surprise", "dal_nfp_surprise", "dal_ppi_surprise"} <= provided


def test_macro_surprise_stale_not_counted():
    start = datetime(2025, 1, 1, tzinfo=_UTC)
    repo = FakeRepo({("us_macro_calendar", "us_cpi_yy_surprise_pct"): [(start, 0.25)]})
    t0 = start + timedelta(days=46)
    values, provided = _builder(repo).features_with_provenance("us_index", t0)
    assert values["dal_cpi_surprise"] == 0.0
    assert "dal_cpi_surprise" not in provided
