"""Task 4：PIT 发布日历（release_ts + vintage）消费侧契约测试。

覆盖：
  1. ``load_metric_series`` 按 (sub_category, metric_name, timestamp) 左连接
     ``mm_metric_release_calendar``，填 ``release_ts`` / ``vintage_ids``；
  2. 缺表 / 部分覆盖 → 保持 None（FAIL-SAFE，因子仍 pit_unsafe）；
  3. 日历齐全 → materializer 因子级 ``pit_unsafe=false``；
  4. 发布时刻只改可见性、不改数值：可见点整体后移到 release 日终；
  5. 因果前缀不变（TR-4.2）：as_of 截断 + release 叠加后逐点一致；
  6. ``load_metric_series_batch`` 同步填充（健康端点口径与概览一致）；
  7. ``export_factor_panel`` 把日历表镜像到面板库（幂等）。

只读：全部使用 tmp_path 中的临时面板库，不触碰生产库。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

# health_matrix 在 import 时把 registry 切到 AST 构建（torch-free），
# 必须先于 registry 使用导入，避免测试触发 torch。
from dreambuddy_evolution.feature_layer import health_matrix as H  # noqa: F401
from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import panel_source as PS
from dreambuddy_evolution.feature_layer import registry as R
from dreambuddy_evolution.scripts import export_factor_panel as E
from dreambuddy_evolution.scripts.backfill_macro_release_calendar import (
    build_calendar_rows,
    summarize,
)

UTC = timezone.utc
RELEASE_TABLE = "mm_metric_release_calendar"
RELEASE_LAG_DAYS = 30

# 24 个月度周期：2024-01 ~ 2025-12
PERIODS = [datetime(2024 + m // 12, m % 12 + 1, 1, tzinfo=UTC) for m in range(24)]
LIVE_TS = datetime(2025, 12, 20, 9, tzinfo=UTC)

_MM_DDL = """
CREATE TABLE mm_metrics (
    timestamp INTEGER NOT NULL,
    sub_category TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    source TEXT NOT NULL,
    metric_value REAL,
    PRIMARY KEY (timestamp, sub_category, metric_name, source)
)
"""

_RELEASE_DDL = f"""
CREATE TABLE {RELEASE_TABLE} (
    sub_category TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    timestamp INTEGER NOT NULL,
    release_ts INTEGER NOT NULL,
    vintage TEXT NOT NULL,
    basis TEXT NOT NULL,
    PRIMARY KEY (sub_category, metric_name, timestamp)
) WITHOUT ROWID
"""


def _unix(dt: datetime) -> int:
    return int(dt.timestamp())


def _release_of(period: datetime) -> datetime:
    return period + timedelta(days=RELEASE_LAG_DAYS)


def _build_panel(
    base_dir,
    with_calendar: bool = True,
    skip_calendar_index: int | None = None,
):
    """构造临时面板库：24 个月度周期点 + 1 条实时快照点（fred）。"""
    base_dir.mkdir(parents=True, exist_ok=True)
    db = base_dir / "factor_panel_v1.db"
    con = sqlite3.connect(db)
    try:
        con.execute(_MM_DDL)
        rows = [(_unix(p), "CPIAUCSL", "value", "fred", 100.0 + i) for i, p in enumerate(PERIODS)]
        rows.append((_unix(LIVE_TS), "CPIAUCSL", "value", "fred", float(100 + len(PERIODS))))
        con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)

        if with_calendar:
            con.execute(_RELEASE_DDL)
            cal = []
            for i, p in enumerate(PERIODS):
                if skip_calendar_index is not None and i == skip_calendar_index:
                    continue
                rel = _release_of(p)
                cal.append(
                    (
                        "CPIAUCSL",
                        "value",
                        _unix(p),
                        _unix(rel),
                        f"CPIAUCSL@{rel.date().isoformat()}",
                        "alfred_vintage",
                    )
                )
            cal.append(
                (
                    "CPIAUCSL",
                    "value",
                    _unix(LIVE_TS),
                    _unix(LIVE_TS),
                    f"ingest@{LIVE_TS.isoformat()}",
                    "observed_ingest",
                )
            )
            con.executemany(f"INSERT INTO {RELEASE_TABLE} VALUES (?,?,?,?,?,?)", cal)
        con.commit()
    finally:
        con.close()
    return db


def _cpi_definition():
    defs = R.definitions_for_factor("CPIAUCSL", "value")
    assert defs, "CPIAUCSL/value 未注册，测试前提不成立"
    return defs[0]


# ---------------------------------------------------------------------------
# 1. 取数层：左连接填充
# ---------------------------------------------------------------------------


def test_load_metric_series_fills_release_and_vintage(tmp_path):
    """TR-4.1：周期点填 ALFRED release，实时点填采集时刻。"""
    db = _build_panel(tmp_path)
    raw = PS.load_metric_series(db, "CPIAUCSL", "value")

    assert raw.n == len(PERIODS) + 1
    assert raw.release_ts is not None and raw.vintage_ids is not None
    assert len(raw.release_ts) == raw.n and len(raw.vintage_ids) == raw.n
    assert int(raw.release_ts[0]) == _unix(_release_of(PERIODS[0]))
    assert raw.vintage_ids[0] == f"CPIAUCSL@{_release_of(PERIODS[0]).date().isoformat()}"
    # 实时快照点：release = 自身采集时刻
    assert int(raw.release_ts[-1]) == _unix(LIVE_TS)
    assert raw.vintage_ids[-1].startswith("ingest@")
    # 不变量：发布时刻不早于观测时刻
    assert all(int(r) >= int(t) for r, t in zip(raw.release_ts, raw.timestamps, strict=True))


def test_load_metric_series_without_calendar_table_keeps_none(tmp_path):
    """缺表 → 维持现状（None），不伪造发布时刻。"""
    db = _build_panel(tmp_path, with_calendar=False)
    raw = PS.load_metric_series(db, "CPIAUCSL", "value")
    assert raw.n == len(PERIODS) + 1
    assert raw.release_ts is None and raw.vintage_ids is None


def test_partial_calendar_stays_unsafe(tmp_path):
    """部分覆盖不降级为「部分安全」：整因子保持 pit_unsafe。"""
    db = _build_panel(tmp_path, skip_calendar_index=3)
    raw = PS.load_metric_series(db, "CPIAUCSL", "value")
    assert raw.release_ts is None and raw.vintage_ids is None


def test_calendar_truncates_pre_release_history(tmp_path):
    """发布日历覆盖起点之前的历史无发布证据 → 移出严格序列（不伪造发布日）。"""
    db = _build_panel(tmp_path, with_calendar=False)
    con = sqlite3.connect(db)
    try:
        con.execute(_RELEASE_DDL)
        calendar = [
            (
                "CPIAUCSL",
                "value",
                _unix(p),
                _unix(_release_of(p)),
                f"CPIAUCSL@{_release_of(p).date().isoformat()}",
                "alfred_vintage",
            )
            for p in PERIODS[10:]
        ]
        calendar.append(
            (
                "CPIAUCSL",
                "value",
                _unix(LIVE_TS),
                _unix(LIVE_TS),
                f"ingest@{LIVE_TS.isoformat()}",
                "observed_ingest",
            )
        )
        con.executemany(f"INSERT INTO {RELEASE_TABLE} VALUES (?,?,?,?,?,?)", calendar)
        con.commit()
    finally:
        con.close()

    raw = PS.load_metric_series(db, "CPIAUCSL", "value")
    # 只剩第 10 个周期之后的 24-10=14 个月度点 + 实时快照点
    assert raw.n == len(PERIODS) - 10 + 1
    assert int(raw.timestamps[0]) == _unix(PERIODS[10])
    assert raw.release_ts is not None
    fd = _cpi_definition()
    res = M.materialize_metadata_only(db, fd, as_of=None, min_visual_samples=250)
    assert res.metadata["pit_unsafe"] is False


# ---------------------------------------------------------------------------
# 2. 因子级 pit_unsafe
# ---------------------------------------------------------------------------


def test_pit_unsafe_false_when_calendar_present(tmp_path):
    db = _build_panel(tmp_path)
    fd = _cpi_definition()
    res = M.materialize_metadata_only(db, fd, as_of=None, min_visual_samples=250)
    assert res.metadata["pit_unsafe"] is False
    assert res.metadata["n_points"] == len(PERIODS) + 1


def test_pit_unsafe_true_without_calendar(tmp_path):
    db = _build_panel(tmp_path, with_calendar=False)
    fd = _cpi_definition()
    res = M.materialize_metadata_only(db, fd, as_of=None, min_visual_samples=250)
    assert res.metadata["pit_unsafe"] is True


# ---------------------------------------------------------------------------
# 3. 可见性与因果前缀
# ---------------------------------------------------------------------------


def test_release_delays_visibility_without_changing_values(tmp_path):
    """数据值不变，仅可见日从「观测日终」后移到「发布日终」。"""
    db_with = _build_panel(tmp_path / "with")
    db_without = _build_panel(tmp_path / "without", with_calendar=False)
    fd = _cpi_definition()
    as_of = _unix(datetime(2026, 1, 31, tzinfo=UTC))

    with_rel = [p for p in M.materialize(db_with, fd, as_of=as_of) if p.observed_mask]
    without_rel = [p for p in M.materialize(db_without, fd, as_of=as_of) if p.observed_mask]

    # 发布日历只改可见时刻，不改取值：数值集合必须完全一致（顺序可因可见日重排——
    # 例如 2025-12 月观测发布日 12-31 晚于 12-20 的实时快照）。
    assert sorted(p.raw_value for p in with_rel) == sorted(p.raw_value for p in without_rel)
    assert with_rel[0].t == _unix(_release_of(PERIODS[0])) + 86399
    assert without_rel[0].t == _unix(PERIODS[0]) + 86399
    # 发布日历生效后，每个点都不得早于其发布日终
    for p in with_rel:
        assert p.published_at is not None
        assert p.t >= p.published_at


def test_prefix_invariance_under_as_of(tmp_path):
    """TR-4.2：release 只影响可见性，as_of 前缀逐点不变。"""
    db = _build_panel(tmp_path)
    fd = _cpi_definition()
    cut = _unix(_release_of(PERIODS[5])) - 1  # 第 6 个观测发布前 1 秒

    early = M.materialize_with_metadata(db, fd, as_of=cut).points
    latest = M.materialize_with_metadata(
        db, fd, as_of=_unix(datetime(2026, 1, 31, tzinfo=UTC))
    ).points
    # 日网格在「最后一个可见观测日」截断，因此前缀 = 早跑最后一点之前的全部点。
    last_t = early[-1].t
    late_prefix = [p for p in latest if p.t <= last_t]

    def key(p):
        return (p.t, p.raw_value, p.observed_mask, p.deviation, p.percentile, p.available_at)

    assert [key(p) for p in early] == [key(p) for p in late_prefix]
    # 第 6 个观测在发布前不可见（前缀里不存在该值）
    assert not any(p.observed_mask and p.raw_value == 105.0 for p in early)


# ---------------------------------------------------------------------------
# 4. 健康端点批量取数口径一致
# ---------------------------------------------------------------------------


def test_batch_load_fills_release(tmp_path):
    db = _build_panel(tmp_path)
    out = H.load_metric_series_batch(db, [("CPIAUCSL", "value")], None)
    raw = out[("CPIAUCSL", "value")]
    assert raw.n == len(PERIODS) + 1
    assert raw.release_ts is not None and len(raw.release_ts) == raw.n
    assert int(raw.release_ts[0]) == _unix(_release_of(PERIODS[0]))


def test_batch_load_without_calendar_keeps_none(tmp_path):
    db = _build_panel(tmp_path, with_calendar=False)
    out = H.load_metric_series_batch(db, [("CPIAUCSL", "value")], None)
    assert out[("CPIAUCSL", "value")].release_ts is None


# ---------------------------------------------------------------------------
# 5. 面板导出镜像日历表
# ---------------------------------------------------------------------------


def test_export_copies_release_calendar(tmp_path):
    src = _build_panel(tmp_path / "src")
    out = tmp_path / "panel_out.db"
    report = E.export_factor_panel(str(src), str(out), sources=("fred",))
    assert report["release_calendar"] == len(PERIODS) + 1

    con = sqlite3.connect(out)
    try:
        n = con.execute(f"SELECT COUNT(*) FROM {RELEASE_TABLE}").fetchone()[0]
        assert n == len(PERIODS) + 1
        # 幂等：重复导出不重复累积
        con.close()
        E.export_factor_panel(str(src), str(out), sources=("fred",))
        con = sqlite3.connect(out)
        assert con.execute(f"SELECT COUNT(*) FROM {RELEASE_TABLE}").fetchone()[0] == n
    finally:
        con.close()


def test_export_keeps_panel_usable_when_calendar_absent(tmp_path):
    src = _build_panel(tmp_path / "src", with_calendar=False)
    out = tmp_path / "panel_out.db"
    report = E.export_factor_panel(str(src), str(out), sources=("fred",))
    assert report["release_calendar"] == 0
    # 面板仍可正常取数（无日历 → None，FAIL-SAFE）
    raw = PS.load_metric_series(out, "CPIAUCSL", "value")
    assert raw.n == len(PERIODS) + 1
    assert raw.release_ts is None


# ---------------------------------------------------------------------------
# 6. 回填脚本纯函数（假 ALFRED 数据，不触网）
# ---------------------------------------------------------------------------


def test_build_calendar_rows_basis_and_invariant():
    periods = [_unix(p) for p in PERIODS]
    live = _unix(LIVE_TS)
    first_release = {p.date().isoformat(): _release_of(p).date().isoformat() for p in PERIODS}

    rows = build_calendar_rows(
        periods + [live],
        first_release,
        "CPIAUCSL",
        evidence_start=PERIODS[0].date(),
    )
    by_ts = {r[2]: r for r in rows}

    assert by_ts[periods[0]][3] == _unix(_release_of(PERIODS[0]))
    assert by_ts[periods[0]][4] == f"CPIAUCSL@{_release_of(PERIODS[0]).date().isoformat()}"
    assert by_ts[periods[0]][5] == "alfred_vintage"
    # 实时快照点：release = 采集时刻
    assert by_ts[live][3] == live and by_ts[live][5] == "observed_ingest"
    # PIT 不变量：发布时刻不早于观测时刻
    assert all(r[3] >= r[2] for r in rows)


def test_build_calendar_rows_unmatched_falls_back_to_ingest():
    """未命中 ALFRED 的快照行以采集时刻为可得时刻，并留痕（整点未命中可复核）。"""
    ts = _unix(PERIODS[0])
    rows = build_calendar_rows([ts], {}, "CPIAUCSL")
    assert rows[0][3] == ts and rows[0][5] == "observed_ingest"
    assert summarize(rows)["observed_ingest"] == 1
    assert summarize(rows)["midnight_unmatched"] == 1
    assert summarize(rows)["rows"] == 1


def test_build_calendar_rows_tz8_history_matches_period():
    """按本地日（+8h）存储的历史行回查命中该周期真实发布日。"""
    period = PERIODS[0]
    shifted = _unix(period) - 8 * 3600  # period 00:00+08 == 前一日 16:00Z
    first_release = {period.date().isoformat(): _release_of(period).date().isoformat()}

    rows = build_calendar_rows([shifted], first_release, "CPIAUCSL", evidence_start=period.date())
    assert rows[0][5] == "alfred_vintage_tz8"
    assert rows[0][3] == _unix(_release_of(period))


def test_build_calendar_rows_skips_pre_alfred_history():
    """早于首个 ALFRED vintage 的观测不写日历（无发布证据）。"""
    early = _unix(datetime(1947, 1, 1, tzinfo=UTC))
    first_release = {PERIODS[0].date().isoformat(): _release_of(PERIODS[0]).date().isoformat()}

    rows = build_calendar_rows(
        [early, _unix(PERIODS[0])],
        first_release,
        "CPIAUCSL",
        evidence_start=PERIODS[0].date(),
    )
    assert [r[2] for r in rows] == [_unix(PERIODS[0])]


def test_build_calendar_rows_unmatched_prefers_first_vintage_observed_at():
    """真实月度点未命中 ALFRED 时，release 用首次采集时刻而非月初观测期。"""
    period = _unix(PERIODS[0])
    first_seen = _unix(PERIODS[0] + timedelta(days=13, hours=2))

    rows = build_calendar_rows(
        [period],
        {},
        "CPIAUCSL",
        evidence_start=PERIODS[0].date(),
        observed_at={period: first_seen},
    )

    assert rows[0][3] == first_seen
    assert rows[0][4] == f"ingest@{datetime.fromtimestamp(first_seen, UTC).isoformat()}"
    assert rows[0][5] == "observed_ingest"


def test_read_first_observed_at_returns_earliest_vintage_per_period(tmp_path):
    from dreambuddy_evolution.scripts.backfill_macro_release_calendar import (
        _read_first_observed_at,
    )

    db = tmp_path / "core.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE mm_metric_vintages (source TEXT, sub_category TEXT, metric_name TEXT,"
        " period_ts INTEGER, observed_at INTEGER, metric_value REAL)"
    )
    period = _unix(PERIODS[0])
    con.executemany(
        "INSERT INTO mm_metric_vintages VALUES ('fred','CPIAUCSL','value',?,?,337.1)",
        [(period, 1797000000), (period, 1796000000), (period + 86400, 1795000000)],
    )
    con.commit()
    con.close()

    assert _read_first_observed_at(db, "CPIAUCSL") == {
        period: 1796000000,
        period + 86400: 1795000000,
    }


def test_series_covers_original_and_expanded_macro_keys():
    """P0-D：日历覆盖从 6 键扩到宏观主序列，原有 6 键不得丢失。"""
    from dreambuddy_evolution.scripts.backfill_macro_release_calendar import SERIES

    original = {"CPIAUCSL", "PPIACO", "FEDFUNDS", "DGS10", "DTWEXBGS", "VIXCLS"}
    assert original.issubset(set(SERIES))
    # 扩键后的宏观主序列
    for key in ("PAYEMS", "INDPRO", "GDPC1", "ICSA", "HOUST", "M2SL"):
        assert key in SERIES
    # 无重复
    assert len(SERIES) == len(set(SERIES))
