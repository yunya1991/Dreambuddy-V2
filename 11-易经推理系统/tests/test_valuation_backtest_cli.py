# -*- coding: utf-8 -*-
"""P1-06 CLI：协议门禁、审计落盘与真实数据不足状态。"""

import json

from force_vector.valuation.backtest_cli import main


def test_cli_audit_only_writes_report_and_does_not_claim_significance(tmp_path):
    out = tmp_path / "audit.json"
    code = main(
        [
            "--snapshot-dir",
            str(tmp_path / "missing-snapshots"),
            "--db",
            str(tmp_path / "missing.db"),
            "--output",
            str(out),
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["status"] == "protocol_not_approved"
    assert payload["data_audit"]["h2"]["raw_events"] == 0
    assert payload["confirmed"] is False
    assert payload["report_only"] is True


def test_cli_refuses_evaluation_without_approval_even_with_dataset(tmp_path):
    dataset = tmp_path / "dataset.json"
    dataset.write_text(
        json.dumps(
            {
                "h2_forward_30d_returns_pct": [-1.0] * 30,
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "report.json"
    code = main(["--dataset", str(dataset), "--output", str(out)])
    assert code == 2
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["status"] == "protocol_not_approved"
    assert payload["hypotheses"]["H2"]["status"] == "protocol_not_approved"
