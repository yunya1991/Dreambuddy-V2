"""test_auto_switch.py — 事件源自动切换判定与写盘（P2+P3）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from tools import event_source_auto_switch as auto_switch

_NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
_SYMBOLS = [f"S{i}" for i in range(12)]


def _records(days: int = 20, **overrides) -> list[dict]:
    records: list[dict] = []
    offset = 0
    while len(records) < days:
        stamp = _NOW - timedelta(days=offset)
        offset += 1
        if stamp.weekday() >= 5:
            continue
        record = {
            "ts": stamp.isoformat(),
            "weight_11ea_total": 1.0,
            "weight_29_covered": 0.95,
            "direction_agree_count": 10,
            "direction_overlap_count": 10,
            "presence_overlap_count": 10,
            "presence_11ea_count": 10,
            "symbols_11ea": _SYMBOLS,
            "symbols_29": _SYMBOLS,
            "schema": {
                "samples": 5,
                "admitted": 5,
                "would_reverse": 0,
                "direction_mismatch": 0,
            },
        }
        record.update(overrides)
        records.append(record)
    return records


def test_eligible_when_all_thresholds_met():
    result = auto_switch.evaluate(_records(), now=_NOW)
    assert result["eligible"] is True
    assert result["trading_days"] == 20
    assert result["coverage"] >= 0.90
    assert result["direction"] == 1.0
    assert result["symbol_count"] >= 10
    assert result["p1"]["admission_rate"] >= 0.99


def test_insufficient_trading_days_blocks_switch():
    result = auto_switch.evaluate(_records(days=5), now=_NOW)
    assert result["gates"]["trading_days"] is False
    assert result["eligible"] is False


def test_no_overlap_blocks_direction_gate():
    result = auto_switch.evaluate(
        _records(direction_agree_count=0, direction_overlap_count=0), now=_NOW
    )
    assert result["direction"] is None
    assert result["gates"]["direction"] is False


def test_schema_regressions_block_switch():
    result = auto_switch.evaluate(
        _records(schema={"samples": 5, "admitted": 4, "would_reverse": 1, "direction_mismatch": 0}),
        now=_NOW,
    )
    assert result["gates"]["admission"] is False
    assert result["gates"]["would_reverse"] is False
    assert result["eligible"] is False


def test_decide_actions():
    eligible = auto_switch.decide(_records(), now=_NOW, mode="legacy")
    assert eligible["action"] == "switch"

    already = auto_switch.decide(_records(), now=_NOW, mode="event29")
    assert already["action"] == "no_op"

    regressed = auto_switch.decide(_records(days=3), now=_NOW, mode="event29")
    assert regressed["action"] == "hold"
    assert regressed["would_rollback"] is True


def _write_records(path, records) -> None:
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def test_main_switches_and_writes_audit(tmp_path):
    compare = tmp_path / "compare.jsonl"
    switch = tmp_path / "switch.json"
    audit = tmp_path / "audit.jsonl"
    status = tmp_path / "status.json"
    _write_records(compare, _records())

    rc = auto_switch.main(
        [
            "--compare-path",
            str(compare),
            "--switch-path",
            str(switch),
            "--audit-path",
            str(audit),
            "--status-path",
            str(status),
            "--now",
            _NOW.isoformat(),
        ]
    )
    assert rc == 0
    payload = json.loads(switch.read_text(encoding="utf-8"))
    assert payload["mode"] == "event29"
    assert payload["reason"] == "p0_p1_thresholds_met"
    assert audit.exists()
    status_payload = json.loads(status.read_text(encoding="utf-8"))
    assert status_payload["eligible"] is True
    assert status_payload["action"] == "switch"
    assert status_payload["current_mode"] == "legacy"


def test_main_dry_run_does_not_write(tmp_path):
    compare = tmp_path / "compare.jsonl"
    switch = tmp_path / "switch.json"
    status = tmp_path / "status.json"
    _write_records(compare, _records())
    rc = auto_switch.main(
        [
            "--compare-path",
            str(compare),
            "--switch-path",
            str(switch),
            "--audit-path",
            str(tmp_path / "audit.jsonl"),
            "--status-path",
            str(status),
            "--now",
            _NOW.isoformat(),
            "--dry-run",
        ]
    )
    assert rc == 0
    assert not switch.exists()
    assert not status.exists()


def test_main_rollback_writes_legacy(tmp_path):
    switch = tmp_path / "switch.json"
    status = tmp_path / "status.json"
    switch.write_text(json.dumps({"mode": "event29"}), encoding="utf-8")
    rc = auto_switch.main(
        [
            "--compare-path",
            str(tmp_path / "missing.jsonl"),
            "--switch-path",
            str(switch),
            "--audit-path",
            str(tmp_path / "audit.jsonl"),
            "--status-path",
            str(status),
            "--rollback",
        ]
    )
    assert rc == 0
    assert json.loads(switch.read_text(encoding="utf-8"))["mode"] == "legacy"
    assert json.loads(status.read_text(encoding="utf-8"))["action"] == "rolled_back"
