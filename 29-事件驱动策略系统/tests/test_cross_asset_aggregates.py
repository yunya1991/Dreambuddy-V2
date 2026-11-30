"""跨资产聚合特征（X07/D-E17/D-E05/D-E15/D-E16 口径）测试。"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timedelta, timezone

from event_driven.cross_asset_aggregates import CROSS_AGG_NAMES, compute

T0 = datetime(2026, 11, 20, tzinfo=timezone.utc)


def _series(start: float, step: float, days: int = 90) -> list[tuple[datetime, float]]:
    rows = []
    price = start
    for i in range(days):
        rows.append((T0 - timedelta(days=days - i), price))
        price *= 1.0 + step
    return rows


def _book() -> dict:
    return {
        "crypto_l1l2": _series(100.0, 0.01),
        "us_index": _series(200.0, 0.005),
        "precious_metal": _series(50.0, -0.002),
        "energy": _series(80.0, 0.003),
    }


def test_names_contract():
    assert CROSS_AGG_NAMES == (
        "ev_x_breadth",
        "ev_x_ret60",
        "ev_x_matrix_corr",
        "ev_x_dir_score",
        "ev_x_core_mom20",
    )


def test_breadth_counts_advancers():
    values, reasons = compute("crypto_l1l2", T0, _book())
    # 3 涨 1 跌
    assert values["ev_x_breadth"] == 0.75
    assert not reasons


def test_ret60_and_dir_score_positive_for_uptrend():
    values, _ = compute("crypto_l1l2", T0, _book())
    assert values["ev_x_ret60"] > 0
    assert values["ev_x_dir_score"] > 0

    down, _ = compute("precious_metal", T0, _book())
    assert down["ev_x_ret60"] < 0
    assert down["ev_x_dir_score"] < 0


def test_matrix_corr_positive_for_co_moving_books():
    import math

    def wave(start: float, phase: float) -> list[tuple[datetime, float]]:
        rows = []
        for i in range(90):
            price = start * (1.0 + 0.02 * math.sin(i * 0.7 + phase))
            rows.append((T0 - timedelta(days=90 - i), price))
        return rows

    book = {
        "crypto_l1l2": wave(100.0, 0.0),
        "us_index": wave(200.0, 0.1),
        "energy": wave(80.0, 0.2),
        "precious_metal": wave(50.0, 3.0),
    }
    values, _ = compute("crypto_l1l2", T0, book)
    assert 0.0 < values["ev_x_matrix_corr"] <= 1.0


def test_core_mom20_is_mean_of_members():
    book = _book()
    values, _ = compute("crypto_l1l2", T0, book)
    moms = [
        closes[-1] / closes[-21] - 1.0
        for closes in [[row[1] for row in rows] for rows in book.values()]
    ]
    assert abs(values["ev_x_core_mom20"] - sum(moms) / len(moms)) < 1e-9


def test_insufficient_buckets_is_zero_fail_open():
    values, reasons = compute("crypto_l1l2", T0, {"crypto_l1l2": _series(100.0, 0.01)})
    assert all(value == 0.0 for value in values.values())
    assert reasons


def test_invalid_t0_is_zero_fail_open():
    values, reasons = compute("crypto_l1l2", "not-a-date", _book())
    assert all(value == 0.0 for value in values.values())
    assert reasons["*"] == "t0_invalid"
