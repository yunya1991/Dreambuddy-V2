# -*- coding: utf-8 -*-
"""dashboard_cli 子进程 JSON 协议测试。"""

import json

from force_vector.valuation import dashboard_cli as cli


def test_methods_cli_outputs_single_json(monkeypatch, tmp_path, capsys):
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "min_members": 1,
                "peer_groups": [
                    {
                        "name": "crypto.l1_btc",
                        "asset_class": "crypto",
                        "leader": "BTC",
                        "members": ["BTC"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PEER_GROUPS_PATH", str(registry))
    code = cli.main(["methods"])
    output = capsys.readouterr()
    assert code == 0
    payload = json.loads(output.out)
    assert payload["success"] is True
    assert payload["data"]["schema"] == "valuation_v2.dashboard_methods.v1"
    assert output.err == ""  # pytest CaptureResult uses .err


def test_invalid_symbol_cli_returns_structured_error(monkeypatch, capsys):
    code = cli.main(["detail", "--symbol", "../bad"])
    output = capsys.readouterr()
    assert code == 2
    payload = json.loads(output.out)
    assert payload["success"] is False
    assert payload["error"]["code"] == "invalid_symbol"
    assert payload["error"]["http_status"] == 400
    assert "../bad" not in payload["error"]["message"]


def test_hypotheses_cli_uses_report_environment(monkeypatch, tmp_path, capsys):
    report = tmp_path / "p1.json"
    report.write_text(
        json.dumps(
            {
                "schema": "valuation_v2.p1_backtest_report.v1",
                "status": "protocol_not_approved",
                "protocol_approved": False,
                "confirmed": False,
                "hypotheses": {},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("VALUATION_BACKTEST_REPORT", str(report))
    monkeypatch.delenv("VALUATION_INTERVAL_REPORT", raising=False)
    code = cli.main(["hypotheses"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["data"]["status"] == "protocol_not_approved"
    assert payload["data"]["h9"]["status"] == "audit_not_generated"
