"""WP-R1 数据层契约：日网格、聚合登记、日历覆盖、PIT、陈旧与血缘。"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from pathlib import Path

import numpy as np

from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import panel_source as PS
from dreambuddy_evolution.feature_layer import projection as P
from dreambuddy_evolution.feature_layer import registry as R

DAY = 86400
DAY0 = 1700000000 // DAY * DAY


def _spec(**overrides):
    from dreambuddy_evolution.feature_layer.day_agg_registry import DayAggregationSpec

    params = {
        "native_frequency": "1h",
        "day_agg": "last",
        "agg_semantic": "stock",
        "statistics_interval": "point_in_time",
        "unit": "u",
        "stale_threshold_days": 3,
    }
    params.update(overrides)
    return DayAggregationSpec(**params)


def _raw(
    timestamps,
    values,
    available_at=None,
    release_ts=None,
    vintage_ids=None,
):
    ts = np.asarray(timestamps, dtype=np.int64)
    avail = ts.copy() if available_at is None else np.asarray(available_at, dtype=np.int64)
    kwargs = {}
    if release_ts is not None:
        kwargs["release_ts"] = np.asarray(release_ts, dtype=np.int64)
    if vintage_ids is not None:
        kwargs["vintage_ids"] = np.asarray(vintage_ids)
    return PS.RawSeries(
        sub_category="sub",
        metric_name="metric",
        timestamps=ts,
        values=np.asarray(values, dtype=float),
        available_at=avail,
        **kwargs,
    )


def _materialize_raw(monkeypatch, fd, raw, as_of=None, minimum=250):
    monkeypatch.setattr(M, "load_metric_series", lambda *args, **kwargs: raw)
    return M.materialize_with_metadata(
        Path("unused.db"),
        fd,
        as_of=as_of,
        min_visual_samples=minimum,
    )


def test_every_p0_factor_has_complete_aggregation_registration():
    from dreambuddy_evolution.feature_layer import day_agg_registry as D

    entries = R.load_p0_metrics()
    assert entries
    for sub, metric, factor_name, _dim in entries:
        spec = D.get_day_aggregation(sub, metric)
        assert spec is not None, f"未登记: {factor_name} ({sub}, {metric})"
        assert spec.native_frequency in {"1h", "2h", "4h", "1d", "1w", "1M"}
        assert spec.day_agg in {"sum", "last", "mean"}
        assert spec.agg_semantic in {"flow", "stock", "rolling_24h"}
        assert spec.statistics_interval and spec.unit and spec.timezone == "UTC"
        if spec.agg_semantic == "rolling_24h":
            assert spec.day_agg == "last", f"滚动 24h 量禁止再 sum: {factor_name}"


def test_daily_resample_sum_deduplicates_only_same_timestamp():
    raw = _raw(
        [DAY0 + 3600, DAY0 + 3600, DAY0 + 7200, DAY0 + 2 * DAY],
        [1.0, 3.0, 3.0, 6.0],
    )
    out = PS.resample_to_daily_eod(
        raw,
        _spec(day_agg="sum", agg_semantic="flow", statistics_interval="1d"),
    )
    # 同时间戳重复记录取最后一条；不同时间戳即使数值相同也不得去重。
    assert out.values[0] == 6.0 and out.values[2] == 6.0
    assert np.isnan(out.values[1])
    assert out.timestamps.tolist() == [
        DAY0 + DAY - 1,
        DAY0 + 2 * DAY - 1,
        DAY0 + 3 * DAY - 1,
    ]


def test_daily_resample_uses_eod_grid_without_filling_missing_days():
    raw = _raw([DAY0 + 3600, DAY0 + 2 * DAY + 3600], [10.0, 30.0])
    out = PS.resample_to_daily_eod(raw, _spec())
    assert out.timestamps.tolist() == [DAY0 + DAY - 1, DAY0 + 2 * DAY - 1, DAY0 + 3 * DAY - 1]
    assert out.values[0] == 10.0 and out.values[2] == 30.0
    assert np.isnan(out.values[1]), "无观测日必须保留 NaN，禁止填充"


def test_rolling_24h_aggregate_takes_last_not_sum():
    raw = _raw([DAY0 + 3600, DAY0 + 7200], [1.0, 2.0])
    out = PS.resample_to_daily_eod(
        raw,
        _spec(day_agg="last", agg_semantic="rolling_24h", statistics_interval="24h"),
    )
    assert out.values.tolist() == [2.0]


def test_aggregation_never_uses_observation_before_available_at():
    raw = _raw(
        [DAY0 + 3600, DAY0 + 7200, DAY0 + DAY + 3600],
        [10.0, 20.0, 30.0],
        available_at=[DAY0 + 3600, DAY0 + 2 * DAY + 3600, DAY0 + DAY + 3600],
    )
    out = PS.resample_to_daily_eod(raw, _spec())
    assert out.values.tolist() == [10.0, 30.0, 20.0]
    assert out.timestamps.tolist() == [DAY0 + DAY - 1, DAY0 + 2 * DAY - 1, DAY0 + 3 * DAY - 1]


def test_short_calendar_history_is_unavailable_even_with_many_hourly_points(monkeypatch):
    # C1 衍生品已改为「有观测即展示」（见 test_c1_derivatives_backfill），
    # 默认 250 天门槛改由非 C1 因子守护。
    fd = R.get("C3_active_addresses_raw_ema20")
    ts = [DAY0 + i * 3600 for i in range(30 * 24)]
    result = _materialize_raw(monkeypatch, fd, _raw(ts, np.arange(len(ts)) + 1.0))
    assert result.metadata["status"] == "unavailable"
    assert result.metadata["unavailable_reason"] == "insufficient_calendar_days"
    assert result.metadata["n_points"] == 30
    assert result.metadata["n_calendar_days"] == 30
    assert result.metadata["coverage_ratio"] == 1.0
    assert M.materialize(Path("unused.db"), fd) == []


def test_calendar_availability_uses_real_observations_for_coverage(monkeypatch):
    fd = R.get("C1_funding_rate_raw_ema20")
    ts = [DAY0 + i * 3 * DAY + 3600 for i in range(100)]
    result = _materialize_raw(monkeypatch, fd, _raw(ts, np.arange(100) + 1.0), minimum=250)
    expected_days = 298
    assert result.metadata["status"] == "available"
    assert result.metadata["n_points"] == 100
    assert result.metadata["n_calendar_days"] == expected_days
    assert result.metadata["coverage_ratio"] == 100 / expected_days
    assert len(result.points) == expected_days
    assert sum(p.observed_mask for p in result.points) == 100


def test_daily_factor_older_than_three_days_is_stale_without_backfill(monkeypatch):
    fd = R.get("C1_funding_rate_raw_ema20")
    ts = [DAY0 + i * DAY + 3600 for i in range(300)]
    last_eod = (ts[-1] // DAY) * DAY + DAY - 1
    result = _materialize_raw(
        monkeypatch,
        fd,
        _raw(ts, np.arange(300) + 1.0),
        as_of=last_eod + 4 * DAY,
    )
    assert result.metadata["status"] == "stale"
    assert result.metadata["age_days"] == 4.0
    assert result.metadata["n_points"] == 300
    assert sum(p.observed_mask for p in result.points) == 300


def test_macro_requires_release_and_vintage_but_remains_displayable(monkeypatch):
    fd = R.get("C4_cpi_z_momentum_raw_ema20")
    ts = [DAY0 + i * 30 * DAY + 3600 for i in range(24)]
    raw = _raw(ts, np.arange(24) + 100.0)
    last_eod = (ts[-1] // DAY) * DAY + DAY - 1
    result = _materialize_raw(monkeypatch, fd, raw, as_of=last_eod)
    assert result.metadata["pit_unsafe"] is True
    assert result.metadata["status"] == "available"
    assert result.points


def test_macro_release_and_vintage_enable_pit_safe_release_day(monkeypatch):
    fd = R.get("C4_cpi_z_momentum_raw_ema20")
    ts = [DAY0 + i * 30 * DAY + 3600 for i in range(24)]
    release = [t + 2 * DAY for t in ts]
    raw = _raw(
        ts, np.arange(24) + 100.0, release_ts=release, vintage_ids=[f"v{i}" for i in range(24)]
    )
    as_of = (release[-1] // DAY) * DAY + DAY - 1
    result = _materialize_raw(monkeypatch, fd, raw, as_of=as_of)
    assert result.metadata["pit_unsafe"] is False
    assert result.metadata["first"] == (release[0] // DAY) * DAY + DAY - 1
    assert all(p.available_at <= as_of for p in result.points)


def test_monthly_staleness_uses_45_day_threshold(monkeypatch):
    fd = R.get("C4_cpi_z_momentum_raw_ema20")
    ts = [DAY0 + i * 30 * DAY + 3600 for i in range(24)]
    last_eod = (ts[-1] // DAY) * DAY + DAY - 1
    raw = _raw(ts, np.arange(24) + 100.0)
    fresh = _materialize_raw(monkeypatch, fd, raw, as_of=last_eod + 44 * DAY)
    stale = _materialize_raw(monkeypatch, fd, raw, as_of=last_eod + 46 * DAY)
    assert fresh.metadata["status"] == "available"
    assert stale.metadata["status"] == "stale"


def test_resampled_materialization_prefix_is_invariant(monkeypatch):
    fd = R.get("C1_funding_rate_raw_ema20")
    ts = [DAY0 + i * DAY + 3600 for i in range(40)]
    raw = _raw(ts, np.arange(40) + 1.0)
    cutoff = (ts[25] // DAY) * DAY + DAY - 1
    monkeypatch.setattr(M, "load_metric_series", lambda *args, **kwargs: raw)
    full = M.materialize(Path("unused.db"), fd, as_of=None, min_visual_samples=10)
    part = M.materialize(Path("unused.db"), fd, as_of=cutoff, min_visual_samples=10)
    expected = [p for p in full if p.available_at <= cutoff]
    assert [asdict(p) for p in part] == [asdict(p) for p in expected]


def test_payload_contains_lineage_for_available_and_unavailable_factors(tmp_path):
    db = tmp_path / "panel.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    con.executemany(
        "INSERT INTO mm_metrics VALUES (?,?,?,?,?)",
        [
            (
                "okx_derivatives",
                "okx_derivatives",
                "funding_rate_pct",
                float(i + 1),
                DAY0 + i * DAY + 3600,
            )
            for i in range(300)
        ],
    )
    con.commit()
    con.close()
    payload = P.build_eight_dim_payload(
        db,
        as_of=DAY0 + 300 * DAY - 1,
        min_visual_samples=10,
    )
    factors = [f for d in payload["dimensions"] for f in d["factors"]]
    required = {
        "n_points",
        "n_calendar_days",
        "first",
        "last",
        "age_days",
        "native_frequency",
        "unit",
        "coverage_ratio",
        "day_agg",
        "pit_unsafe",
    }
    assert all(required <= set(f) for f in factors)
    funding = next(f for f in factors if f["factor_name"] == "funding_rate")
    assert funding["n_points"] == funding["n"] == 300
    assert funding["n_calendar_days"] == 300
    assert funding["coverage_ratio"] == 1.0
    assert funding["native_frequency"] == "1d"
    assert funding["first"] == DAY0 + DAY - 1
    assert funding["last"] == DAY0 + 300 * DAY - 1
    unavailable = next(f for f in factors if f["factor_name"] == "open_interest")
    assert unavailable["status"] == "unavailable"
    assert unavailable["series"] == []


def test_daily_factor_without_recent_30d_data_is_stale_not_available(monkeypatch):
    fd = R.get("C1_funding_rate_raw_ema20")
    ts = [DAY0 + i * DAY + 3600 for i in range(300)]
    last_eod = (ts[-1] // DAY) * DAY + DAY - 1
    result = _materialize_raw(
        monkeypatch,
        fd,
        _raw(ts, np.arange(300) + 1.0),
        as_of=last_eod + 31 * DAY,
    )
    assert result.metadata["status"] == "stale"
    assert result.metadata["status"] != "available"
    assert result.metadata["age_days"] == 31.0
    assert result.points, "陈旧数据仍可展示，但不能进入 available 集合"


def test_payload_propagates_stale_and_pit_unsafe_without_hiding_series(tmp_path):
    db = tmp_path / "panel.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    rows = [
        (
            "okx_derivatives",
            "okx_derivatives",
            "funding_rate_pct",
            float(i + 1),
            DAY0 + i * DAY + 3600,
        )
        for i in range(300)
    ]
    rows.extend(
        ("CPIAUCSL", "CPIAUCSL", "value", float(i + 100), DAY0 + (276 + i) * DAY + 3600)
        for i in range(24)
    )
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()

    payload = P.build_eight_dim_payload(db, as_of=DAY0 + 304 * DAY - 1, min_visual_samples=10)
    factors = [f for d in payload["dimensions"] for f in d["factors"]]
    funding = next(f for f in factors if f["factor_name"] == "funding_rate")
    cpi = next(f for f in factors if f["factor_name"] == "cpi_z_momentum")
    assert funding["status"] == "stale" and funding["series"]
    assert cpi["status"] == "available" and cpi["pit_unsafe"] is True and cpi["series"]
