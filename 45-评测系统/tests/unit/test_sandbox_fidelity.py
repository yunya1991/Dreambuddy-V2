# -*- coding: utf-8 -*-
"""R2 沙箱逼真度自检门禁：数据一致性 / 成本模型 / PIT 合规（三态裁决）。"""

from __future__ import annotations

import copy
import io
import json
from pathlib import Path

import pytest
from api.cli import EXIT_BLOCK, EXIT_ERROR, EXIT_INCONCLUSIVE, EXIT_PASS, main
from core.sandbox_fidelity import SandboxFidelityError, judge
from storage.repo import InMemoryRepo


def _manifest() -> dict:
    return {
        "sandbox_id": "sandbox-1",
        "production_snapshot": {"snapshot_id": "S1", "dataset_hash": "abc"},
        "sandbox_data": {"dataset_hash": "abc"},
        "cost_model": {"fee_rate": 0.001, "slippage_bps": 5.0, "funding_included": True},
        "pit": {
            "verified": True,
            "no_future_rows": True,
            "embargo_bars": 10,
            "label_horizon_bars": 5,
        },
    }


def test_faithful_sandbox_passes():
    report = judge(_manifest())
    assert report["verdict"] == "pass"
    assert report["allowed"] is True
    assert report["reasons"] == []


def test_data_mismatch_rejects():
    m = _manifest()
    m["sandbox_data"]["dataset_hash"] = "different"
    report = judge(m)
    assert report["verdict"] == "reject"
    assert "r2_data_mismatch" in report["reasons"]


def test_missing_prod_hash_is_insufficient():
    m = _manifest()
    del m["production_snapshot"]["dataset_hash"]
    report = judge(m)
    assert report["verdict"] == "insufficient-evidence"
    assert "r2_prod_hash_missing" in report["reasons"]


def test_nonpositive_fee_rejects():
    m = _manifest()
    m["cost_model"]["fee_rate"] = 0.0
    report = judge(m)
    assert report["verdict"] == "reject"
    assert "r2_fee_nonpositive" in report["reasons"]


def test_negative_slippage_rejects():
    m = _manifest()
    m["cost_model"]["slippage_bps"] = -1.0
    report = judge(m)
    assert report["verdict"] == "reject"
    assert "r2_slippage_negative" in report["reasons"]


def test_missing_cost_model_is_insufficient():
    m = _manifest()
    del m["cost_model"]
    report = judge(m)
    assert report["verdict"] == "insufficient-evidence"
    assert "r2_cost_model_missing" in report["reasons"]


def test_pit_failed_rejects():
    m = _manifest()
    m["pit"]["verified"] = False
    report = judge(m)
    assert report["verdict"] == "reject"
    assert "r2_pit_failed" in report["reasons"]


def test_pit_missing_is_insufficient():
    m = _manifest()
    del m["pit"]
    report = judge(m)
    assert report["verdict"] == "insufficient-evidence"
    assert "r2_pit_missing" in report["reasons"]


def test_future_rows_rejects():
    m = _manifest()
    m["pit"]["no_future_rows"] = False
    report = judge(m)
    assert report["verdict"] == "reject"
    assert "r2_future_rows" in report["reasons"]


def test_embargo_insufficient_rejects():
    m = _manifest()
    m["pit"]["embargo_bars"] = 2
    m["pit"]["label_horizon_bars"] = 5
    report = judge(m)
    assert report["verdict"] == "reject"
    assert any(r.startswith("r2_embargo_insufficient") for r in report["reasons"])


def test_non_object_raises():
    with pytest.raises(SandboxFidelityError):
        judge("not-a-dict")


def test_cli_pass_writes_report(tmp_path: Path):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(_manifest()), encoding="utf-8")
    out_path = tmp_path / "report.json"
    code = main(
        ["sandbox-fidelity", "--manifest", str(path), "--out", str(out_path)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )
    assert code == EXIT_PASS
    assert json.loads(out_path.read_text(encoding="utf-8"))["verdict"] == "pass"


def test_cli_reject_and_insufficient_codes(tmp_path: Path):
    bad = _manifest()
    bad["sandbox_data"]["dataset_hash"] = "x"
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps(bad), encoding="utf-8")

    inc = copy.deepcopy(_manifest())
    del inc["cost_model"]
    inc_path = tmp_path / "inc.json"
    inc_path.write_text(json.dumps(inc), encoding="utf-8")

    assert (
        main(
            ["sandbox-fidelity", "--manifest", str(bad_path)],
            out=io.StringIO(),
            repo=InMemoryRepo(),
        )
        == EXIT_BLOCK
    )
    assert (
        main(
            ["sandbox-fidelity", "--manifest", str(inc_path)],
            out=io.StringIO(),
            repo=InMemoryRepo(),
        )
        == EXIT_INCONCLUSIVE
    )


def test_cli_bad_manifest_is_error(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    code = main(
        ["sandbox-fidelity", "--manifest", str(bad)], out=io.StringIO(), repo=InMemoryRepo()
    )
    assert code == EXIT_ERROR
