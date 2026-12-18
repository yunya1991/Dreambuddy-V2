from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "watchdog.py"
_SPEC = importlib.util.spec_from_file_location("watchdog_autostart_under_test", _SCRIPT)
assert _SPEC and _SPEC.loader
watchdog = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(watchdog)

UNIT = "dreambuddy-exit23"


def _props(state: str, changed: float) -> dict:
    return {"ActiveState": state, "StateChangeTimestamp": f"@{changed}"}


def _prepare(monkeypatch, tmp_path):
    monkeypatch.delenv(watchdog.AUTOSTART_DISABLE_ENV, raising=False)
    monkeypatch.setattr(watchdog, "AUTOSTART_SKIP_FILE", tmp_path / "no-skip-file")
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(watchdog.subprocess, "run", fake_run)
    return calls


def test_autostart_starts_unit_down_over_threshold(monkeypatch, tmp_path):
    calls = _prepare(monkeypatch, tmp_path)
    now = 1_000_000.0
    monkeypatch.setattr(watchdog, "_unit_props", lambda _u: _props("inactive", now - 700))
    monkeypatch.setattr(watchdog, "_active", lambda _u: True)

    item = watchdog.autostart(UNIT, now=now)

    assert item is not None
    assert item["key"] == f"autostart:{UNIT}"
    assert "已自动拉起" in item["text"]
    assert "11min" in item["text"]
    assert calls == [["sudo", "-n", "systemctl", "start", UNIT]]


def test_no_autostart_when_down_below_threshold(monkeypatch, tmp_path):
    calls = _prepare(monkeypatch, tmp_path)
    now = 1_000_000.0
    monkeypatch.setattr(watchdog, "_unit_props", lambda _u: _props("inactive", now - 300))
    monkeypatch.setattr(watchdog, "_active", lambda _u: False)

    assert watchdog.autostart(UNIT, now=now) is None
    assert calls == []


def test_no_autostart_when_unit_active(monkeypatch, tmp_path):
    calls = _prepare(monkeypatch, tmp_path)
    now = 1_000_000.0
    monkeypatch.setattr(watchdog, "_unit_props", lambda _u: _props("active", now - 86400))
    monkeypatch.setattr(watchdog, "_active", lambda _u: True)

    assert watchdog.autostart(UNIT, now=now) is None
    assert calls == []


def test_no_autostart_when_skip_file_present(monkeypatch, tmp_path):
    calls = _prepare(monkeypatch, tmp_path)
    skip = tmp_path / "skip"
    skip.write_text("maintenance")
    monkeypatch.setattr(watchdog, "AUTOSTART_SKIP_FILE", skip)
    now = 1_000_000.0
    monkeypatch.setattr(watchdog, "_unit_props", lambda _u: _props("inactive", now - 3600))
    monkeypatch.setattr(watchdog, "_active", lambda _u: False)

    assert watchdog.autostart(UNIT, now=now) is None
    assert calls == []


def test_no_autostart_when_disabled_by_env(monkeypatch, tmp_path):
    calls = _prepare(monkeypatch, tmp_path)
    monkeypatch.setenv(watchdog.AUTOSTART_DISABLE_ENV, "off")
    now = 1_000_000.0
    monkeypatch.setattr(watchdog, "_unit_props", lambda _u: _props("failed", now - 3600))
    monkeypatch.setattr(watchdog, "_active", lambda _u: False)

    assert watchdog.autostart(UNIT, now=now) is None
    assert calls == []


def test_autostart_reports_failure_when_start_fails(monkeypatch, tmp_path):
    calls: list[list[str]] = []

    def failing_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return SimpleNamespace(returncode=1, stdout="", stderr="Job failed: unit is masked")

    monkeypatch.delenv(watchdog.AUTOSTART_DISABLE_ENV, raising=False)
    monkeypatch.setattr(watchdog, "AUTOSTART_SKIP_FILE", tmp_path / "no-skip-file")
    monkeypatch.setattr(watchdog.subprocess, "run", failing_run)
    now = 1_000_000.0
    monkeypatch.setattr(watchdog, "_unit_props", lambda _u: _props("failed", now - 1200))
    monkeypatch.setattr(watchdog, "_active", lambda _u: False)

    item = watchdog.autostart(UNIT, now=now)

    assert item is not None
    assert "自动拉起失败" in item["text"]
    assert "masked" in item["text"]
    assert calls == [["sudo", "-n", "systemctl", "start", UNIT]]


def test_main_notifies_autostart_before_check(monkeypatch, tmp_path):
    notifications: list[tuple[str, str]] = []
    monkeypatch.setattr(watchdog, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(
        watchdog,
        "autostart_units",
        lambda now=None: [
            {"key": f"autostart:{UNIT}", "level": "P1", "text": "**已自动拉起**: test"}
        ],
    )
    monkeypatch.setattr(watchdog, "check", lambda: [])
    monkeypatch.setattr(
        watchdog, "_notify", lambda text, level="P1": notifications.append((text, level)) or True
    )

    assert watchdog.main() == 0
    assert notifications == [("**已自动拉起**: test", "P1")]
