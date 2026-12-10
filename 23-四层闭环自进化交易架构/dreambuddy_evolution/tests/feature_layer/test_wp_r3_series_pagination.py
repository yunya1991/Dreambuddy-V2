"""WP-R3：完整时序分页契约测试。

覆盖 PLAN §5 门禁：页边界、乱序/重复、缺测 NaN、完整历史可达、固定快照、
隔离白名单，以及前后端类型字段（feature_method_id/feature_role/leader_asset/
value_validation_status、同因子 raw 与副图 dev/pct）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

from dreambuddy_evolution.feature_layer import projection as P

DAY = 86400
BASE = 1700000000


def _point(t: int, raw: float = 1.0, dev: float = 0.0) -> SimpleNamespace:
    return SimpleNamespace(
        t=t,
        raw_value=raw,
        transform_value=raw,
        anchor_value=raw,
        absolute_deviation=dev,
        deviation=dev,
        percentile=0.5,
        status="ok",
    )


def _seed_matched_db(tmp_path: Path, days: int = 300) -> Path:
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
            float((i % 7) * 0.01),
            BASE + i * DAY,
        )
        for i in range(days)
    ]
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


# ---------------------------------------------------------------------------
# 序列页切分：边界 / 乱序 / 重复 / 缺测
# ---------------------------------------------------------------------------


def test_series_page_returns_latest_limit_with_cursor():
    points = [_point(BASE + i * DAY) for i in range(100)]
    page, meta = P._series_page(points, limit=10)
    assert [p["t"] for p in page] == [BASE + i * DAY for i in range(90, 100)]
    assert meta["total_points"] == 100
    assert meta["returned_points"] == 10
    assert meta["has_more"] is True
    assert meta["next_before"] == BASE + 90 * DAY


def test_series_page_walk_reaches_full_history():
    points = [_point(BASE + i * DAY, raw=float(i)) for i in range(100)]
    collected: list[int] = []
    cursor = None
    for _ in range(100):
        page, meta = P._series_page(points, before=cursor, limit=7)
        collected = [p["t"] for p in page] + collected
        if not meta["has_more"]:
            break
        cursor = meta["next_before"]
    assert collected == [BASE + i * DAY for i in range(100)]
    assert len(collected) == len(set(collected)) == 100


def test_series_page_sorts_and_dedupes_by_timestamp():
    points = [
        _point(BASE + 2 * DAY, raw=2.0),
        _point(BASE, raw=0.0),
        _point(BASE + 2 * DAY, raw=22.0),  # 同 t 后写入优先
        _point(BASE + DAY, raw=1.0),
    ]
    page, meta = P._series_page(points, limit=None)
    assert [p["t"] for p in page] == [BASE, BASE + DAY, BASE + 2 * DAY]
    assert page[-1]["raw"] == 22.0
    assert meta["total_points"] == 3
    assert meta["has_more"] is False
    assert meta["next_before"] is None


def test_series_page_window_filters_start_end_before():
    points = [_point(BASE + i * DAY) for i in range(20)]
    page, meta = P._series_page(points, start=BASE + 5 * DAY, end=BASE + 15 * DAY, limit=None)
    assert [p["t"] for p in page] == [BASE + i * DAY for i in range(5, 16)]
    assert meta["total_points"] == 11
    page, meta = P._series_page(points, before=BASE + 5 * DAY, limit=None)
    assert [p["t"] for p in page] == [BASE + i * DAY for i in range(5)]
    assert meta["total_points"] == 5


def test_series_page_limit_none_reads_full_series():
    """内部审计可显式读取完整序列（limit=None 不截断）。"""
    points = [_point(BASE + i * DAY) for i in range(900)]
    page, meta = P._series_page(points, limit=None)
    assert len(page) == 900
    assert meta["returned_points"] == 900
    assert meta["has_more"] is False


def test_series_page_keeps_nan_gaps_as_null():
    points = [
        _point(BASE, raw=1.0, dev=0.2),
        _point(BASE + DAY, raw=float("nan"), dev=float("nan")),
    ]
    page, _ = P._series_page(points, limit=None)
    assert page[1]["raw"] is None
    assert page[1]["dev"] is None


# ---------------------------------------------------------------------------
# payload 契约：分页字段 / 血缘 / 固定快照 / 隔离
# ---------------------------------------------------------------------------


def _funding(payload: dict) -> dict:
    c1 = next(d for d in payload["dimensions"] if d["dimension"] == "C1")
    return next(f for f in c1["factors"] if f["factor_name"] == "funding_rate")


def test_payload_series_meta_and_lineage_fields(tmp_path):
    db = _seed_matched_db(tmp_path)
    payload = P.build_eight_dim_payload(
        db, symbols=["BTC"], min_visual_samples=10, snapshot_id="snap-r3", limit=50
    )
    factor = _funding(payload)
    assert factor["status"] == "available"
    assert len(factor["series"]) == 50
    meta = factor["series_meta"]
    assert meta["total_points"] == 299
    assert meta["returned_points"] == 50
    assert meta["has_more"] is True
    assert meta["next_before"] == factor["series"][0]["t"]
    assert meta["as_of"] == payload["as_of"]
    assert meta["snapshot_id"] == "snap-r3"
    # 血缘字段：前端主副图判定依据
    for key in ("feature_method_id", "feature_role", "leader_asset", "value_validation_status"):
        assert key in factor
    # 同因子 raw、主图技术化序列与副图 dev/pct 同点提供
    assert {"raw", "transformed", "dev", "pct"} <= set(factor["series"][0])


def test_payload_fixed_snapshot_across_pages(tmp_path):
    db = _seed_matched_db(tmp_path)
    first = P.build_eight_dim_payload(
        db, symbols=["BTC"], min_visual_samples=10, snapshot_id="snap-fixed", limit=40
    )
    f1 = _funding(first)
    cursor = f1["series_meta"]["next_before"]
    second = P.build_eight_dim_payload(
        db,
        as_of=first["as_of"],
        symbols=["BTC"],
        min_visual_samples=10,
        snapshot_id="snap-fixed",
        before=cursor,
        limit=40,
    )
    f2 = _funding(second)
    assert second["snapshot_id"] == "snap-fixed"
    assert f2["series_meta"]["as_of"] == first["as_of"]
    assert f2["series_meta"]["snapshot_id"] == "snap-fixed"
    joined = [p["t"] for p in f2["series"]] + [p["t"] for p in f1["series"]]
    assert joined == sorted(joined)
    assert len(joined) == len(set(joined)) == 80


def test_payload_pagination_keeps_isolation_whitelist(tmp_path):
    db = _seed_matched_db(tmp_path)
    payload = P.build_eight_dim_payload(
        db, symbols=["BTC"], min_visual_samples=10, snapshot_id="snap-iso", limit=30
    )
    assert P.assert_payload_isolation(payload) == []
    assert payload["series_page"]["snapshot_id"] == "snap-iso"
    assert payload["series_page"]["limit"] == 30


def test_unavailable_factor_has_empty_series_meta(tmp_path):
    db = tmp_path / "empty.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    con.commit()
    con.close()
    payload = P.build_eight_dim_payload(db, symbols=["BTC"], min_visual_samples=10, limit=30)
    for dim in payload["dimensions"]:
        for factor in dim["factors"]:
            if factor["status"] != "unavailable":
                continue
            assert factor["series"] == []
            meta = factor["series_meta"]
            assert meta["total_points"] == 0
            assert meta["returned_points"] == 0
            assert meta["has_more"] is False
            assert meta["next_before"] is None
