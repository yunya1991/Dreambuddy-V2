# -*- coding: utf-8 -*-
"""A-2：首次登记真实基线（create）必须可审计、不可静默覆盖。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from core.incremental_value import BaselineFloorRegistry, IncrementalValueError

NOW = datetime(2026, 12, 12, 9, 0, 0, tzinfo=timezone.utc)

METRICS = {
    "sharpe": {"value": 0.18, "ci_lower": 0.05, "ci_upper": 0.31, "n": 182},
    "max_drawdown": {"value": 0.42, "ci_lower": 0.3, "ci_upper": 0.55, "n": 182},
}


def _create(path: Path, **over):
    kwargs = {
        "strategy_id": "22-ledger-live",
        "run_id": "TRADE-INDEX-abc12345",
        "approved_by": "user:zhangjiangtao",
        "metrics": METRICS,
        "min_n": 100,
        "directions": {"sharpe": "gte", "max_drawdown": "lte"},
        "audit_note": {"source": "trade_index", "window": "2026-11-22..2026-12-09"},
        "clock": lambda: NOW,
    }
    kwargs.update(over)
    return BaselineFloorRegistry.create(path, **kwargs)


def test_create_writes_loadable_floor_with_audit(tmp_path) -> None:
    path = tmp_path / "floors" / "22-ledger-live.yaml"

    registry = _create(path)
    reloaded = BaselineFloorRegistry.load(path)

    assert registry.strategy_id == reloaded.strategy_id == "22-ledger-live"
    assert reloaded.run_id == "TRADE-INDEX-abc12345"
    assert reloaded.metrics["sharpe"]["direction"] == "gte"
    assert reloaded.metrics["max_drawdown"]["direction"] == "lte"
    assert reloaded.metrics["sharpe"]["min_n"] == 100
    assert reloaded.registered_at == "2026-12-12T09:00:00Z"
    assert reloaded.history[0]["kind"] == "initial"
    assert reloaded.history[0]["approved_by"] == "user:zhangjiangtao"
    assert reloaded.history[0]["source"] == "trade_index"
    assert reloaded.history[0]["window"] == "2026-11-22..2026-12-09"


def test_create_refuses_to_overwrite_existing_floor(tmp_path) -> None:
    path = tmp_path / "floor.yaml"
    _create(path)

    with pytest.raises(IncrementalValueError, match="已存在"):
        _create(path)
    assert BaselineFloorRegistry.load(path).run_id == "TRADE-INDEX-abc12345"


def test_create_requires_approver_and_significant_sample(tmp_path) -> None:
    with pytest.raises(IncrementalValueError, match="approved_by"):
        _create(tmp_path / "a.yaml", approved_by=" ")
    with pytest.raises(IncrementalValueError, match="样本不足"):
        _create(
            tmp_path / "b.yaml",
            metrics={"sharpe": {"value": 0.1, "ci_lower": 0.0, "ci_upper": 0.2, "n": 30}},
        )
    with pytest.raises(IncrementalValueError, match="direction"):
        _create(tmp_path / "c.yaml", directions={"sharpe": "up"})
    assert not (tmp_path / "a.yaml").exists()
