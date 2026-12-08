"""P2 #1：backfill_event_results 从 mm_metrics 注入 consensus / pm_implied_bps。

口径（2026-12-09 用户确认）：
  * consensus 仅取与 actual 同量纲的 forexfactory forecast（cpi→yy, nfp→千）；
  * surprise = actual - consensus（量纲一致时才计算）；
  * FOMC 无 forecast，pm_implied_bps 来自 fedwatch = (hike_prob - cut_prob)*25；
  * 缺数据保持 None / missing，不伪造。
"""

from __future__ import annotations

import importlib.util
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
UTC = timezone.utc


def _load(name: str):
    path = BASE_DIR / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bfr = _load("backfill_event_results")


def _ts(iso: str) -> int:
    return int(datetime.fromisoformat(iso).replace(tzinfo=UTC).timestamp())


def _db(tmp_path, rows):
    db = tmp_path / "m.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, metric_value REAL, timestamp INTEGER)"
    )
    conn.executemany(
        "INSERT INTO mm_metrics (source,sub_category,metric_name,metric_value,timestamp) VALUES (?,?,?,?,?)",
        rows,
    )
    conn.commit()
    conn.close()
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def _event(event_type, release_iso):
    return {
        "event_id": f"e-{event_type}",
        "event_type": event_type,
        "release_at": datetime.fromisoformat(release_iso).replace(tzinfo=UTC),
        "title": "",
    }


def test_enrich_cpi_consensus_and_surprise(tmp_path):
    conn = _db(
        tmp_path,
        [
            (
                "forexfactory",
                "us_macro_calendar",
                "us_cpi_yy_forecast",
                3.7,
                _ts("2026-05-12T15:00:00+00:00"),
            )
        ],
    )
    consensus, surprise, missing, pm, status = bfr.enrich_macro_fields(
        conn, "cpi", datetime(2026, 5, 12, 13, 30, tzinfo=UTC), actual=3.81
    )
    assert consensus == pytest.approx(3.7)
    assert surprise == pytest.approx(0.11, abs=1e-6)
    assert missing is False
    assert pm is None
    conn.close()


def test_enrich_nfp_consensus_unit_aligned(tmp_path):
    conn = _db(
        tmp_path,
        [
            (
                "forexfactory",
                "us_macro_calendar",
                "us_nfp_forecast",
                65.0,
                _ts("2026-05-08T15:00:00+00:00"),
            )
        ],
    )
    consensus, surprise, missing, _, _ = bfr.enrich_macro_fields(
        conn, "nfp", datetime(2026, 5, 8, 12, 30, tzinfo=UTC), actual=148.0
    )
    assert consensus == pytest.approx(65.0)
    assert surprise == pytest.approx(83.0)
    assert missing is False
    conn.close()


def test_enrich_missing_consensus_stays_missing(tmp_path):
    conn = _db(tmp_path, [])
    consensus, surprise, missing, _, _ = bfr.enrich_macro_fields(
        conn, "cpi", datetime(2026, 5, 12, 13, 30, tzinfo=UTC), actual=3.81
    )
    assert consensus is None
    assert surprise is None
    assert missing is True
    conn.close()


def test_enrich_fomc_pm_implied_bps_from_fedwatch(tmp_path):
    conn = _db(
        tmp_path,
        [
            ("cme", "fedwatch", "hike_prob", 0.96, _ts("2026-12-05T19:57:00+00:00")),
            ("cme", "fedwatch", "cut_prob", 0.01, _ts("2026-12-05T19:57:00+00:00")),
            ("cme", "fedwatch", "hold_prob", 0.03, _ts("2026-12-05T19:57:00+00:00")),
            ("cme", "fedwatch", "effr", 4.33, _ts("2026-12-05T19:57:00+00:00")),
        ],
    )
    consensus, surprise, missing, pm, status = bfr.enrich_macro_fields(
        conn, "fomc", datetime(2026, 12, 9, 19, tzinfo=UTC), actual=4.5
    )
    assert consensus is None  # FOMC 无 forecast
    assert missing is True
    assert pm == pytest.approx(23.75)  # (0.96-0.01)*25
    assert status == "pm_ok"
    conn.close()


def test_enrich_fomc_without_fedwatch_pm_missing(tmp_path):
    conn = _db(tmp_path, [])
    _, _, _, pm, status = bfr.enrich_macro_fields(
        conn, "fomc", datetime(2015, 1, 28, tzinfo=UTC), actual=0.25
    )
    assert pm is None
    assert status == "pm_missing"
    conn.close()


def test_build_record_accepts_enriched_fields(tmp_path):
    record = bfr.build_record(
        _event("cpi", "2026-05-12T13:30:00+00:00"),
        actual=3.81,
        unit="pct_yoy",
        source="fred",
        consensus=3.7,
    )
    assert record["consensus"] == pytest.approx(3.7)
    assert record["surprise"] == pytest.approx(0.11, abs=1e-6)
    assert record["consensus_missing"] is False


def test_build_record_without_consensus_missing_true():
    record = bfr.build_record(
        _event("cpi", "2026-05-12T13:30:00+00:00"),
        actual=3.81,
        unit="pct_yoy",
        source="fred",
    )
    assert record["consensus"] is None
    assert record["surprise"] is None
    assert record["consensus_missing"] is True
