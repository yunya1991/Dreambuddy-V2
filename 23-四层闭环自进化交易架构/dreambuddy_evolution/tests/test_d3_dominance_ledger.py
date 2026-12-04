"""D3：Dominance shadow 审计落盘."""

from __future__ import annotations

import json


def test_log_dominance_shadow_appends_record(tmp_path):
    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

    ledger = tmp_path / "dominance_shadow.jsonl"
    shadow = {
        "argmax_path_id": "argmax",
        "dominant_path_id": "dominance",
        "agreement": False,
        "applied": True,
        "shadow_only": False,
        "primary_contradiction": {"dimension": "fundamental"},
    }
    EvolutionPipeline._log_dominance_shadow(shadow, {"symbol": "BTC"}, ledger_path=ledger)
    EvolutionPipeline._log_dominance_shadow(None, {"symbol": "BTC"}, ledger_path=ledger)

    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["symbol"] == "BTC"
    assert rows[0]["agreement"] is False
    assert rows[0]["applied"] is True
    assert rows[0]["primary_dim"] == "fundamental"
