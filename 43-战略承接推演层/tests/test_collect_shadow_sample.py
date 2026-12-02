# -*- coding: utf-8 -*-
"""P2-5 每日快照：按日去重、只留评估字段、11 缺失不伪造。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "collect_shadow_sample.py"
_SPEC = importlib.util.spec_from_file_location("collect_shadow_sample", _MODULE_PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
collect = _MODULE.collect


def _signal(symbol, direction="long", scores=None):
    return {
        "symbol": f"{symbol}/USDT",
        "payload": {
            "direction": direction,
            "confidence": 0.7,
            "asset_class": "crypto_usdt",
            "five_scores": scores or {"dao": 55, "tian": 60, "di": 45, "jiang": 50, "fa": 52},
            "default_ratio": 0.12,
        },
    }


def test_daily_snapshot_is_idempotent_and_compact(tmp_path):
    signals = tmp_path / "signals.jsonl"
    signals.write_text(
        "\n".join(json.dumps(r) for r in [_signal("BTC"), _signal("ETH", "short")]),
        encoding="utf-8",
    )
    out = tmp_path / "samples"
    no_bus = tmp_path / "no_bus.jsonl"
    first = collect(signals_path=signals, bus_history_path=no_bus, out_dir=out, date="2026-12-02")
    assert first == out / "2026-12-02.json"
    doc = json.loads(first.read_text(encoding="utf-8"))
    assert doc["signal_count"] == 2
    assert [s["symbol"] for s in doc["signals"]] == ["BTC", "ETH"]
    assert doc["baseline_11_available"] is False
    assert doc["baseline_11"] == []

    # 同日重跑：覆盖而非追加
    signals.write_text(json.dumps(_signal("BTC", "short")), encoding="utf-8")
    second = collect(signals_path=signals, bus_history_path=no_bus, out_dir=out, date="2026-12-02")
    assert second == first
    doc2 = json.loads(second.read_text(encoding="utf-8"))
    assert doc2["signal_count"] == 1
    assert doc2["signals"][0]["direction"] == "short"


def test_baseline_11_taken_from_latest_batch(tmp_path):
    signals = tmp_path / "signals.jsonl"
    signals.write_text(json.dumps(_signal("BTC")), encoding="utf-8")
    bus = tmp_path / "bus_history.jsonl"
    bus.write_text(
        "\n".join(
            json.dumps(batch)
            for batch in [
                {"signals": [{"source": "11-bcrm", "symbol": "BTC", "direction": "long"}]},
                {
                    "signals": [
                        {"source": "11-bcrm-tactical", "symbol": "BTC", "direction": "short"}
                    ]
                },
            ]
        ),
        encoding="utf-8",
    )
    path = collect(
        signals_path=signals, bus_history_path=bus, out_dir=tmp_path / "s", date="2026-12-03"
    )
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["baseline_11_available"] is True
    assert doc["baseline_11"][0]["source"] == "11-bcrm-tactical"
    assert doc["baseline_11"][0]["direction"] == "short"


def test_missing_signals_skips_snapshot(tmp_path):
    assert collect(signals_path=tmp_path / "none.jsonl", out_dir=tmp_path / "s") is None
