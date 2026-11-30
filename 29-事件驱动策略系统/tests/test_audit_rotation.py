"""audit_rotation 单元测试（REVIEW P2-2：审计按周归档、保留 180 天）。

口径：
    * 当前周条目留在主文件；
    * 早于本周但未超期 → 按 ISO 周归档到 `<stem>_archive/<year>-W<week>.jsonl`；
    * 超过保留天数 → 丢弃；
    * 无法解析时间的行不丢（FAIL-OPEN）；重复执行幂等。

本文件为 RED 阶段：模块不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001

import json
from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.audit_rotation as m

    return m


def _write(path, entries):
    path.write_text(
        "\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries) + "\n",
        encoding="utf-8",
    )


def _entry(days_ago: float, audit_id: str) -> dict:
    return {
        "audit_id": audit_id,
        "updated_at": (NOW - timedelta(days=days_ago)).isoformat(),
    }


def test_current_week_stays_in_main_file(tmp_path):
    path = tmp_path / "event_gate_audit.jsonl"
    _write(path, [_entry(0, "EG-today")])
    result = _mod().rotate_audit(path, now=NOW)
    assert result["kept"] == 1
    assert result["archived"] == 0
    assert [json.loads(line)["audit_id"] for line in path.read_text().splitlines()] == ["EG-today"]


def test_previous_week_is_archived(tmp_path):
    path = tmp_path / "event_gate_audit.jsonl"
    _write(path, [_entry(10, "EG-old"), _entry(0, "EG-today")])
    result = _mod().rotate_audit(path, now=NOW)
    assert result["archived"] == 1
    assert result["kept"] == 1
    archives = list((tmp_path / "event_gate_audit_archive").glob("*.jsonl"))
    assert len(archives) == 1
    archived = [json.loads(line)["audit_id"] for line in archives[0].read_text().splitlines()]
    assert archived == ["EG-old"]
    remaining = [json.loads(line)["audit_id"] for line in path.read_text().splitlines()]
    assert remaining == ["EG-today"]


def test_entries_older_than_retention_are_dropped(tmp_path):
    path = tmp_path / "event_gate_audit.jsonl"
    _write(path, [_entry(200, "EG-expired"), _entry(0, "EG-today")])
    result = _mod().rotate_audit(path, now=NOW, retain_days=180)
    assert result["dropped"] == 1
    assert result["archived"] == 0
    assert "EG-expired" not in path.read_text()


def test_malformed_lines_are_kept(tmp_path):
    path = tmp_path / "event_gate_audit.jsonl"
    path.write_text('{"audit_id": "ok", "updated_at": "%s"}\nnot-json\n' % NOW.isoformat())
    result = _mod().rotate_audit(path, now=NOW)
    assert result["kept"] == 2
    assert "not-json" in path.read_text()


def test_rotation_is_idempotent(tmp_path):
    path = tmp_path / "event_gate_audit.jsonl"
    _write(path, [_entry(10, "EG-old"), _entry(0, "EG-today")])
    first = _mod().rotate_audit(path, now=NOW)
    second = _mod().rotate_audit(path, now=NOW)
    assert first["archived"] == 1
    assert second["archived"] == 0
    assert second["kept"] == 1


def test_missing_file_returns_zeros(tmp_path):
    result = _mod().rotate_audit(tmp_path / "missing.jsonl", now=NOW)
    assert result == {"kept": 0, "archived": 0, "dropped": 0, "archive_files": []}
