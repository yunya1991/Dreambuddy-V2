"""training_chain_metrics：45 判定快照可观测（PASS/BLOCK/pending 可计数）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from exporter.business_metrics_exporter import Collector  # noqa: E402


def _collect(tmp_path: Path) -> str:
    cfg = tmp_path / "monitoring.yaml"
    cfg.write_text(json.dumps({"gates": {"verdicts": "runtime/verdicts.jsonl"}}), encoding="utf-8")
    return "\n".join(
        Collector(tmp_path, cfg, BASE / "config/domains.yaml").training_chain_metrics()
    )


def _value(text: str, name: str, **labels: str) -> float:
    prefix = f"dreambuddy_{name}"
    for line in text.splitlines():
        if line.startswith(prefix) and all(f'{k}="{v}"' in line for k, v in labels.items()):
            return float(line.split()[1])
    raise AssertionError(f"未找到指标 {name} labels={labels}\n{text}")


def test_gate_verdict_counts_and_age(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    now = datetime.now(timezone.utc)
    rows = [
        {"eval_id": "e-1", "verdict": "PASS", "decided_at": (now - timedelta(hours=1)).isoformat()},
        {
            "eval_id": "e-2",
            "verdict": "BLOCK",
            "decided_at": (now - timedelta(hours=2)).isoformat(),
        },
        {"eval_id": "e-3", "verdict": None, "decided_at": None},
    ]
    (runtime / "verdicts.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )

    text = _collect(tmp_path)

    assert _value(text, "gate_verdict_present") == 1.0
    assert _value(text, "gate_verdict_total", verdict="PASS") == 1
    assert _value(text, "gate_verdict_total", verdict="BLOCK") == 1
    assert _value(text, "gate_verdict_total", verdict="pending") == 1
    age = _value(text, "gate_verdict_age_seconds")
    assert 3500 < age < 3700, f"应约 1h，实际 {age}"


def test_gate_verdict_missing_is_minus_one(tmp_path: Path) -> None:
    text = _collect(tmp_path)

    assert _value(text, "gate_verdict_present") == 0.0
    assert _value(text, "gate_verdict_age_seconds") == -1.0
