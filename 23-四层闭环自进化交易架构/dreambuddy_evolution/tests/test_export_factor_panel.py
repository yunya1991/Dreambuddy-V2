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
