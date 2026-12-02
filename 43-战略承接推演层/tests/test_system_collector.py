# -*- coding: utf-8 -*-
"""E2：将维类级采集（11 绩效 + 13 风控 + 22 运行模式），无样本计默认。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.evidence_provider import EvidenceProvider  # noqa: E402
from strategic_extension.system_collector import SystemEvidenceCollector  # noqa: E402

_NOW = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _tree(tmp_path, total_trades=50, win_rate=0.6, generated_at=None):
    stats = tmp_path / "stats"
    _write(
        stats / "daily_summary_2026-12-01.json",
        {
            "date": "2026-12-01",
            "generated_at": generated_at or _NOW.isoformat(),
            "overall": {
                "total_trades": total_trades,
                "win_rate": win_rate,
                "profit_factor": 1.8,
                "sharpe_ratio": 1.2,
                "max_drawdown": 0.1,
            },
        },
    )
    risk_cfg = tmp_path / "risk_trading.json"
    _write(
        risk_cfg,
        {
            "updated_at": "2026-11-14",
            "gate": {
                "daily_drawdown_circuit_breaker": {"max_daily_drawdown_pct": 0.10},
                "leverage_cap_check": {"max_leverage": 10.0},
                "concurrent_position_limit": {"max_concurrent_positions": 5},
                "consecutive_losses_limit": {"max_consecutive_losses": 5},
            },
        },
    )
    exit_rules = tmp_path / "exit_rules.py"
    exit_rules.write_text('name="stop_loss_barrier"', encoding="utf-8")
    mode_cfg = tmp_path / "x1_paper_config.json"
    _write(mode_cfg, {"venue": "paper"})
    return stats, risk_cfg, exit_rules, mode_cfg


def _collector(tmp_path, **kw):
    stats, risk, exit_rules, mode = _tree(tmp_path, **kw)
    return SystemEvidenceCollector(
        stats_dir=stats,
        risk_config_path=risk,
        exit_rules_path=exit_rules,
        mode_config_path=mode,
        now=_NOW,
    )


def _assemble(out):
    return EvidenceProvider(now=_NOW).assemble(
        "ETH", "crypto_usdt", source_payloads=out["source_payloads"]
    )


def test_jiang_evidence_from_real_files(tmp_path):
    out = _collector(tmp_path).collect()
    ev = _assemble(out)
    assert ev["system_state"]["win_rate"] == 0.6
    assert ev["system_state"]["profit_factor"] == 1.8
    assert ev["system_state"]["position_pct"] == 0.2
    assert ev["system_state"]["auto_execute"] is False
    assert ev["system_state"]["has_stop_loss"] is True
    assert ev["provenance"]["win_rate"]["copied_to"] == "ETH"
    assert not (
        set(ev["defaulted"])
        & {"win_rate", "position_pct", "auto_execute", "has_stop_loss", "risk_rules"}
    )


def test_zero_samples_not_treated_as_zero_win_rate(tmp_path):
    out = _collector(tmp_path, total_trades=0, win_rate=0.0).collect()
    ev = _assemble(out)
    assert ev["provenance"]["win_rate"]["status"] == "insufficient_samples"
    assert "win_rate" not in ev["system_state"]
    assert "profit_factor" not in ev["system_state"]


def test_few_samples_not_used(tmp_path):
    out = _collector(tmp_path, total_trades=5, win_rate=0.8).collect()
    ev = _assemble(out)
    assert ev["provenance"]["win_rate"]["status"] == "insufficient_samples"
    assert "win_rate" not in ev["system_state"]


def test_stale_daily_summary_not_used(tmp_path):
    old = (_NOW - timedelta(days=4)).isoformat()
    out = _collector(tmp_path, generated_at=old).collect()
    ev = _assemble(out)
    assert ev["provenance"]["win_rate"]["status"] == "stale"
    assert "win_rate" not in ev["system_state"]


def test_position_pct_derived_from_concurrent_limit(tmp_path):
    out = _collector(tmp_path).collect()
    risk = out["source_payloads"]["13-通用风控模块/config/risk_trading.json"]
    assert risk["values"]["position_pct"] == 0.2
    assert risk["values"]["risk_rules"]["drawdown_limit"] is True
    assert risk["values"]["risk_rules"]["position_cap"] is True


def test_live_mode_enables_auto_execute(tmp_path):
    out = _collector(tmp_path).collect()
    live = SystemEvidenceCollector(
        stats_dir=tmp_path / "stats",
        risk_config_path=tmp_path / "risk_trading.json",
        exit_rules_path=tmp_path / "exit_rules.py",
        mode_config_path=tmp_path / "x1_paper_config.json",
        mode="live",
        now=_NOW,
    ).collect()
    ev = _assemble(live)
    assert ev["system_state"]["auto_execute"] is True
    assert out["source_payloads"]["13-通用风控模块/config/risk_trading.json"]["as_of"]


def test_missing_files_degrade_to_defaults(tmp_path):
    c = SystemEvidenceCollector(
        stats_dir=tmp_path / "none",
        risk_config_path=tmp_path / "none.json",
        exit_rules_path=tmp_path / "none.py",
        mode_config_path=tmp_path / "none_mode.json",
        now=_NOW,
    )
    ev = _assemble(c.collect())
    assert {
        "win_rate",
        "position_pct",
        "auto_execute",
        "has_stop_loss",
        "risk_rules",
    }.issubset(set(ev["defaulted"]))
    assert ev["system_state"] == {}
