"""39 newsflash_weights 契约测试（P1）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from event_driven.newsflash_weights import (  # noqa: E402
    attach_newsflash_weights,
    load_newsflash_weights,
)


def test_load_and_attach_by_record_id(tmp_path: Path):
    path = tmp_path / "newsflash_weights.jsonl"
    path.write_text(
        "\n".join(
            [
                json.dumps({"record_id": "r1", "weight": 0.6, "verify_status": "verified"}),
                json.dumps({"record_id": "r2", "weight": 0.1, "verify_status": "falsified"}),
            ]
        ),
        encoding="utf-8",
    )
    weights = load_newsflash_weights(path)
    events = [{"id": "r1"}, {"record_id": "r2"}, {"id": "missing"}]
    assert attach_newsflash_weights(events, weights) == 2
    assert events[0]["newsflash_weight"] == 0.6
    assert events[1]["verify_status"] == "falsified"
    assert "newsflash_weight" not in events[2]


def test_missing_file_returns_empty(tmp_path: Path):
    assert load_newsflash_weights(tmp_path / "nope.jsonl") == {}


def test_malformed_lines_are_skipped(tmp_path: Path):
    path = tmp_path / "newsflash_weights.jsonl"
    path.write_text(
        "\n".join(["not-json", json.dumps({"record_id": "r1", "weight": 0.6})]),
        encoding="utf-8",
    )
    weights = load_newsflash_weights(path)
    assert set(weights) == {"r1"}
