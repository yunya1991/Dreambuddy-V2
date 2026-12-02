# -*- coding: utf-8 -*-
"""E3：法维类级采集（策略登记/回测/复盘退役），口径缺失计默认。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.evidence_provider import EvidenceProvider  # noqa: E402
from strategic_extension.strategy_collector import StrategyEvidenceCollector  # noqa: E402

_NOW = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _tree(tmp_path, retired=False):
    library = []
    for i in range(8):
        library.append(
            {
                "combo_id": f"CB-{i}",
                "ess": 0.1 if (retired and i == 0) else 0.8,
                "n_samples": 5 if (retired and i == 0) else 150,
                "meta": {"strategy_type": f"type_{i}"},
            }
        )
    lib_path = tmp_path / "gene_data" / "strategy_combinations" / "library.json"
    _write(lib_path, library)
    report_path = tmp_path / "gene_data" / "soft_vote_backtest_report.json"
    _write(
        report_path,
        {
            "summary": {"valid_symbols": 3},
            "results": {
                "BTC": {
                    "trades": 54,
                    "baseline": {"win_rate": 0.43, "max_drawdown": 0.84},
                },
                "ETH": {
                    "trades": 60,
                    "baseline": {"win_rate": 0.5, "max_drawdown": 0.6},
                },
            },
        },
    )
    snapshots = tmp_path / "gene_data" / "evolution_snapshots.json"
    _write(snapshots, {"BTC": [{"ts": "2026-12-01", "action": "WAIT"}]})
    return lib_path, report_path, snapshots


def _collector(tmp_path, **kw):
    lib, report, snapshots = _tree(tmp_path, **kw)
    return StrategyEvidenceCollector(
        library_path=lib,
        backtest_report_path=report,
        snapshots_path=snapshots,
        now=_NOW,
    )


def _assemble(out):
    return EvidenceProvider(now=_NOW).assemble(
        "ETH", "crypto_usdt", source_payloads=out["source_payloads"]
    )


def test_strategy_registry_feeds_implemented_strategies(tmp_path):
    ev = _assemble(_collector(tmp_path).collect())
    implemented = ev["system_state"]["implemented_strategies"]
    assert len(implemented) == 8
    assert "type_0" in implemented
    assert ev["provenance"]["implemented_strategies"]["copied_to"] == "ETH"


def test_backtest_metrics_from_real_report(tmp_path):
    ev = _assemble(_collector(tmp_path).collect())
    metrics = ev["system_state"]["backtest_metrics"]
    assert metrics["max_drawdown"] == round((0.84 + 0.6) / 2, 4)
    assert metrics["win_rate"] == round((0.43 + 0.5) / 2, 4)
    assert "backtest_metrics" not in ev["defaulted"]


def test_review_cycle_and_retirement(tmp_path):
    ev = _assemble(_collector(tmp_path, retired=True).collect())
    assert ev["system_state"]["has_review_cycle"] is True
    assert ev["system_state"]["has_strategy_retirement"] is True


def test_no_retired_combo_is_false_not_default(tmp_path):
    ev = _assemble(_collector(tmp_path, retired=False).collect())
    assert ev["system_state"]["has_strategy_retirement"] is False
    assert "has_review_cycle" not in ev["defaulted"]


def test_missing_artifacts_degrade_to_defaults(tmp_path):
    c = StrategyEvidenceCollector(
        library_path=tmp_path / "none.json",
        backtest_report_path=tmp_path / "none2.json",
        snapshots_path=tmp_path / "none3.json",
        now=_NOW,
    )
    ev = _assemble(c.collect())
    assert {"implemented_strategies", "backtest_metrics", "has_review_cycle"}.issubset(
        set(ev["defaulted"])
    )
    assert "implemented_strategies" not in ev["system_state"]
