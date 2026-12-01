"""build_event_samples 事件源兼容测试。

背景：轮转归档 ``newsflash_history.archive.jsonl.gz`` 止于轮转时点（2025-11-15），
而明文 ``newsflash_history.jsonl`` 持续追加到最近（2026-11-27）。研究窗口落在
近期时若只读归档，样本会被人为截断，与预测市场数据零重叠。
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_event_samples.py"

_ROWS = [
    {
        "id": 1,
        "published_ms": 1767225600000,  # 2026-01-01T00:00:00Z
        "title": "Fed cuts rates by 25bps",
        "od_event_type": "monetary_policy",
        "is_important": True,
    },
    {
        "id": 2,
        "published_ms": 1767225600000,
        "title": "unmapped event",
        "od_event_type": "unknown_type",
        "is_important": False,
    },
]


def _load_module():
    base = _SCRIPT.parents[1]
    if str(base) not in sys.path:
        sys.path.insert(0, str(base))
    spec = importlib.util.spec_from_file_location("build_event_samples", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_plain_jsonl_source_is_supported(tmp_path):
    path = tmp_path / "newsflash_history.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in _ROWS), encoding="utf-8")

    items = _load_module().load_archive_events(path)

    assert len(items) == 1
    assert items[0]["ts"].startswith("2026-01-01")


def test_gzip_source_still_supported(tmp_path):
    path = tmp_path / "newsflash_history.archive.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write("\n".join(json.dumps(row) for row in _ROWS))

    items = _load_module().load_archive_events(path)

    assert len(items) == 1
