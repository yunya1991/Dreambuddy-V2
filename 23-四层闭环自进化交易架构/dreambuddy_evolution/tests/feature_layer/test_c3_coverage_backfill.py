"""Task 5：C3 链上三因子日覆盖回填（blockchain.info charts）契约测试。

覆盖：
  1. ``plan_missing_days`` 只规划缺失日（TR-5.2：不碰已有观测日）；
  2. 已有观测日只要当天任意时刻有记录，就整天跳过（不覆盖、不并点）；
  3. ``run --dry-run`` 零写入；实写只新增缺失日且值等于源值；
  4. ``run`` 幂等（TR-5.3）：复跑 inserted=0，行数不变；
  5. 回填后 materializer ``coverage_ratio ≥ 0.90``（TR-5.1）。

只读：全部使用 tmp_path 临时库，不触碰生产库，也不联网（源序列注入）。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

# health_matrix 在 import 时把 registry 切到 AST 构建（torch-free），必须先导入。
from dreambuddy_evolution.feature_layer import health_matrix as _H  # noqa: F401
from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import registry as R
from dreambuddy_evolution.scripts.backfill_c3_coverage import (
    TARGETS,
    existing_day_starts,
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


def _seed(db, metric: str, rows: list[tuple[int, float]], source: str = "blockchain_info"):
    """写入 ``(timestamp, value)`` 行（模拟既有稀疏历史）。"""
    con = sqlite3.connect(db)
    try:
        con.execute(_MM_DDL)
        con.executemany(
            "INSERT INTO mm_metrics (source, sub_category, metric_name, metric_value, timestamp) "
            "VALUES (?, 'btc_basics', ?, ?, ?)",
            [(source, metric, v, ts) for ts, v in rows],
        )
        con.commit()
    finally:
        con.close()


def _rows(db, metric: str) -> list[tuple[int, float]]:
    con = sqlite3.connect(db)
    try:
        return [
            (int(r[0]), float(r[1]))
            for r in con.execute(
                "SELECT timestamp, metric_value FROM mm_metrics "
                "WHERE sub_category = 'btc_basics' AND metric_name = ? ORDER BY timestamp",
                (metric,),
            )
        ]
    finally:
        con.close()


def test_targets_cover_three_c3_metrics():
    assert {(t.sub_category, t.metric_name) for t in TARGETS} == {
        ("btc_basics", "active_addresses"),
        ("btc_basics", "tx_count_24h"),
        ("btc_basics", "hashrate"),
    }
    for t in TARGETS:
        assert R.get(t.factor_id) is not None, t.factor_id


def test_plan_missing_days_only_returns_unobserved_days():
    existing = {_day("2024-01-01"), _day("2024-01-03")}
    source = {
        _day("2024-01-01"): 10.0,
        _day("2024-01-02"): 20.0,
        _day("2024-01-03"): 30.0,
        _day("2024-01-04"): 40.0,
    }
    plan = plan_missing_days(existing, source)
    assert plan == [(_day("2024-01-02"), 20.0), (_day("2024-01-04"), 40.0)]


def test_existing_day_with_intraday_point_blocks_whole_day(tmp_path):
    """当天任意时刻已有观测 → 整天视为已覆盖（不插正午点、不改既有值）。"""
    db = tmp_path / "dal.db"
    _seed(db, "active_addresses", [(_day("2024-01-02") + 8 * 3600, 7.0)])
    existing = existing_day_starts(db, "btc_basics", "active_addresses")
    assert existing == {_day("2024-01-02")}
    source = {_day("2024-01-02"): 999.0, _day("2024-01-03"): 5.0}
    assert plan_missing_days(existing, source) == [(_day("2024-01-03"), 5.0)]


def test_dry_run_writes_nothing(tmp_path):
    db = tmp_path / "dal.db"
    _seed(db, "hashrate", [(_day("2024-01-01"), 1.0)])
    series = {"hash-rate": {_day("2024-01-01"): 1.0, _day("2024-01-02"): 2.0}}
    report = run(db, dry_run=True, series_by_chart=series)
    assert report["hashrate"]["to_insert"] == 1
    assert report["hashrate"]["inserted"] == 0
    assert _rows(db, "hashrate") == [(_day("2024-01-01"), 1.0)]


def test_backfill_adds_missing_days_and_keeps_existing_values(tmp_path):
    db = tmp_path / "dal.db"
    seed = [(_day("2024-01-01"), 1.0), (_day("2024-01-02") + 8 * 3600, 0.0)]
    _seed(db, "tx_count_24h", seed)
    series = {
        "n-transactions": {
            _day("2024-01-01"): 111.0,  # 已有日：源值不同也不得覆盖
            _day("2024-01-02"): 222.0,  # 已有小时点：整天跳过
            _day("2024-01-03"): 333.0,
            _day("2024-01-04"): 444.0,
        }
    }
    report = run(db, series_by_chart=series)
    assert report["tx_count_24h"]["inserted"] == 2
    assert _rows(db, "tx_count_24h") == [
        (_day("2024-01-01"), 1.0),
        (_day("2024-01-02") + 8 * 3600, 0.0),
        (_day("2024-01-03"), 333.0),
        (_day("2024-01-04"), 444.0),
    ]


def test_backfill_is_idempotent(tmp_path):
    db = tmp_path / "dal.db"
    _seed(db, "active_addresses", [(_day("2024-01-01"), 1.0)])
    series = {
        "n-unique-addresses": {
            _day("2024-01-01"): 1.0,
            _day("2024-01-02"): 2.0,
            _day("2024-01-03"): 3.0,
        }
    }
    first = run(db, series_by_chart=series)
    assert first["active_addresses"]["inserted"] == 2
    snapshot = _rows(db, "active_addresses")
    second = run(db, series_by_chart=series)
    assert second["active_addresses"]["to_insert"] == 0
    assert second["active_addresses"]["inserted"] == 0
    assert _rows(db, "active_addresses") == snapshot


def test_backfill_reaches_coverage_threshold(tmp_path):
    """TR-5.1：稀疏历史（每 4 天 1 点）回填后 coverage_ratio ≥ 0.90。"""
    db = tmp_path / "dal.db"
    start = datetime(2024, 1, 1, tzinfo=UTC)
    span = 400
    source = {int((start + timedelta(days=i)).timestamp()): float(1000 + i) for i in range(span)}
    # 既有：每 4 天 1 点（模拟旧采样），value 故意与源不同以验证不被改写
    seed_days = list(range(0, span, 4))
    _seed(
        db,
        "active_addresses",
        [(int((start + timedelta(days=i)).timestamp()), 1.0) for i in seed_days],
    )

    report = run(db, series_by_chart={"n-unique-addresses": source})
    assert report["active_addresses"]["inserted"] == span - len(seed_days)

    fd = R.get("C3_active_addresses_raw_ema20")
    result = M.materialize_with_metadata(db, fd, min_visual_samples=250)
    meta = result.metadata
    assert meta["n_calendar_days"] == span
    assert meta["coverage_ratio"] >= 0.90
    assert meta["status"] == "available"
