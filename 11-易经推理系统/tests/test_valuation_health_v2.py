# -*- coding: utf-8 -*-
"""P0-02 / P0-08：健康门禁与 valuation_v2 影子字段测试。"""

import json

from force_vector.bdsm_snapshot_writer import neutral_snapshot, write_snapshot
from force_vector.valuation.health import evaluate_snapshot_health

_FIXED_NOW = "2026-12-13T00:00:00+00:00"


def _coin(pct=50.0, e8=0.0, available=True):
    return {
        "available": available,
        "valuation_percentile": pct,
        "e8_cross_sector_valuation": e8,
    }


def test_neutral_snapshot_is_degraded_and_has_v2_fields():
    snapshot = neutral_snapshot("test")
    health = snapshot["valuation_health"]
    assert health["neutral_all"] is True
    assert health["status"] == "degraded"
    assert health["coverage_ratio"] == 0.0

    for entry in snapshot["coins"].values():
        assert entry["valuation_percentile"] == 50.0
        v2 = entry["valuation_v2"]
        assert v2["schema"] == "valuation_v2.snapshot.v1"
        assert v2["status"] == "disabled"
        assert v2["fundamental_valuation_percentile"] == 50.0
        assert v2["technical_extension_percentile"] == 50.0


def test_health_ok_when_coverage_and_waterline_present():
    snapshot = {
        "generated_at": "2026-12-13T00:00:00+00:00",
        "coins": {
            "A": _coin(20.0, 0.2),
            "B": _coin(80.0, 0.0),
            "C": _coin(35.0, 0.1),
        },
        "sector_valuation_summary": {"waterlines": [{"sector": "DEX"}]},
    }
    health = evaluate_snapshot_health(snapshot, now=_FIXED_NOW)
    assert health["coverage_ratio"] == 1.0
    assert health["neutral_all"] is False
    assert health["status"] == "ok"


def test_health_insufficient_when_coverage_low():
    snapshot = {
        "generated_at": "2026-12-13T00:00:00+00:00",
        "coins": {
            "A": _coin(20.0, 0.2),
            "B": _coin(50.0),
            "C": _coin(50.0),
            "D": _coin(50.0),
        },
        "sector_valuation_summary": {"waterlines": [{"sector": "DEX"}]},
    }
    health = evaluate_snapshot_health(snapshot, now=_FIXED_NOW)
    assert health["coverage_ratio"] == 0.25
    assert health["status"] == "insufficient"


def test_write_snapshot_dry_run_keeps_legacy_field_and_adds_v2(tmp_path):
    path = write_snapshot(
        out_dir=str(tmp_path),
        dry_run_read_coin_data_from_db=False,
        target_date="2026-12-13",
    )
    snapshot = json.loads(open(path, encoding="utf-8").read())
    assert snapshot["valuation_health"]["neutral_all"] is True
    for entry in snapshot["coins"].values():
        assert entry["valuation_percentile"] == 50.0
        assert "valuation_v2" in entry


def test_v2_switch_marks_shadow_but_does_not_change_legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_VALUATION_V2", "1")
    path = write_snapshot(
        out_dir=str(tmp_path),
        dry_run_read_coin_data_from_db=False,
        target_date="2026-12-13",
    )
    snapshot = json.loads(open(path, encoding="utf-8").read())
    for entry in snapshot["coins"].values():
        assert entry["valuation_percentile"] == 50.0
        assert entry["valuation_v2"]["status"] == "shadow"
