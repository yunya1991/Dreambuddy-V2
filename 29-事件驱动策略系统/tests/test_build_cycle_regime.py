"""M2 regime 构建脚本：只读临时 DAL，落日频/矩阵并幂等回填案例。"""

from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from event_driven import event_case_store as store
from event_driven.cycle_regime import QUADRANTS


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "build_cycle_regime.py"
    spec = importlib.util.spec_from_file_location("build_cycle_regime", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_build_regime_script_is_idempotent_and_backfills_cases(tmp_path):
    db = tmp_path / "dal.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE mm_metrics (sub_category TEXT, metric_name TEXT, timestamp INTEGER, metric_value REAL)"
    )
    year, month = 2010, 1
    for i in range(130):
        ts = int(datetime(year, month, 1, tzinfo=timezone.utc).timestamp())
        for name, offset in (("INDPRO", 0.0), ("CPIAUCSL", 3.0)):
            conn.execute(
                "INSERT INTO mm_metrics VALUES (?, 'value', ?, ?)",
                (name, ts, 100.0 + (i % 9) + offset),
            )
        month += 1
        if month == 13:
            year, month = year + 1, 1
    conn.commit()
    conn.close()

    release = "2019-01-16T13:30:00+00:00"
    case = store.new_case(
        event_type="cpi",
        release_at=release,
        bucket="us_index",
        features={},
        as_of="2019-01-17T00:00:00+00:00",
        features_as_of="2019-01-15",
        degraded=["regime_pending_m2"],
    )
    cases_path = tmp_path / "event_cases.jsonl"
    store.write_cases(cases_path, [case])
    regime_path = tmp_path / "cycle_regime.jsonl"
    summary_path = tmp_path / "cycle_regime_summary.json"
    script = _load_script()
    kwargs = {
        "db_path": db,
        "cases_path": cases_path,
        "regime_path": regime_path,
        "summary_path": summary_path,
        "start": "2019-01-15",
        "as_of": datetime(2019, 1, 17, tzinfo=timezone.utc),
    }
    first = script.build(**kwargs)
    hashes = (_sha(cases_path), _sha(regime_path), _sha(summary_path))
    second = script.build(**kwargs)
    assert first["future_violations"] == []
    assert first["daily_rows"] == 3
    assert set(first["regime_counts"]) <= set(QUADRANTS) | {"unknown"}
    assert hashes == (_sha(cases_path), _sha(regime_path), _sha(summary_path))
    assert second["cases_backfilled"] == 1
    loaded = store.load_cases(cases_path)[0]
    assert loaded["regime"]["quadrant"] in QUADRANTS
    assert "regime_pending_m2" not in loaded["meta"]["degraded"]
