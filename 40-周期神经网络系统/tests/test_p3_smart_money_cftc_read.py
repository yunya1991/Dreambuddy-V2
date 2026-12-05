"""P4 收敛：40 只读 18 域 cftc_cot，不再双写 CFTC。"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_records_db(path: Path, rows: list[dict]) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE records ("
        "dedupe_key TEXT PRIMARY KEY, source TEXT, category TEXT, "
        "sub_category TEXT, timestamp TEXT, metrics TEXT)"
    )
    for i, row in enumerate(rows):
        conn.execute(
            "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?)",
            (
                f"k{i}",
                row["source"],
                "position",
                "BTC_FUTURES_CME",
                row["ts"],
                json.dumps(row["metrics"]),
            ),
        )
    conn.commit()
    conn.close()


def test_query_latest_cftc_prefers_newest_metrics_date(tmp_path, monkeypatch):
    db_access = _load("db_access")
    db = tmp_path / "dc.db"
    _make_records_db(
        db,
        [
            {"source": "cftc", "ts": "2026-11-20", "metrics": {"date": "2026-11-20", "v": 1}},
            {"source": "cftc_cot", "ts": "2026-12-05", "metrics": {"date": "2026-12-01", "v": 2}},
        ],
    )
    monkeypatch.setenv("DATA_CENTER_BACKEND", "sqlite")
    monkeypatch.setattr(db_access, "SQLITE_DB", str(db))

    assert db_access.query_latest_cftc_metrics()["v"] == 2


def test_query_latest_cftc_backfills_missing_date_from_timestamp(tmp_path, monkeypatch):
    db_access = _load("db_access")
    db = tmp_path / "dc.db"
    _make_records_db(
        db,
        [
            {
                "source": "cftc_cot",
                "ts": "2026-12-05T07:00:00Z",
                "metrics": {"noncomm_net": 2956},
            }
        ],
    )
    monkeypatch.setenv("DATA_CENTER_BACKEND", "sqlite")
    monkeypatch.setattr(db_access, "SQLITE_DB", str(db))

    assert db_access.query_latest_cftc_metrics()["date"] == "2026-12-05"


def test_fetch_cftc_btc_reads_canonical_without_network(monkeypatch):
    p3 = _load("p3_smart_money")
    canonical = {"noncomm_net": 123, "open_interest": 456, "date": "2026-12-01"}

    monkeypatch.setattr(
        p3.db_access, "query_latest_cftc_metrics", lambda _sub="BTC_FUTURES_CME": canonical
    )

    def _boom(*_args, **_kwargs):
        raise AssertionError("18 域有数据时不应直采 CFTC")

    monkeypatch.setattr(p3, "http_json", _boom)

    metrics, inserted, total = p3.fetch_cftc_btc(None)

    assert metrics == canonical
    assert inserted == 0  # 不再双写
    assert total == 1


def test_fetch_cftc_btc_fallback_is_read_only(monkeypatch):
    p3 = _load("p3_smart_money")
    monkeypatch.setattr(p3.db_access, "query_latest_cftc_metrics", lambda _sub=None: None)
    monkeypatch.setattr(
        p3,
        "http_json",
        lambda *_a, **_k: [
            {
                "market_and_exchange_names": "BITCOIN - CHICAGO MERCANTILE EXCHANGE",
                "contract_market_name": "BITCOIN",
                "report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000",
                "noncomm_positions_long_all": "100",
                "noncomm_positions_short_all": "40",
                "comm_positions_long_all": "30",
                "comm_positions_short_all": "70",
                "open_interest_all": "500",
            }
        ],
    )

    def _no_write(*_a, **_k):
        raise AssertionError("fallback 直采也不应写 records")

    monkeypatch.setattr(p3, "upsert_record", _no_write)

    metrics, inserted, total = p3.fetch_cftc_btc(None)

    assert metrics["noncomm_net"] == 60
    assert inserted == 0
    assert total == 1
