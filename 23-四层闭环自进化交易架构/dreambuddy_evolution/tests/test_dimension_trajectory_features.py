"""WP-F2 dimension_trajectory_features 测试。

用 monkeypatch 合成面板序列，不依赖真实 DB；重点验证：
- 特征齐全、形状对齐；
- 运动学恒等式（vel/acc/curv）；
- 取值范围与缺失显式 NaN（不填 0）；
- 前缀不变（PIT 因果，as_of 截断后前缀完全一致）；
- C4 月频；空维度优雅降级。
"""

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import dimension_trajectory_features as DTF
from dreambuddy_evolution.feature_layer.panel_source import RawSeries

DAY = 86400

C4_MONTHLY_SUBS = {"CPIAUCSL", "FEDFUNDS", "fedwatch", "PPIACO"}


def _daily_ts(n=320, start=1_600_000_000):
    start = (start // DAY) * DAY + DAY - 1
    return np.arange(start, start + n * DAY, DAY, dtype=np.int64)


def _monthly_ts(n=48):
    return np.array(
        [DTF._month_end_ts(2010 + m // 12, m % 12 + 1) for m in range(n)], dtype=np.int64
    )


def _make_loader():
    def load(_db, sub, metric):
        ts = _monthly_ts() if sub in C4_MONTHLY_SUBS else _daily_ts()
        x = np.arange(ts.size, dtype=float)
        vals = np.sin(x / 7.0 + (len(metric) % 5)) + 0.01 * x + (len(sub) % 3)
        return RawSeries(
            sub_category=sub,
            metric_name=metric,
            timestamps=ts,
            values=vals,
            available_at=ts,
        )

    return load


@pytest.fixture()
def patched(monkeypatch):
    monkeypatch.setattr(DTF.PS, "load_metric_series", _make_loader())
    return DTF


def test_feature_names_and_deferred():
    assert "trj_equal" in DTF.FEATURE_NAMES
    assert "trj_bayes" not in DTF.FEATURE_NAMES
    assert DTF.DEFERRED_FEATURES == frozenset({"trj_bayes"})


def test_build_c8_shapes(patched):
    res = patched.build_dimension_features("/tmp/none.db", "C8")
    assert res.frequency == "1d_eod"
    assert res.n_factors >= 2
    assert res.timestamps.size > 0
    for name in DTF.FEATURE_NAMES:
        assert name in res.features, name
        assert res.features[name].shape == res.timestamps.shape, name


def test_velocity_acceleration_curvature_identities(patched):
    res = patched.build_dimension_features("/tmp/none.db", "C8")
    d = res.features["trj_equal"]
    vel1 = res.features["vel_1d"]
    acc1 = res.features["acc_1d"]
    curv = res.features["curv"]

    checked = 0
    for t in range(1, d.size):
        if np.isfinite(d[t]) and np.isfinite(d[t - 1]):
            assert vel1[t] == pytest.approx(d[t] - d[t - 1])
            if np.isfinite(vel1[t - 1]):
                assert acc1[t] == pytest.approx(vel1[t] - vel1[t - 1])
            if np.isfinite(acc1[t]):
                expect = abs(acc1[t]) / (1.0 + vel1[t] ** 2) ** 1.5
                assert curv[t] == pytest.approx(expect)
            checked += 1
    assert checked > 50


def test_ranges(patched):
    res = patched.build_dimension_features("/tmp/none.db", "C8")
    agree = res.features["agree"]
    a = agree[np.isfinite(agree)]
    assert a.size > 0 and np.all(a >= -1e-9) and np.all(a <= 1 + 1e-9)

    disp = res.features["disp"]
    dv = disp[np.isfinite(disp)]
    assert dv.size > 0 and np.all(dv >= 0)

    pct = res.features["lvl_pct"]
    pv = pct[np.isfinite(pct)]
    assert pv.size > 0 and np.all(pv >= -1e-9) and np.all(pv <= 1 + 1e-9)

    rsi = res.features["ta_rsi_14"]
    rv = rsi[np.isfinite(rsi)]
    assert rv.size > 0 and np.all(rv >= 0) and np.all(rv <= 100)

    bb = res.features["ta_bb_width_20"]
    bv = bb[np.isfinite(bb)]
    assert bv.size > 0 and np.all(bv >= 0)


def test_missing_is_nan_not_zero(patched):
    res = patched.build_dimension_features("/tmp/none.db", "C8")
    # 首个点无前值 -> vel_1d 必须是 NaN，不得被填 0
    assert np.isnan(res.features["vel_1d"][0])
    # 因果稳健 z 在样本不足前应为 NaN
    assert np.all(np.isnan(res.features["lvl_rz"][: DTF.RZ_MIN - 1]))
    # 不得出现人为 0 填充：vel_1d 中 0 只可能来自真实相等，首点必 NaN
    assert not np.isnan(res.features["vel_1d"][-1])


def test_prefix_invariance(patched):
    full = patched.build_dimension_features("/tmp/none.db", "C8")
    k = full.timestamps.size // 2
    as_of = int(full.timestamps[k])
    part = patched.build_dimension_features("/tmp/none.db", "C8", as_of=as_of)

    assert np.array_equal(part.timestamps, full.timestamps[: part.timestamps.size])
    n = part.timestamps.size
    assert n == k + 1
    for name in DTF.FEATURE_NAMES:
        np.testing.assert_allclose(
            part.features[name], full.features[name][:n], rtol=0, atol=0, equal_nan=True
        )


def test_c4_monthly(patched):
    res = patched.build_dimension_features("/tmp/none.db", "C4")
    assert res.frequency == "1m_eom"
    assert res.timestamps.size > 0
    assert data_is_month_end(res.timestamps)


def data_is_month_end(ts):
    from datetime import datetime, timezone

    for t in ts:
        dt = datetime.fromtimestamp(int(t), tz=timezone.utc)
        assert dt.hour == 23 and dt.minute == 59
    return True


def test_empty_dimension_degrades(patched):
    res = patched.build_dimension_features("/tmp/none.db", "ZZ")
    assert res.n_factors == 0
    assert res.timestamps.size == 0
    assert res.features == {}


def test_build_all(patched):
    out = patched.build_all("/tmp/none.db")
    assert set(out.keys()) == set(DTF.EIGHT_DIMS)
    assert out["C8"].frequency == "1d_eod"
    assert out["C4"].frequency == "1m_eom"
