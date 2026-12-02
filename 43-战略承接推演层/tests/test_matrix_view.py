# -*- coding: utf-8 -*-
"""54 点阵图适配：43 逐币信号 → matrix 图 spec（五列，缺失不补 0）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.matrix_view import (  # noqa: E402
    DOMAIN_COLUMNS,
    build_matrix,
    export_matrix,
    load_signals,
)


def _record(symbol, scores, defaulted=None, default_ratio=0.16):
    return {
        "symbol": symbol,
        "payload": {
            "asset_class": "crypto_usdt",
            "five_scores": scores,
            "default_ratio": default_ratio,
            "defaulted_submetrics": defaulted or [],
            "direction": "neutral",
        },
    }


def test_columns_are_five_domains():
    assert [c[1] for c in DOMAIN_COLUMNS] == ["道", "天", "地", "将", "法"]


def test_build_matrix_projects_scores_and_states():
    records = [
        _record(
            "ETH/USDT",
            {"dao": 54, "tian": 58, "di": 41, "jiang": 51, "fa": 61},
            defaulted=["regime"],
        ),
        _record("BTC/USDT", {"dao": 60, "tian": 72, "di": None, "jiang": 45, "fa": 38}),
    ]
    doc = build_matrix(records, as_of="2026-12-02T04:53:12Z")
    assert doc["kind"] == "matrix"
    assert doc["spec_version"] == "1.0"
    assert doc["dataset"]["row_labels"] == ["BTC", "ETH"]
    assert doc["dataset"]["col_labels"] == ["道", "天", "地", "将", "法"]
    assert doc["dataset"]["values"][0] == [0.6, 0.72, None, 0.45, 0.38]
    assert doc["dataset"]["values"][1] == [0.54, 0.58, 0.41, 0.51, 0.61]
    assert doc["annotations"]["cells"]["ETH|di"]["state"] == "cool"
    assert doc["annotations"]["cells"]["ETH|di"]["defaulted"] is True
    assert doc["annotations"]["cells"]["BTC|di"]["state"] == "unavailable"
    assert doc["annotations"]["cells"]["BTC|tian"]["state"] == "lit"
    assert doc["quality"]["status"] == "degraded"
    assert doc["quality"]["sample_n"] == 2


def test_missing_scores_never_become_zero():
    doc = build_matrix([_record("SOL/USDT", {"dao": 50})])
    row = doc["dataset"]["values"][0]
    assert row[0] == 0.5
    assert row[1:] == [None, None, None, None]
    assert doc["annotations"]["cells"]["SOL|fa"]["state"] == "unavailable"


def test_empty_yields_empty_quality():
    doc = build_matrix([])
    assert doc["quality"]["status"] == "empty"
    assert doc["dataset"]["values"] == []


def test_latest_record_wins(tmp_path):
    path = tmp_path / "signals.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(r, ensure_ascii=False)
            for r in [
                _record("BTC/USDT", {"dao": 40, "tian": 40, "di": 40, "jiang": 40, "fa": 40}),
                _record("BTC/USDT", {"dao": 60, "tian": 60, "di": 60, "jiang": 60, "fa": 60}),
            ]
        ),
        encoding="utf-8",
    )
    records = load_signals(path)
    doc = build_matrix(records)
    assert doc["dataset"]["values"] == [[0.6, 0.6, 0.6, 0.6, 0.6]]


def test_export_writes_json(tmp_path):
    out = tmp_path / "matrix.json"
    path = export_matrix(
        [_record("BTC/USDT", {"dao": 50, "tian": 50, "di": 50, "jiang": 50, "fa": 50})],
        output_path=out,
    )
    assert path == out
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["dataset"]["row_labels"] == ["BTC"]
