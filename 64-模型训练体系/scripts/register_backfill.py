"""7 域只读反向登记（P0-T5）。

纪律（SPEC C26 / Plan T5）：
- **只读**：对 7 个应用域只做 open("r") 与 stat，不写、不改 mtime；
- 只写 64 自己的 `registry/` 与 `docs/reports/`；
- 运行前后对扫描到的文件做 sha256 + mtime 快照对比，不一致即判失败；
- 产物缺失**只登记缺口**，绝不臆造 model_id 或指标。

覆盖率四维（P0 粗粒度，按产物中是否出现相关字段判定）：
manifest / split / calibration / gate。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from importlib import util as import_util
from pathlib import Path
from typing import Any, Iterable, Sequence

BASE = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE.parent
DEFAULT_REGISTRY = BASE / "registry" / "model_registry.json"
DEFAULT_REPORT = BASE / "docs" / "reports" / "coverage_report.json"

DOMAIN_SPECS: dict[str, dict[str, Any]] = {
    "29": {
        "tier": 1,
        "patterns": [
            ("manifest", "29-事件驱动策略系统/models*/**/model_manifest.json"),
        ],
    },
    "23": {
        "tier": 1,
        "patterns": [
            ("gate", "23-*/dreambuddy_evolution/data/promotion_gate_report.json"),
            ("manifest", "23-*/dreambuddy_evolution/data/*.training_report.json"),
        ],
    },
    "40": {
        "tier": 3,
        "patterns": [("manifest", "40-*/p5_model_status.json")],
    },
    "11": {
        "tier": 2,
        "patterns": [("manifest", "11-*/scripts/memory_l4/bcrm2/*.json")],
    },
    "14": {
        "tier": 2,
        "patterns": [
            ("manifest", "14-*/data/*models*/*.json"),
            ("artifact", "14-*/data/*models*/*.pt"),
        ],
    },
    "34": {
        "tier": 3,
        "patterns": [
            ("manifest", "34-*/eval-results/*.json"),
            ("artifact", "34-*/l1_case_store.jsonl"),
        ],
    },
    "48": {
        "tier": 3,
        "patterns": [("manifest", "48-*/experiments/*/*.json")],
    },
}

SPLIT_TOKENS = ("data_window", "split", "walk_forward", "embargo")
CALIBRATION_TOKENS = ("calibrat", "threshold", "isotonic", "platt")
GATE_TOKENS = ("gate", "promotion", "live_allowed", "shadow_allowed")


def _load_local(module_name: str, relpath: str):
    path = BASE / relpath
    if not path.is_file():
        raise FileNotFoundError(f"模块不存在: {path}")
    spec = import_util.spec_from_file_location(module_name, path)
    module = import_util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(paths: Iterable[Path]) -> dict[str, list[Any]]:
    """只读快照：路径 → [mtime, sha256]。"""
    result: dict[str, list[Any]] = {}
    for path in sorted({Path(item) for item in paths}):
        if path.is_file():
            result[str(path)] = [path.stat().st_mtime, _sha256(path)]
    return result


def scan_domain(root: Path, domain: str, spec: dict[str, Any]) -> dict:
    artifacts: list[dict] = []
    tokens = ""
    for kind, pattern in spec["patterns"]:
        for path in sorted(root.glob(pattern)):
            if not path.is_file():
                continue
            entry = {
                "kind": kind,
                "path": str(path.relative_to(root)),
                "size": path.stat().st_size,
                "mtime": path.stat().st_mtime,
            }
            if path.suffix in (".json", ".jsonl", ".txt"):
                text = path.read_text(encoding="utf-8", errors="replace")
                entry["sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
                tokens += text.lower()
            artifacts.append(entry)

    coverage = {
        "manifest": any(item["kind"] in ("manifest", "gate") for item in artifacts),
        "split": any(token in tokens for token in SPLIT_TOKENS),
        "calibration": any(token in tokens for token in CALIBRATION_TOKENS),
        "gate": any(token in tokens for token in GATE_TOKENS),
    }
    gaps = [f"缺少 {name} 证据" for name, ok in coverage.items() if not ok]
    if not artifacts:
        gaps.append("未发现任何可用产物（路径可能已迁移）")

    return {
        "domain": domain,
        "tier": spec["tier"],
        "artifact_count": len(artifacts),
        "artifacts": artifacts,
        "coverage": coverage,
        "gaps": gaps,
    }


def build_model_id(domain: str, artifact: dict) -> str:
    parent = Path(artifact["path"]).parent.name
    if parent.startswith(f"{domain}-"):
        # 产物直接放在域根目录，父目录名就是域名本身，去掉重复前缀
        parent = "root"
    return f"{domain}-{parent}"


def register_scans(registry_mod, registry: dict, scans: dict[str, dict]) -> list[str]:
    registered: list[str] = []
    for domain, scan in scans.items():
        if not scan["artifacts"]:
            continue
        # 取最新产物作为当前模型：多个变体并存时，最旧的不代表现状
        primary = max(scan["artifacts"], key=lambda item: item.get("mtime", 0))
        model_id = build_model_id(domain, primary)
        registry_mod.register_model(
            registry,
            model_id,
            manifest_path=primary["path"],
            domain=domain,
            tier=scan["tier"],
        )
        registered.append(model_id)
    return registered


def run_backfill(
    *,
    root: Path | str = REPO_ROOT,
    registry_path: Path | str = DEFAULT_REGISTRY,
    out_path: Path | str | None = DEFAULT_REPORT,
    domains: Sequence[str] | None = None,
    dry_run: bool = False,
) -> dict:
    root_path = Path(root)
    selected = list(domains) if domains else list(DOMAIN_SPECS)
    unknown = [item for item in selected if item not in DOMAIN_SPECS]
    if unknown:
        raise ValueError(f"未配置的域: {unknown}")

    registry_mod = _load_local("db64_registry", "pipeline/registry.py")
    scans = {domain: scan_domain(root_path, domain, DOMAIN_SPECS[domain]) for domain in selected}

    scanned_files: list[Path] = []
    for scan in scans.values():
        scanned_files.extend(root_path / item["path"] for item in scan["artifacts"])
    before = snapshot(scanned_files)

    registry = registry_mod.load_registry(registry_path)
    registered = register_scans(registry_mod, registry, scans)
    warnings = registry_mod.validate_registry(registry)

    if not dry_run:
        registry_mod.save_registry(registry_path, registry)

    after = snapshot(scanned_files)
    readonly_ok = before == after

    covered = [domain for domain, scan in scans.items() if scan["artifacts"]]
    full = [
        domain
        for domain, scan in scans.items()
        if scan["artifacts"] and all(scan["coverage"].values())
    ]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "root": str(root_path),
        "dry_run": dry_run,
        "domains": scans,
        "registered_model_ids": registered,
        "registry_warnings": warnings,
        "summary": {
            "selected_domains": len(selected),
            "covered_domains": len(covered),
            "full_coverage_domains": len(full),
            "gap_count": sum(len(scan["gaps"]) for scan in scans.values()),
            "files_scanned": len(before),
        },
        "readonly": {"unchanged": readonly_ok, "files_checked": len(before)},
    }

    if out_path and not dry_run:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if not readonly_ok:
        changed = sorted(set(before) ^ set(after)) or [
            key for key in before if before[key] != after.get(key)
        ]
        raise RuntimeError(f"只读校验失败，以下文件被改动: {changed[:5]}")

    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="7 域只读反向登记（P0-T5）")
    parser.add_argument("--root", default=str(REPO_ROOT))
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    parser.add_argument("--out", default=str(DEFAULT_REPORT))
    parser.add_argument("--domain", action="append", default=None)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    domains = None if args.all or not args.domain else args.domain
    report = run_backfill(
        root=Path(args.root),
        registry_path=Path(args.registry),
        out_path=Path(args.out) if args.out else None,
        domains=domains,
        dry_run=args.dry_run,
    )
    summary = report["summary"]
    print(
        f"[backfill] covered={summary['covered_domains']}/{summary['selected_domains']} "
        f"full={summary['full_coverage_domains']} gaps={summary['gap_count']} "
        f"readonly_ok={report['readonly']['unchanged']} dry_run={report['dry_run']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
