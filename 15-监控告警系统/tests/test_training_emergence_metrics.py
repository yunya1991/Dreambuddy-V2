"""training_chain_metrics：48 涌现指标流新鲜度（停更必须可见）。"""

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
    cfg.write_text("{}", encoding="utf-8")
    return "\n".join(
        Collector(tmp_path, cfg, BASE / "config/domains.yaml").training_chain_metrics()
    )


def _value(text: str, name: str) -> float:
    prefix = f"dreambuddy_{name}"
    for line in text.splitlines():
        if line.startswith(prefix):
            return float(line.split()[1])
    raise AssertionError(f"未找到指标 {name}\n{text}")


def test_emergence_metrics_age_and_scale(tmp_path: Path) -> None:
    metrics = tmp_path / "48-涌现架构/metrics"
    metrics.mkdir(parents=True)
    stamp = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
    row = {
        "ts": stamp,
        "e5_capability_scale_curve": {"trajectories": 85109, "cases": 28205, "trades": 66},
    }
    (metrics / "emergence_metrics.jsonl").write_text(
        json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    text = _collect(tmp_path)

    age = _value(text, "emergence_metrics_age_seconds")
    assert 60 < age < 300, f"应约 120s，实际 {age}"
    assert _value(text, "emergence_trajectories_total") == 85109
    assert _value(text, "emergence_cases_total") == 28205


def test_emergence_metrics_missing_is_minus_one(tmp_path: Path) -> None:
    text = _collect(tmp_path)

    assert _value(text, "emergence_metrics_age_seconds") == -1
    assert _value(text, "emergence_trajectories_total") == 0
