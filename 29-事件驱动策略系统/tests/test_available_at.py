"""G-10 宏观数据发布滞后（available_at）单元测试。

口径（RESEARCH-周期 regime §7.3）：
    * CPI / INDPRO 观测值滞后 1 个月才可知；FEDFUNDS 当日可知；
    * 严格 point-in-time：t0 只能看到 available_at ≤ t0 的观测；
    * 未知序列默认 0 天滞后，可用 overrides 显式指定（不臆造发布日历）。

本文件为 RED 阶段：函数不存在时失败。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

AS_OF = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.abc_sample_builder as m

    return m


def _dt(y, m, d):
    return datetime(y, m, d, tzinfo=timezone.utc)


# ================================================================
# A. 发布滞后
# ================================================================


def test_cpi_available_one_month_later():
    m = _mod()
    observed = _dt(2026, 1, 15)
    assert m.available_at("CPI", observed) == _dt(2026, 2, 15)


def test_indpro_available_one_month_later():
    observed = _dt(2026, 3, 31)
    assert _mod().available_at("INDPRO", observed) == _dt(2026, 4, 30)


def test_fedfunds_available_same_day():
    observed = _dt(2026, 5, 1)
    assert _mod().available_at("FEDFUNDS", observed) == observed


def test_month_shift_handles_year_rollover():
    assert _mod().available_at("CPI", _dt(2026, 12, 10)) == _dt(2027, 1, 10)


def test_overrides_apply():
    observed = _dt(2026, 1, 1)
    assert _mod().available_at("CUSTOM", observed, overrides={"CUSTOM": 5}) == _dt(2026, 1, 6)
    # 未知序列默认 0 天
    assert _mod().available_at("UNKNOWN", observed) == observed


# ================================================================
# B. point-in-time 过滤
# ================================================================


def test_filter_excludes_future_release():
    m = _mod()
    points = [(_dt(2026, 1, 15), 100.0), (_dt(2026, 2, 15), 101.0)]
    t0 = _dt(2026, 2, 20)  # 1/15 CPI 已于 2/15 发布；2/15 的需 3/15
    kept = m.filter_available(points, t0, "CPI")
    assert kept == [(_dt(2026, 1, 15), 100.0)]


def test_filter_includes_boundary_for_daily_series():
    points = [(_dt(2026, 1, 15), 1.0), (_dt(2026, 2, 1), 2.0)]
    kept = _mod().filter_available(points, _dt(2026, 2, 1), "FEDFUNDS")
    assert len(kept) == 2


def test_last_available_point_no_lookahead():
    m = _mod()
    points = [(_dt(2026, 1, 1), 1.0), (_dt(2026, 2, 1), 2.0), (_dt(2026, 3, 1), 3.0)]
    # 1/1 观测 → 2/1 可知；2/1 观测 → 3/1 可知
    assert m.last_available_point(points, _dt(2026, 2, 15), "CPI") == (_dt(2026, 1, 1), 1.0)
    assert m.last_available_point(points, _dt(2026, 1, 15), "CPI") is None


def test_filter_does_not_copy_or_mutate():
    points = [(_dt(2026, 1, 1), 1.0)]
    kept = _mod().filter_available(points, _dt(2026, 3, 1), "CPI")
    assert kept == points
