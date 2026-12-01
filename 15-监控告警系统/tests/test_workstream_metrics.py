"""workstream_metrics：推进工作量三组探针（交付台账 / 债务滞后 / 知识回灌）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from exporter.business_metrics_exporter import Collector  # noqa: E402


def _cfg(tmp_path: Path) -> Path:
    path = tmp_path / "monitoring.yaml"
    path.write_text(
        json.dumps(
            {
                "workstream": {
                    "repair_ledger": "ledger.jsonl",
                    "debt_index": "DEBT_INDEX.md",
                    "wiki_lint_dir": "wiki/lint-reports",
                    "cognitive_db": "memory.db",
                }
            }
        ),
        encoding="utf-8",
    )
    return path


def _collect(tmp_path: Path) -> str:
    return "\n".join(
        Collector(tmp_path, _cfg(tmp_path), BASE / "config/domains.yaml").workstream_metrics()
    )


def _value(text: str, name: str, **labels: str) -> float:
    prefix = f"dreambuddy_{name}"
    for line in text.splitlines():
        if not line.startswith(prefix):
            continue
        if all(f'{k}="{v}"' in line for k, v in labels.items()):
            return float(line.split()[1])
    raise AssertionError(f"未找到指标 {name} labels={labels}\n{text}")


def test_ledger_states_and_settle_ratio(tmp_path: Path) -> None:
    rows = [
        {"task_id": "fix-20261127-001", "state": "settled"},
        {"task_id": "opt-20261127-002", "state": "settled"},
        {"task_id": "opt-20261127-003", "state": "abandoned"},
        {"task_id": "fix-20261127-004", "state": "fixed"},
    ]
    (tmp_path / "ledger.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )

    text = _collect(tmp_path)

    assert _value(text, "workstream_ledger_present", kind="repair") == 1.0
    assert _value(text, "workstream_ledger_state_total", kind="repair", state="settled") == 2
    assert _value(text, "workstream_ledger_state_total", kind="repair", state="fixed") == 1
    assert abs(_value(text, "workstream_repair_settle_ratio", kind="repair") - 2 / 3) < 1e-4


def test_debt_index_lag_days(tmp_path: Path) -> None:
    stamp = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%d")
    (tmp_path / "DEBT_INDEX.md").write_text(
        f"# DreamBuddy-V2 技术债务管理手册\n\n> **版本**: v2.5 | **更新日期**: {stamp}\n",
        encoding="utf-8",
    )

    text = _collect(tmp_path)

    lag = _value(text, "workstream_debt_index_lag_days", kind="debt")
    assert 10 < lag < 12, f"日期戳为 10 天前的零点，滞后应 10~11 天，实际 {lag}"


def test_wiki_lint_uses_latest_report(tmp_path: Path) -> None:
    lint = tmp_path / "wiki/lint-reports"
    lint.mkdir(parents=True)
    old = {
        "total_pages": 3,
        "health_score": 50,
        "orphan_count": 3,
        "stale_count": 2,
        "broken_link_count": 1,
    }
    new = {
        "total_pages": 22,
        "health_score": 86,
        "orphan_count": 7,
        "stale_count": 0,
        "broken_link_count": 0,
    }
    (lint / "20260101T000000Z.json").write_text(json.dumps(old), encoding="utf-8")
    (lint / "20261127T134444Z.json").write_text(json.dumps(new), encoding="utf-8")

    text = _collect(tmp_path)

    assert _value(text, "workstream_wiki_report_present") == 1.0
    assert _value(text, "workstream_wiki_health_score") == 86
    assert _value(text, "workstream_wiki_orphan_total") == 7
    assert _value(text, "workstream_wiki_pages_total") == 22


def test_missing_sources_degrade_to_zero(tmp_path: Path) -> None:
    text = _collect(tmp_path)

    assert _value(text, "workstream_ledger_present", kind="repair") == 0.0
    assert _value(text, "workstream_repair_settle_ratio", kind="repair") == 0.0
    assert _value(text, "workstream_wiki_report_present") == 0.0
    assert _value(text, "workstream_cognitive_db_present") == 0.0
