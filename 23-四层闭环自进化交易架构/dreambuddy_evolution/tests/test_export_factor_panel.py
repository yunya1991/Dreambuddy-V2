"""P0-1 因子面板导出（白名单 source、只读源库、幂等）单测。"""

import sqlite3

from dreambuddy_evolution.scripts.export_factor_panel import export_factor_panel


def _make_core_db(path):
    con = sqlite3.connect(path)
    con.execute("""
        CREATE TABLE mm_metrics (
            source TEXT NOT NULL,
            sub_category TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            metric_value REAL,
            timestamp INTEGER NOT NULL,
            PRIMARY KEY (source, sub_category, metric_name, timestamp)
        )
        """)
    rows = [
        ("bgeometrics", "btc_metrics", "mvrv", 2.0, 100),
        ("bgeometrics", "btc_metrics", "mvrv", 2.1, 200),
        ("etf_flow", "total_flow", "total_flow", 5.0, 100),
        ("not_allowed_src", "x", "y", 9.0, 100),  # 不在白名单，应被排除
    ]
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_export_only_whitelisted_sources(tmp_path):
    core = tmp_path / "core.db"
    out = tmp_path / "panel.db"
    _make_core_db(core)

    report = export_factor_panel(str(core), str(out))
    assert report["inserted"] == 3  # 排除 not_allowed_src
    assert report["total"] == 3

    con = sqlite3.connect(str(out))
    sources = {r[0] for r in con.execute("SELECT DISTINCT source FROM mm_metrics")}
    con.close()
    assert sources == {"bgeometrics", "etf_flow"}


def test_export_is_idempotent(tmp_path):
    core = tmp_path / "core.db"
    out = tmp_path / "panel.db"
    _make_core_db(core)

    first = export_factor_panel(str(core), str(out))
    second = export_factor_panel(str(core), str(out))
    assert first["total"] == second["total"] == 3


def test_export_includes_onchain_display_and_backfill_sources(tmp_path):
    core = tmp_path / "core.db"
    out = tmp_path / "panel.db"
    _make_core_db(core)
    con = sqlite3.connect(core)
    con.executemany(
        "INSERT INTO mm_metrics VALUES (?,?,?,?,?)",
        [
            ("panewslab_backfill", "utxo_age_distribution", "profit_supply_pct", 43.2, 100),
            ("kote", "utxo_age_distribution", "short_term_holder_supply_pct", 26.0, 200),
            ("kote_backfill", "utxo_age_distribution", "short_term_holder_supply_pct", 25.4, 100),
            ("coinmetrics", "coinmetrics_exchange", "exchange_netflow_btc", -2201.0, 200),
            ("coinmetrics_backfill", "coinmetrics_exchange", "exchange_netflow_btc", 100.0, 100),
        ],
    )
    con.commit()
    con.close()

    report = export_factor_panel(str(core), str(out))

    assert report["inserted"] == 8
    panel = sqlite3.connect(out)
    rows = panel.execute(
        "SELECT source, metric_name FROM mm_metrics WHERE source IN "
        "('panewslab_backfill','kote','kote_backfill','coinmetrics','coinmetrics_backfill')"
    ).fetchall()
    panel.close()
    assert len(rows) == 5


def test_full_export_removes_rows_deleted_from_source(tmp_path):
    core = tmp_path / "core.db"
    out = tmp_path / "panel.db"
    _make_core_db(core)
    export_factor_panel(str(core), str(out))

    con = sqlite3.connect(core)
    con.execute("DELETE FROM mm_metrics WHERE source='bgeometrics' AND timestamp=100")
    con.commit()
    con.close()

    report = export_factor_panel(str(core), str(out))

    assert report["inserted"] == 2
    assert report["total"] == 2
    panel = sqlite3.connect(out)
    timestamps = [
        row[0]
        for row in panel.execute(
            "SELECT timestamp FROM mm_metrics WHERE source='bgeometrics' ORDER BY timestamp"
        )
    ]
    panel.close()
    assert timestamps == [200]


def test_export_respects_time_window(tmp_path):
    core = tmp_path / "core.db"
    out = tmp_path / "panel.db"
    _make_core_db(core)

    report = export_factor_panel(str(core), str(out), start_ts=150)
    # 150 <= ts 的只有 bgeometrics@200；etf_flow@100 被排除
    assert report["total"] == 1


def _add_vintages(db_path):
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE mm_metric_vintages ("
        " source TEXT NOT NULL, sub_category TEXT NOT NULL, metric_name TEXT NOT NULL,"
        " period_ts INTEGER NOT NULL, observed_at INTEGER NOT NULL, metric_value REAL,"
        " PRIMARY KEY (source, sub_category, metric_name, period_ts, observed_at)) WITHOUT ROWID"
    )
    con.executemany(
        "INSERT INTO mm_metric_vintages VALUES (?,?,?,?,?,?)",
        [
            ("fred", "CPIAUCSL", "value", 100, 900, 300.0),
            ("fred", "CPIAUCSL", "value", 100, 950, 300.5),
            ("fred", "CPIAUCSL", "value", 200, 960, 301.0),
        ],
    )
    con.commit()
    con.close()


def test_export_mirrors_vintages(tmp_path):
    core = tmp_path / "core.db"
    out = tmp_path / "panel.db"
    _make_core_db(core)
    _add_vintages(core)

    report = export_factor_panel(str(core), str(out))
    assert report["vintages"] == 3

    panel = sqlite3.connect(out)
    n = panel.execute("SELECT COUNT(*) FROM mm_metric_vintages").fetchone()[0]
    panel.close()
    assert n == 3

    # 幂等：重复导出不重复累积
    assert export_factor_panel(str(core), str(out))["vintages"] == 3
    panel = sqlite3.connect(out)
    assert panel.execute("SELECT COUNT(*) FROM mm_metric_vintages").fetchone()[0] == 3
    panel.close()


def test_export_skips_vintages_when_disabled(tmp_path):
    core = tmp_path / "core.db"
    out = tmp_path / "panel.db"
    _make_core_db(core)
    _add_vintages(core)

    report = export_factor_panel(str(core), str(out), mirror_vintages=False)
    assert report["vintages"] == 0

    panel = sqlite3.connect(out)
    tables = {r[0] for r in panel.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    panel.close()
    assert "mm_metric_vintages" not in tables


def test_export_without_source_vintages_keeps_table_absent(tmp_path):
    core = tmp_path / "core.db"
    out = tmp_path / "panel.db"
    _make_core_db(core)

    assert export_factor_panel(str(core), str(out))["vintages"] == 0
    panel = sqlite3.connect(out)
    tables = {r[0] for r in panel.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    panel.close()
    assert "mm_metric_vintages" not in tables
