# -*- coding: utf-8 -*-
"""dep_audit_gate.py — GR-L2-004（E-H2 依赖漏洞）CI 门禁（blocking）。

判定口径沿用 45 工程类评测器 `evaluators.engineering.scan` 的 E-H2 规则：
- CRITICAL 漏洞 = 0；
- HIGH 且**有修复版本**（`fix_versions` 非空）= 0。
其余情况（medium / low、HIGH 但无修复版本）不阻断，仅报告。

数据来源：pip-audit 的 JSON 输出（`pip-audit -r requirements.txt -f json`）。pip-audit
本身不输出严重度，本脚本按漏洞 `id` / `aliases` 向 OSV（`https://api.osv.dev/v1/vulns/<id>`）
查询 `database_specific.severity`（GHSA 口径，MODERATE 归一为 MEDIUM）补全；解析不到严重度
即 fail-closed（rc=2，需人工核查），除非显式 `--allow-unknown-severity`。

因 45 评测器模块会级联导入存储层，本脚本自持一份等价的 E-H2 判定（`judge`，约 5 行）；
与评测器的等价性由单测 `tests/unit/test_dep_audit_gate.py::test_codes_match_evaluator`
守卫（漂移即红）。

退出码：0=通过；1=存在阻断级漏洞；2=审计/输入/严重度解析错误（fail-closed）。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

SEVERITIES = ("critical", "high", "medium", "low")
OSV_VULN_URL = "https://api.osv.dev/v1/vulns/{vuln_id}"
DEFAULT_REQUIREMENTS = "requirements.txt"


def _normalize_severity(raw: object) -> str:
    """把 GHSA/OSV 口径归一为 45 评测器口径；无法识别返回空串。"""
    if not isinstance(raw, str):
        return ""
    value = raw.strip().lower()
    if value == "moderate":
        value = "medium"
    return value if value in SEVERITIES else ""


def _fetch_osv_severity(vuln_id: str, *, timeout: float = 10.0, retries: int = 2) -> str:
    """向 OSV 查询单条漏洞的严重度；查不到/网络失败返回空串。"""
    url = OSV_VULN_URL.format(vuln_id=vuln_id)
    request = urllib.request.Request(url, headers={"User-Agent": "dreambuddy-45-dep-audit-gate"})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return ""
            if attempt >= retries:
                return ""
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            if attempt >= retries:
                return ""
    else:  # pragma: no cover - 循环必然 break 或 return
        return ""

    if not isinstance(payload, dict):
        return ""
    database_specific = payload.get("database_specific")
    if isinstance(database_specific, dict):
        severity = _normalize_severity(database_specific.get("severity"))
        if severity:
            return severity
    return ""


def parse_audit(payload: object) -> list[dict]:
    """把 pip-audit JSON 解析为扁平漏洞记录；结构非法抛 ValueError。"""
    if not isinstance(payload, dict):
        raise ValueError("pip-audit 输出不是 JSON 对象")
    dependencies = payload.get("dependencies")
    if not isinstance(dependencies, list):
        raise ValueError("pip-audit 输出缺少 dependencies 数组")

    records: list[dict] = []
    for dependency in dependencies:
        if not isinstance(dependency, dict):
            continue
        package = str(dependency.get("name") or "")
        version = str(dependency.get("version") or "")
        vulnerabilities = dependency.get("vulns") or []
        if not isinstance(vulnerabilities, list):
            continue
        for vulnerability in vulnerabilities:
            if not isinstance(vulnerability, dict):
                continue
            vuln_id = str(vulnerability.get("id") or "")
            if not vuln_id:
                continue
            fix_versions = vulnerability.get("fix_versions") or []
            aliases = vulnerability.get("aliases") or []
            records.append(
                {
                    "id": vuln_id,
                    "package": package,
                    "version": version,
                    "fix_versions": tuple(str(item) for item in fix_versions if item),
                    "aliases": tuple(str(item) for item in aliases if item),
                    "severity": "",
                }
            )
    return records


def resolve_severities(
    vulnerabilities: list[dict],
    *,
    severity_map: dict[str, str] | None = None,
    fetcher=_fetch_osv_severity,
    cache: dict[str, str] | None = None,
) -> int:
    """就地补全每条漏洞的 severity；返回无法解析严重度的条数。"""
    severity_map = severity_map or {}
    cache = {} if cache is None else cache
    unresolved = 0
    for record in vulnerabilities:
        candidates = (record["id"], *record["aliases"])
        resolved = ""
        for candidate in candidates:
            if candidate in severity_map:
                resolved = _normalize_severity(severity_map[candidate])
                if resolved:
                    break
        if not resolved:
            for candidate in candidates:
                if candidate in cache:
                    resolved = cache[candidate]
                else:
                    resolved = _normalize_severity(fetcher(candidate))
                    cache[candidate] = resolved
                if resolved:
                    break
        record["severity"] = resolved
        if not resolved:
            unresolved += 1
    return unresolved


def judge(vulnerabilities: list[dict]) -> list[str]:
    """E-H2 判定：返回阻断码清单（空表示通过）。"""
    codes: list[str] = []
    for record in vulnerabilities:
        severity = record.get("severity") or ""
        if severity == "critical":
            codes.append(f"E-H2_critical_vuln:{record['id']}")
        elif severity == "high" and record.get("fix_versions"):
            codes.append(f"E-H2_high_fixable:{record['id']}")
    return codes


def _run_pip_audit(requirements: Path, out_path: Path) -> bool:
    """运行 pip-audit 落 JSON；返回是否成功产出文件（pip-audit 有漏洞时 rc=1 属预期）。"""
    command = [
        sys.executable,
        "-m",
        "pip_audit",
        "-r",
        str(requirements),
        "-f",
        "json",
        "-o",
        str(out_path),
        "--progress-spinner",
        "off",
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True)
    except OSError as exc:
        print(f"错误：无法启动 pip-audit：{exc}", file=sys.stderr)
        return False
    if not out_path.exists():
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else "无输出"
        print(f"错误：pip-audit 未产出 JSON（rc={completed.returncode}）：{tail}", file=sys.stderr)
        return False
    return True


def main(argv=None, *, fetcher=_fetch_osv_severity) -> int:
    parser = argparse.ArgumentParser(
        prog="dep_audit_gate", description="GR-L2-004 依赖漏洞门禁（E-H2）"
    )
    parser.add_argument(
        "--requirements", default=DEFAULT_REQUIREMENTS, help="requirements.txt 路径（默认当前目录）"
    )
    parser.add_argument("--audit-json", default=None, help="复用已生成的 pip-audit JSON（离线）")
    parser.add_argument("--severity-map", default=None, help="离线/测试用 severity 覆盖表（JSON）")
    parser.add_argument(
        "--allow-unknown-severity",
        action="store_true",
        help="严重度无法解析时降级为告警而非 fail-closed",
    )
    args = parser.parse_args(argv)

    severity_map: dict[str, str] = {}
    if args.severity_map:
        try:
            loaded = json.loads(Path(args.severity_map).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"错误：读取 severity-map 失败：{exc}", file=sys.stderr)
            return 2
        if not isinstance(loaded, dict):
            print("错误：severity-map 必须是 JSON 对象", file=sys.stderr)
            return 2
        severity_map = {str(key): str(value) for key, value in loaded.items()}

    if args.audit_json:
        audit_path = Path(args.audit_json)
        if not audit_path.exists():
            print(f"错误：audit JSON 不存在：{audit_path}", file=sys.stderr)
            return 2
        payload_text = audit_path.read_text(encoding="utf-8")
    else:
        requirements = Path(args.requirements)
        if not requirements.exists():
            print(f"错误：requirements 不存在：{requirements}", file=sys.stderr)
            return 2
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir) / "pip-audit.json"
            if not _run_pip_audit(requirements, tmp_path):
                return 2
            payload_text = tmp_path.read_text(encoding="utf-8")

    try:
        payload = json.loads(payload_text)
        vulnerabilities = parse_audit(payload)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"错误：pip-audit 输出不可解析：{exc}", file=sys.stderr)
        return 2

    unresolved = resolve_severities(vulnerabilities, severity_map=severity_map, fetcher=fetcher)
    codes = judge(vulnerabilities)

    if vulnerabilities:
        print(f"依赖漏洞：{len(vulnerabilities)} 条")
        for record in vulnerabilities:
            fix = ",".join(record["fix_versions"]) or "无修复版本"
            print(
                f"  {record['package']} {record['version']}  {record['id']}"
                f"  severity={record['severity'] or '未知'}  fix={fix}"
            )
    else:
        print("依赖漏洞：0 条")

    if unresolved and not args.allow_unknown_severity:
        print(
            f"GR-L2-004 FAIL(fail-closed)：{unresolved} 条漏洞严重度无法解析，需人工核查"
            "（确认后可用 --allow-unknown-severity 降级为告警）",
            file=sys.stderr,
        )
        return 2
    if unresolved:
        print(f"告警：{unresolved} 条漏洞严重度无法解析，已按 --allow-unknown-severity 放行")

    if codes:
        print("GR-L2-004 FAIL：存在阻断级依赖漏洞：", file=sys.stderr)
        for code in codes:
            print(f"  {code}", file=sys.stderr)
        return 1

    print("GR-L2-004 OK：无 CRITICAL 漏洞，无 HIGH 且有修复版本的漏洞")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
