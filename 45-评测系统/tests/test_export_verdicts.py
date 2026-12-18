"""export_verdicts：45 判定快照导出（幂等、无副作用）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))

import export_verdicts  # noqa: E402


class FakeRepo:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def list_requests(self, limit: int = 100) -> list[dict]:  # noqa: ARG002
        return self._rows


def _rows() -> list[dict]:
    now = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
    return [
        {"eval_id": "e-1", "status": "decided", "verdict": "PASS", "decided_at": now},
        {"eval_id": "e-2", "status": "decided", "verdict": "BLOCK", "decided_at": now},
        {"eval_id": "e-3", "status": "queued", "verdict": None, "decided_at": None},
    ]


def test_export_writes_snapshot_and_summary(tmp_path: Path) -> None:
    out = tmp_path / "runtime/verdicts.jsonl"

    summary = export_verdicts.export_verdicts(FakeRepo(_rows()), out=out, limit=10)

    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3
    first = json.loads(lines[0])
    assert first["eval_id"] == "e-1"
    assert first["decided_at"].endswith("Z"), "datetime 必须序列化为 UTC Z"
    assert summary["total"] == 3
    assert summary["by_verdict"] == {"PASS": 1, "BLOCK": 1, "pending": 1}


def test_export_is_idempotent(tmp_path: Path) -> None:
    out = tmp_path / "runtime/verdicts.jsonl"

    export_verdicts.export_verdicts(FakeRepo(_rows()), out=out)
    export_verdicts.export_verdicts(FakeRepo(_rows()), out=out)

    assert len(out.read_text(encoding="utf-8").strip().splitlines()) == 3
    assert not list(tmp_path.glob("*.tmp")), "临时文件必须被原子替换清掉"
