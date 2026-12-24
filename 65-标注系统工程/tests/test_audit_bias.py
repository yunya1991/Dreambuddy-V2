"""I-10 审计脚本验收用例（不依赖真实数据，CI 可跑）。

覆盖：title 去重、A 漏标、B 错标、C 正向、坏行容错、空集、综合率与结论渲染、CLI 落盘。
"""

from __future__ import annotations

import json


def _row(title, event_type):
    return json.dumps({"title": title, "event_type": event_type}, ensure_ascii=False)


def test_load_events_dedupes_by_title(audit_mod, tmp_path):
    path = tmp_path / "samples.jsonl"
    path.write_text(
        "\n".join(
            [
                _row("美联储宣布降息", "monetary_policy"),
                _row("美联储宣布降息", "monetary_policy"),
                _row("非农数据超预期", "macro_data"),
            ]
        ),
        encoding="utf-8",
    )
    events, bad = audit_mod.load_events(path)
    assert len(events) == 2
    assert bad == 0


def test_leak_detection_on_monetary(audit_mod):
    events = {
        "财政部发布明年预算方案": "monetary_policy",
        "财政部部长谈税收改革": "monetary_policy",
        "美联储宣布降息50个基点": "monetary_policy",
    }
    result = audit_mod.audit(events)
    assert result["A_leak"]["monetary_policy"]["n"] == 2
    assert result["A_leak"]["monetary_policy"]["ratio"] == round(2 / 3, 4)


def test_mislabel_detection_on_fiscal(audit_mod):
    events = {
        "MakerDAO发布新提议，以提高Compound D3M债务上限": "fiscal_policy",
        "美国财政部扩大国债发行规模": "fiscal_policy",
    }
    result = audit_mod.audit(events)
    assert result["B_mislabel"]["fiscal_with_crypto_protocol"]["n"] == 1
    assert result["B_mislabel"]["fiscal_with_crypto_protocol"]["ratio"] == 0.5
    assert result["B_mislabel"]["fiscal_with_monetary"]["n"] == 0


def test_positive_check_counts_monetary_keywords(audit_mod):
    events = {
        "美联储维持利率不变": "monetary_policy",
        "央行开展MLF操作": "monetary_policy",
        "某交易所上线新币": "monetary_policy",
    }
    result = audit_mod.audit(events)
    assert result["C_positive"]["monetary_with_monetary_keyword"]["n"] == 2
    assert result["C_positive"]["monetary_with_monetary_keyword"]["ratio"] == round(2 / 3, 4)


def test_empty_events_do_not_divide_by_zero(audit_mod):
    result = audit_mod.audit({})
    assert result["n_titles"] == 0
    assert audit_mod.overall_mislabel_ratio(result) == 0.0
    assert result["A_leak"]["monetary_policy"]["ratio"] == 0.0


def test_overall_ratio_and_verdict(audit_mod):
    events = {f"美联储降息{i}": "monetary_policy" for i in range(20)}
    events["财政部发布预算方案"] = "monetary_policy"
    result = audit_mod.audit(events)

    assert audit_mod.overall_mislabel_ratio(result) == round(1 / 21, 4)
    text = audit_mod.render(result)
    assert "无系统性偏差" in text
    assert "干预阈值 15%" in text


def test_bad_json_line_is_counted_not_raised(audit_mod, tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text(
        "\n".join([_row("美联储降息", "monetary_policy"), '{"title": broken']), encoding="utf-8"
    )
    events, bad = audit_mod.load_events(path)
    assert len(events) == 1
    assert bad == 1


def test_cli_writes_evidence_json(audit_mod, tmp_path):
    import importlib.util
    import sys
    from pathlib import Path

    base = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "audit_bias_cli", base / "scripts" / "audit_event_type_bias.py"
    )
    cli = importlib.util.module_from_spec(spec)
    sys.modules["audit_bias_cli"] = cli
    spec.loader.exec_module(cli)

    source = tmp_path / "samples.jsonl"
    source.write_text(
        "\n".join(
            [
                _row("美联储宣布降息", "monetary_policy"),
                _row("财政部发布预算方案", "monetary_policy"),
            ]
        ),
        encoding="utf-8",
    )
    out = tmp_path / "audit.json"

    code = cli.main(["--source", str(source), "--json", str(out)])

    assert code == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["n_titles"] == 2
    assert report["A_leak"]["monetary_policy"]["n"] == 1


def test_cli_missing_source_returns_2(audit_mod, tmp_path):
    import importlib.util
    import sys
    from pathlib import Path

    base = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "audit_bias_cli2", base / "scripts" / "audit_event_type_bias.py"
    )
    cli = importlib.util.module_from_spec(spec)
    sys.modules["audit_bias_cli2"] = cli
    spec.loader.exec_module(cli)

    assert cli.main(["--source", str(tmp_path / "nope.jsonl")]) == 2
