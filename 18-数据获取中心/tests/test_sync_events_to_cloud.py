"""本地事件 → 云端同步的失败门禁测试。"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_events_to_cloud.py"
_SPEC = importlib.util.spec_from_file_location("sync_events_to_cloud", _SCRIPT)
assert _SPEC and _SPEC.loader
sync = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sync)


@pytest.fixture
def isolated_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    events = tmp_path / "events.jsonl"
    bodies = tmp_path / "bodies.jsonl"
    events.write_text('{"event_id": "e1"}\n', encoding="utf-8")
    bodies.write_text('{"id": "b1"}\n', encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "cleanup_news_local.py").write_text("", encoding="utf-8")

    monkeypatch.setattr(sync, "PROJECT", tmp_path)
    monkeypatch.setattr(sync, "EVENTS_PATH", events)
    monkeypatch.setattr(sync, "BODIES_PATH", bodies)
    monkeypatch.setattr(sync, "collect", lambda: None)
    monkeypatch.setattr(sync, "push", lambda local, remote: None)
    monkeypatch.setattr(sync.time, "sleep", lambda _seconds: None)
    monkeypatch.setenv("EVENTS_SYNC_CLEANUP", "1")
    return sync


def _fake_run(remote_out: str, remote_err: str, calls: list[list[str]], remote_rc: int = 0):
    def run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[0] == "ssh":
            return subprocess.CompletedProcess(cmd, remote_rc, stdout=remote_out, stderr=remote_err)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    return run


def test_missing_merge_marker_fails_and_skips_cleanup(isolated_sync, monkeypatch, capsys):
    calls: list[list[str]] = []
    stderr = "UnicodeDecodeError: unexpected end of data\n"
    monkeypatch.setattr(
        sync.subprocess,
        "run",
        _fake_run("GEN_SKIPPED_NO_NEW\n", stderr, calls),
    )

    rc = sync.main()

    assert rc == 1
    assert not any(any("cleanup_news_local.py" in str(part) for part in cmd) for cmd in calls)
    output = capsys.readouterr().out
    assert "MERGED_EVENTS" in output
    assert "UnicodeDecodeError" in output


def test_valid_zero_new_merge_runs_cleanup(isolated_sync, monkeypatch):
    calls: list[list[str]] = []
    out = "MERGED_EVENTS=0 SKIPPED=10 BODIES_ADDED=0 BODIES_SKIPPED=10\nGEN_SKIPPED_NO_NEW\n"
    monkeypatch.setattr(sync.subprocess, "run", _fake_run(out, "", calls))

    rc = sync.main()

    assert rc == 0
    assert any(any("cleanup_news_local.py" in str(part) for part in cmd) for cmd in calls)


def test_cleanup_temp_file_error_after_merge_is_not_fatal(isolated_sync, monkeypatch):
    calls: list[list[str]] = []
    out = "MERGED_EVENTS=0 SKIPPED=10 BODIES_ADDED=0 BODIES_SKIPPED=10\nGEN_SKIPPED_NO_NEW\n"
    err = "rm: cannot remove '/tmp/events_sync.jsonl': Operation not permitted\n"
    monkeypatch.setattr(sync.subprocess, "run", _fake_run(out, err, calls, remote_rc=1))

    rc = sync.main()

    assert rc == 0
    assert any(any("cleanup_news_local.py" in str(part) for part in cmd) for cmd in calls)
