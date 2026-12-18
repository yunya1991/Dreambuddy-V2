# -*- coding: utf-8 -*-
"""GR-F4 实盘一致性门禁：回测 vs 实盘/影子行为比对（三态裁决）。"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from api.cli import EXIT_BLOCK, EXIT_ERROR, EXIT_INCONCLUSIVE, EXIT_PASS, main
from core.consistency_gate import ConsistencyGateError, judge
from storage.repo import InMemoryRepo


def _trades(n, *, flip_every=0, pnl=0.01, prefix="s"):
    rows = []
    for i in range(n):
        side = "long"
        if flip_every and i % flip_every == 0:
            side = "short"
        rows.append({"signal_id": f"{prefix}{i}", "side": side, "pnl_pct": pnl})
    return rows


def _record(*, bt=None, live=None, slippage=10.0, **over):
    live_obj = {"trades": live if live is not None else _trades(40)}
    if slippage is not None:
        live_obj["slippage_bps"] = slippage
    base = {
        "strategy_id": "50-nn",
        "backtest": {"trades": bt if bt is not None else _trades(40)},
        "live": live_obj,
    }
    base.update(over)
    return base


def test_clean_consistent_record_passes():
    report = judge(_record())
    assert report["verdict"] == "pass"
    assert report["allowed"] is True
    assert report["action"] == "promote"


def test_insufficient_aligned_is_insufficient():
    report = judge(_record(bt=_trades(10), live=_trades(10)))
    assert report["verdict"] == "insufficient-evidence"
    assert any(r.startswith("f4_insufficient_aligned") for r in report["reasons"])


def test_signal_inconsistency_rejects():
    report = judge(_record(live=_trades(40, flip_every=2)))
    assert report["verdict"] == "reject"
    assert any(r.startswith("f4_signal_inconsistent") for r in report["reasons"])
    assert report["action"] == "downgrade-or-rollback"


def test_trade_count_deviation_rejects():
    report = judge(_record(bt=_trades(40), live=_trades(60)))
    assert report["verdict"] == "reject"
    assert any(r.startswith("f4_trade_count_deviation") for r in report["reasons"])


def test_return_deviation_rejects():
    report = judge(_record(bt=_trades(40, pnl=0.01), live=_trades(40, pnl=0.08)))
    assert report["verdict"] == "reject"
    assert any(r.startswith("f4_return_deviation") for r in report["reasons"])


def test_slippage_missing_is_insufficient():
    report = judge(_record(slippage=None))
    assert report["verdict"] == "insufficient-evidence"
    assert "f4_slippage_missing" in report["reasons"]


def test_slippage_exceeded_rejects():
    report = judge(_record(slippage=80.0))
    assert report["verdict"] == "reject"
    assert any(r.startswith("f4_slippage_exceeded") for r in report["reasons"])


def test_invalid_side_raises():
    bad = _record()
    bad["live"]["trades"][0]["side"] = "up"
    with pytest.raises(ConsistencyGateError):
        judge(bad)


def test_cli_pass_writes_report(tmp_path: Path):
    record_path = tmp_path / "record.json"
    record_path.write_text(json.dumps(_record()), encoding="utf-8")
    out_path = tmp_path / "report.json"
    code = main(
        ["live-consistency", "--record", str(record_path), "--out", str(out_path)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )
    assert code == EXIT_PASS
    assert json.loads(out_path.read_text(encoding="utf-8"))["verdict"] == "pass"


def test_cli_reject_and_insufficient_codes(tmp_path: Path):
    reject_path = tmp_path / "reject.json"
    reject_path.write_text(json.dumps(_record(slippage=90.0)), encoding="utf-8")
    insufficient_path = tmp_path / "insufficient.json"
    insufficient_path.write_text(json.dumps(_record(slippage=None)), encoding="utf-8")

    assert (
        main(
            ["live-consistency", "--record", str(reject_path)],
            out=io.StringIO(),
            repo=InMemoryRepo(),
        )
        == EXIT_BLOCK
    )
    assert (
        main(
            ["live-consistency", "--record", str(insufficient_path)],
            out=io.StringIO(),
            repo=InMemoryRepo(),
        )
        == EXIT_INCONCLUSIVE
    )


def test_cli_bad_record_is_error(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    code = main(
        ["live-consistency", "--record", str(bad)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )
    assert code == EXIT_ERROR
