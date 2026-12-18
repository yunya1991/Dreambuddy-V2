# -*- coding: utf-8 -*-
"""test_dep_audit_gate.py — GR-L2-004 / E-H2 依赖漏洞门禁单测（全离线，不触网）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))  # noqa: guard-sys-path — 测试需导入 45 评测器
sys.path.insert(0, str(ROOT / "scripts"))  # noqa: guard-sys-path — scripts 非包，需直接导入

import dep_audit_gate  # noqa: E402
from evaluators.engineering.scan import (  # noqa: E402
    EngineeringScanEvaluator,
    Vulnerability,
)


def _payload(entries: list[tuple[str, str, str, tuple[str, ...], tuple[str, ...]]]) -> dict:
    """entries: (package, version, vuln_id, fix_versions, aliases) 元组列表。"""
    dependencies: dict[str, dict] = {}
    for package, version, vuln_id, fix_versions, aliases in entries:
        dependency = dependencies.setdefault(
            package, {"name": package, "version": version, "vulns": []}
        )
        dependency["vulns"].append(
            {"id": vuln_id, "fix_versions": list(fix_versions), "aliases": list(aliases)}
        )
    return {"dependencies": list(dependencies.values()), "fixes": []}


def _run(
    tmp_path: Path,
    payload: object,
    *,
    severity_map: dict[str, str] | None = None,
    allow_unknown: bool = False,
    fetcher=lambda vuln_id: "",
) -> int:
    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps(payload), encoding="utf-8")
    argv = ["--audit-json", str(audit)]
    if severity_map is not None:
        severity_file = tmp_path / "severity.json"
        severity_file.write_text(json.dumps(severity_map), encoding="utf-8")
        argv += ["--severity-map", str(severity_file)]
    if allow_unknown:
        argv.append("--allow-unknown-severity")
    return dep_audit_gate.main(argv, fetcher=fetcher)


def test_no_vulnerabilities_passes(tmp_path):
    payload = {"dependencies": [{"name": "fastapi", "version": "0.115.0", "vulns": []}]}
    assert _run(tmp_path, payload) == 0


def test_critical_blocks(tmp_path):
    payload = _payload([("fastapi", "0.115.0", "CVE-2026-0001", ("0.116.0",), ())])
    assert _run(tmp_path, payload, severity_map={"CVE-2026-0001": "CRITICAL"}) == 1


def test_high_with_fix_blocks(tmp_path):
    payload = _payload([("jinja2", "3.1.0", "GHSA-aaaa", ("3.1.5",), ())])
    assert _run(tmp_path, payload, severity_map={"GHSA-aaaa": "HIGH"}) == 1


def test_high_without_fix_passes(tmp_path):
    payload = _payload([("jinja2", "3.1.0", "GHSA-bbbb", (), ())])
    assert _run(tmp_path, payload, severity_map={"GHSA-bbbb": "HIGH"}) == 0


def test_medium_and_low_pass(tmp_path):
    payload = _payload(
        [
            ("aiohttp", "3.9.0", "GHSA-cccc", ("3.9.5",), ()),
            ("urllib3", "2.0.0", "GHSA-dddd", ("2.0.7",), ()),
        ]
    )
    assert _run(tmp_path, payload, severity_map={"GHSA-cccc": "MEDIUM", "GHSA-dddd": "LOW"}) == 0


def test_moderate_normalized_to_medium(tmp_path):
    payload = _payload([("flask", "3.0.0", "GHSA-eeee", ("3.0.3",), ())])
    assert _run(tmp_path, payload, severity_map={"GHSA-eeee": "MODERATE"}) == 0


def test_severity_resolved_from_alias(tmp_path):
    """pip-audit 主 id 为 PYSEC，严重度只能从 GHSA alias 解析到。"""
    payload = _payload([("pysaml2", "7.0.0", "PYSEC-2026-1", ("7.1.0",), ("GHSA-ffff",))])
    assert _run(tmp_path, payload, severity_map={"GHSA-ffff": "HIGH"}) == 1


def test_unknown_severity_fail_closed(tmp_path):
    payload = _payload([("mystery", "1.0.0", "GHSA-gggg", ("1.0.1",), ())])
    assert _run(tmp_path, payload) == 2


def test_unknown_severity_allowed_with_flag(tmp_path):
    payload = _payload([("mystery", "1.0.0", "GHSA-gggg", ("1.0.1",), ())])
    assert _run(tmp_path, payload, allow_unknown=True) == 0


def test_severity_from_fetcher(tmp_path):
    payload = _payload([("cryptography", "41.0.0", "GHSA-hhhh", ("41.0.7",), ())])
    assert (
        _run(tmp_path, payload, fetcher=lambda vuln_id: "HIGH" if vuln_id == "GHSA-hhhh" else "")
        == 1
    )


def test_malformed_audit_payload_errors(tmp_path):
    assert _run(tmp_path, ["not", "an", "object"]) == 2


def test_missing_audit_file_errors(tmp_path):
    assert dep_audit_gate.main(["--audit-json", str(tmp_path / "nope.json")]) == 2


def test_codes_match_evaluator():
    """SSoT 守卫：门禁自持的 E-H2 判定必须与 45 评测器完全一致，漂移即红。"""
    cases = [
        ("CVE-1", "critical", None),
        ("CVE-2", "high", "1.2.3"),
        ("CVE-3", "high", None),
        ("CVE-4", "medium", "2.0"),
        ("CVE-5", "low", "3.0"),
    ]
    records = [
        {"id": vuln_id, "severity": severity, "fix_versions": ((fix,) if fix else ())}
        for vuln_id, severity, fix in cases
    ]
    expected = EngineeringScanEvaluator._vuln_codes(
        tuple(
            Vulnerability(advisory_id=vuln_id, severity=severity, fixed_version=fix)
            for vuln_id, severity, fix in cases
        )
    )
    assert dep_audit_gate.judge(records) == expected
