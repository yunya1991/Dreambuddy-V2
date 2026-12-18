# -*- coding: utf-8 -*-
"""P0-03a 美林双跑对照测试（不新增 sys.path.insert）。"""

import importlib.util
import sqlite3
import sys
from pathlib import Path

_DOMAIN = Path(__file__).resolve().parents[1]
_SCRIPTS = _DOMAIN / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _dual():
    _load("p2_asset_rotation", _SCRIPTS / "p2_asset_rotation.py")
    return _load("merrill_dual_run", _SCRIPTS / "merrill_dual_run.py")


def test_compare_agrees_and_reports_diff():
    dual = _dual()
    r29 = {"ok": True, "quadrant": "reflation", "growth": "down", "inflation": "down"}
    r40 = {
        "ok": True,
        "quadrant": "reflation",
        "growth_yoy_pct": 1.0,
        "inflation_yoy_pct": 2.0,
    }
    result = dual.compare(r29, r40)
    assert result["agree"] is True
    assert result["diff"]["quadrant"] is None

    r40["quadrant"] = "stagflation"
    result = dual.compare(r29, r40)
    assert result["agree"] is False
    assert result["diff"]["quadrant"]["40"] == "stagflation"


def test_agreement_summary_requires_60_samples_and_recent_20_agreement(tmp_path):
    dual = _dual()
    reports = []
    for i in range(60):
        reports.append(
            {
                "as_of": f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}",
                "ok": True,
                "r29": {"ok": True, "quadrant": "reflation"},
                "r40": {"ok": True, "quadrant": "reflation" if i < 40 else "stagflation"},
            }
        )

    summary = dual.summarize_reports(reports)
    assert summary["common_samples"] == 60
    assert summary["overall_agreement"] == 0.6667
    assert summary["recent_20_agreement"] == 0.0
    assert summary["switch_review_eligible"] is False
    assert "recent_20_below_threshold" in summary["blockers"]

    assert dual.summarize_reports(reports[:1])["switch_review_eligible"] is False
    assert "insufficient_samples" in dual.summarize_reports(reports[:1])["blockers"]


def test_load_fred_dal(tmp_path):
    dual = _dual()
    db = tmp_path / "dal.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    conn.executemany(
        "INSERT INTO mm_metrics VALUES (?, ?, ?, ?, ?)",
        [
            ("fred", "INDPRO", "value", 100.0, 1_760_000_000),
            ("fred", "INDPRO", "value", 101.0, 1_762_000_000),
        ],
    )
    conn.commit()
    conn.close()
    series = dual.load_fred_dal("INDPRO", str(db))
    assert len(series) == 2
    assert list(series.values()) == [100.0, 101.0]
