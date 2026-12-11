"""C1 衍生品回填 + 早期展示契约测试（2026-12-11 用户裁决）。

覆盖：
  1. 回填目标键正确：LSR 写面板键，OKX OI 只写 auxiliary 键（严禁混入全市场面板因子）；
  2. ``plan_missing_days`` 只规划缺失日（同日任意观测即整天跳过）；
  3. ``run --dry-run`` 零写入；实写只新增缺失日且值等于源值；
  4. ``run`` 幂等：复跑 inserted=0，行数不变；
  5. 「今天积累就展示今天」：C1 衍生品 1 个观测即可 available + warming_up=True；
  6. 样本 ≥90 天后 warming_up=False；
  7. 非 C1 因子仍受 250 天默认门槛约束（防放宽外溢）。

只读：全部使用 tmp_path 临时库，不触碰生产库，也不联网（源序列注入）。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

# health_matrix 在 import 时把 registry 切到 AST 构建（torch-free），必须先导入。
from dreambuddy_evolution.feature_layer import health_matrix as _H  # noqa: F401
from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import panel_source as PS
from dreambuddy_evolution.feature_layer import registry as R
from dreambuddy_evolution.scripts.backfill_c1_derivatives import (
    TARGETS,
    existing_day_starts,
    fetch_daily_series,
    okx_ts_to_seconds,
    plan_missing_days,
    run,
)

UTC = timezone.utc
DAY = 86400

_MM_DDL = """
CREATE TABLE mm_metrics (
    source TEXT NOT NULL,
    sub_category TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    metric_value REAL,
    timestamp INTEGER NOT NULL,
    PRIMARY KEY (source, sub_category, metric_name, timestamp)
) WITHOUT ROWID
"""


def _day(iso: str) -> int:
    return int(datetime.fromisoformat(iso).replace(tzinfo=UTC).timestamp())


def _seed(db, sub: str, metric: str, rows: list[tuple[int, float]], source: str = "okx"):
    con = sqlite3.connect(db)
    try:
        con.execute(_MM_DDL)
        con.executemany(
            "INSERT INTO mm_metrics (source, sub_category, metric_name, metric_value, timestamp) "
            "VALUES (?, ?, ?, ?, ?)",
            [(source, sub, metric, v, ts) for ts, v in rows],
        )
        con.commit()
    finally:
        con.close()


def _rows(db, sub: str, metric: str) -> list[tuple[int, float]]:
    con = sqlite3.connect(db)
    try:
        return [
            (int(r[0]), float(r[1]))
            for r in con.execute(
                "SELECT timestamp, metric_value FROM mm_metrics "
                "WHERE sub_category = ? AND metric_name = ? ORDER BY timestamp",
                (sub, metric),
            )
        ]
    finally:
        con.close()


def _raw(metric: str, timestamps, values) -> PS.RawSeries:
    ts = np.asarray(timestamps, dtype=np.int64)
    return PS.RawSeries(
        sub_category="long_short_ratio",
        metric_name=metric,
        timestamps=ts,
        values=np.asarray(values, dtype=float),
        available_at=ts.copy(),
    )


def _materialize_raw(monkeypatch, fd, raw):
    monkeypatch.setattr(M, "load_metric_series", lambda *args, **kwargs: raw)
    return M.materialize_with_metadata(Path("unused.db"), fd)


def test_targets_cover_c1_panel_and_auxiliary_keys():
    keys = {(t.sub_category, t.metric_name) for t in TARGETS}
    assert ("long_short_ratio", "long_short_ratio") in keys
    assert ("okx_derivatives", "open_interest_usd") in keys
    # OKX 单交易所 OI 与 panewslab 全市场 OI 量级不同，严禁写入面板因子键。
    assert ("derivatives_spot", "fut_open_interest_usd") not in keys
    assert R.get("C1_long_short_ratio_raw_ema20") is not None


def test_okx_millisecond_timestamps_are_normalized_to_seconds():
    # OKX rubik 返回毫秒；未归一化会把规划日推到 1000 倍未来、与库里秒级时间戳完全不重叠。
    assert okx_ts_to_seconds("1796918400000") == 1796918400
    assert okx_ts_to_seconds(1796918400000) == 1796918400
    assert okx_ts_to_seconds("1796918400") == 1796918400
    assert okx_ts_to_seconds("oops") is None


class _FakeResp:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "code": "0",
            "data": [["1796918400000", "1.96"], ["1796832000000", "1.95"]],
        }


class _FakeSession:
    def get(self, *args, **kwargs) -> _FakeResp:
        return _FakeResp()


def test_fetch_daily_series_normalizes_ms_and_extracts_value():
    # OKX rubik 日频时间戳为交易所时区（16:00Z），统一落到其所在 UTC 日 00:00Z。
    out = fetch_daily_series("long-short-account-ratio", 1, session=_FakeSession())
    assert out == {1796860800: 1.96, 1796774400: 1.95}


def test_plan_missing_days_only_returns_unobserved_days():
    existing = {_day("2024-01-01"), _day("2024-01-03")}
    source = {
        _day("2024-01-01"): 1.1,
        _day("2024-01-02"): 1.2,
        _day("2024-01-03"): 1.3,
        _day("2024-01-04"): 1.4,
    }
    assert plan_missing_days(existing, source) == [
        (_day("2024-01-02"), 1.2),
        (_day("2024-01-04"), 1.4),
    ]


def test_existing_intraday_point_blocks_whole_day(tmp_path):
    db = tmp_path / "dal.db"
    _seed(
        db,
        "long_short_ratio",
        "long_short_ratio",
        [(_day("2024-01-02") + 8 * 3600, 2.5)],
        source="long_short_ratio",
    )
    existing = existing_day_starts(db, "long_short_ratio", "long_short_ratio")
    assert existing == {_day("2024-01-02")}
    source = {_day("2024-01-02"): 9.9, _day("2024-01-03"): 1.7}
    assert plan_missing_days(existing, source) == [(_day("2024-01-03"), 1.7)]


def test_dry_run_writes_nothing(tmp_path):
    db = tmp_path / "dal.db"
    _seed(db, "long_short_ratio", "long_short_ratio", [(_day("2024-01-01"), 1.0)])
    series = {
        "long-short-account-ratio": {
            _day("2024-01-01"): 1.0,
            _day("2024-01-02"): 2.0,
        }
    }
    report = run(db, dry_run=True, series_by_endpoint=series)
    assert report["long_short_ratio/long_short_ratio"]["to_insert"] == 1
    assert report["long_short_ratio/long_short_ratio"]["inserted"] == 0
    assert _rows(db, "long_short_ratio", "long_short_ratio") == [(_day("2024-01-01"), 1.0)]


def test_backfill_adds_missing_days_and_keeps_existing_values(tmp_path):
    db = tmp_path / "dal.db"
    seed = [(_day("2024-01-01"), 1.0), (_day("2024-01-02") + 8 * 3600, 2.0)]
    _seed(db, "long_short_ratio", "long_short_ratio", seed)
    series = {
        "long-short-account-ratio": {
            _day("2024-01-01"): 111.0,  # 已有日：源值不同也不得覆盖
            _day("2024-01-02"): 222.0,  # 已有小时点：整天跳过
            _day("2024-01-03"): 333.0,
            _day("2024-01-04"): 444.0,
        }
    }
    report = run(db, series_by_endpoint=series)
    assert report["long_short_ratio/long_short_ratio"]["inserted"] == 2
    assert _rows(db, "long_short_ratio", "long_short_ratio") == [
        (_day("2024-01-01"), 1.0),
        (_day("2024-01-02") + 8 * 3600, 2.0),
        (_day("2024-01-03"), 333.0),
        (_day("2024-01-04"), 444.0),
    ]


def test_backfill_is_idempotent(tmp_path):
    db = tmp_path / "dal.db"
    _seed(db, "long_short_ratio", "long_short_ratio", [(_day("2024-01-01"), 1.0)])
    series = {
        "long-short-account-ratio": {
            _day("2024-01-01"): 1.0,
            _day("2024-01-02"): 2.0,
            _day("2024-01-03"): 3.0,
        }
    }
    first = run(db, series_by_endpoint=series)
    assert first["long_short_ratio/long_short_ratio"]["inserted"] == 2
    snapshot = _rows(db, "long_short_ratio", "long_short_ratio")
    second = run(db, series_by_endpoint=series)
    assert second["long_short_ratio/long_short_ratio"]["to_insert"] == 0
    assert second["long_short_ratio/long_short_ratio"]["inserted"] == 0
    assert _rows(db, "long_short_ratio", "long_short_ratio") == snapshot


def test_c1_single_observation_is_displayable_with_warming_up(monkeypatch):
    """用户裁决：今天积累就展示今天——1 个观测即可 available。"""
    fd = R.get("C1_long_short_ratio_raw_ema20")
    raw = _raw("long_short_ratio", [_day("2026-12-11")], [1.96])
    result = _materialize_raw(monkeypatch, fd, raw)
    md = result.metadata
    assert md["status"] == "available"
    assert md["unavailable_reason"] == ""
    assert md["min_calendar_days"] == 1
    assert md["warming_up"] is True
    assert md["n_calendar_days"] == 1
    assert result.points and result.points[0].raw_value == 1.96


def test_c1_after_ninety_days_is_no_longer_warming_up(monkeypatch):
    fd = R.get("C1_long_short_ratio_raw_ema20")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    ts = [int((start + timedelta(days=i)).timestamp()) for i in range(90)]
    result = _materialize_raw(monkeypatch, fd, _raw("long_short_ratio", ts, [1.5] * 90))
    md = result.metadata
    assert md["status"] == "available"
    assert md["n_calendar_days"] == 90
    assert md["warming_up"] is False


def test_non_c1_factor_keeps_250_day_gate(monkeypatch):
    fd = R.get("C3_hashrate_raw_ema20")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    ts = [int((start + timedelta(days=i)).timestamp()) for i in range(90)]
    raw = PS.RawSeries(
        sub_category="btc_basics",
        metric_name="hashrate",
        timestamps=np.asarray(ts, dtype=np.int64),
        values=np.ones(90),
        available_at=np.asarray(ts, dtype=np.int64),
    )
    result = _materialize_raw(monkeypatch, fd, raw)
    assert result.metadata["status"] == "unavailable"
    assert result.metadata["unavailable_reason"] == "insufficient_calendar_days"
    assert result.metadata["min_calendar_days"] == 250
    assert result.metadata["warming_up"] is False
