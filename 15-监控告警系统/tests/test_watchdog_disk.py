from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "watchdog.py"
_SPEC = importlib.util.spec_from_file_location("watchdog_under_test", _SCRIPT)
assert _SPEC and _SPEC.loader
watchdog = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(watchdog)


def test_disk_backup_headroom_alert_when_free_below_120_percent_db(monkeypatch, tmp_path):
    db = tmp_path / "dreambuddy_core.db"
    db.write_bytes(b"x" * 100)
    monkeypatch.setattr(watchdog, "DAL_DB", db)
    monkeypatch.setattr(
        watchdog.shutil, "disk_usage", lambda _path: SimpleNamespace(total=1000, used=800, free=119)
    )
    monkeypatch.setattr(watchdog, "_active", lambda _unit: False)
    monkeypatch.setattr(watchdog, "_age", lambda _path: 0)
    monkeypatch.setattr(watchdog, "_json_age", lambda _path, _field: 0)

    problems = watchdog.check()

    disk = [p for p in problems if p["key"] == "disk_backup_headroom"]
    assert len(disk) == 1
    assert disk[0]["level"] == "P1"
    assert "1.2" in disk[0]["text"] or "120%" in disk[0]["text"]


def test_no_headroom_alert_when_enough_space(monkeypatch, tmp_path):
    db = tmp_path / "dreambuddy_core.db"
    db.write_bytes(b"x" * 100)
    monkeypatch.setattr(watchdog, "DAL_DB", db)
    monkeypatch.setattr(
        watchdog.shutil, "disk_usage", lambda _path: SimpleNamespace(total=1000, used=500, free=121)
    )
    monkeypatch.setattr(watchdog, "_active", lambda _unit: False)
    monkeypatch.setattr(watchdog, "_age", lambda _path: 0)
    monkeypatch.setattr(watchdog, "_json_age", lambda _path, _field: 0)

    problems = watchdog.check()

    assert not [p for p in problems if p["key"] == "disk_backup_headroom"]
