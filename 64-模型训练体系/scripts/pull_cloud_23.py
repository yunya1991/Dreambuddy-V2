"""T5b 云端 23 域产物只读拉取。

纪律（CLAUDE.md 代码同步硬约束 + Plan T5b）：
- 只 `scp` 精确文件，**禁止** rsync 整目录；
- 只读：不写云端、不 pull 云端代码、不重启服务；
- 三重校验：拉取前远端清单 → 拉取后本地 sha256 校验 → 拉取后远端清单二次比对；
- 权重/ckpt 只登记「文件名 + sha256 + mtime」，不拉本体。

用法：
    python3 64-模型训练体系/scripts/pull_cloud_23.py            # 正式执行
    python3 64-模型训练体系/scripts/pull_cloud_23.py --dry-run  # 只看远端清单
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

BASE = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE.parent
RUNTIME_DIR = BASE / "runtime" / "cloud_23"
DEFAULT_REPORT = BASE / "docs" / "reports" / "cloud_23_manifest.json"
DEFAULT_HOST = "dreambuddy-luke"
DEFAULT_REMOTE_ROOT = "/home/luke/dreambuddy"

FILE_PATTERNS = (
    "23-*/dreambuddy_evolution/data/promotion_gate_report.json",
    "23-*/dreambuddy_evolution/data/*.training_report.json",
    "23-*/dreambuddy_evolution/data/*gate*.json",
)
CKPT_FIND = "find . -maxdepth 7 -path './23-*' -name '*.pt' -type f"


def _ssh(host: str, command: str, timeout: int = 60) -> str:
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, command],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ssh 失败({proc.returncode}): {proc.stderr.strip()[:300]}")
    return proc.stdout


def parse_manifest(text: str) -> dict[str, dict]:
    """解析远端清单行：`path|sha256|mtime size`。"""
    result: dict[str, dict] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or "|" not in line:
            continue
        path, sha, meta = line.split("|", 2)
        mtime, size = (meta.split() + ["0", "0"])[:2]
        result[path] = {"sha256": sha, "mtime": int(mtime), "size": int(size)}
    return result


def remote_manifest(host: str, remote_root: str, patterns: Sequence[str] = FILE_PATTERNS) -> dict:
    globs = " ".join(f'"{item}"' for item in patterns)
    command = (
        f'cd "{remote_root}" || exit 3; '
        f"for f in {globs}; do "
        '[ -f "$f" ] || continue; '
        "sha=$(sha256sum \"$f\" | awk '{print $1}'); "
        "meta=$(stat -c '%Y %s' \"$f\"); "
        'echo "$f|$sha|$meta"; done'
    )
    return parse_manifest(_ssh(host, command))


def remote_ckpt_inventory(host: str, remote_root: str) -> dict[str, dict]:
    command = (
        f'cd "{remote_root}" || exit 3; '
        f"{CKPT_FIND} | while read -r f; do "
        "sha=$(sha256sum \"$f\" | awk '{print $1}'); "
        "meta=$(stat -c '%Y %s' \"$f\"); "
        'echo "${f#./}|$sha|$meta"; done'
    )
    return parse_manifest(_ssh(host, command, timeout=180))


def _sha256_local(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def diff_manifests(before: dict, after: dict) -> dict:
    """拉取前后远端清单比对：任何新增/消失/改 hash 都视为不稳定。"""
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(
        key
        for key in set(before) & set(after)
        if before[key]["sha256"] != after[key]["sha256"]
        or before[key]["mtime"] != after[key]["mtime"]
    )
    return {
        "stable": not (added or removed or changed),
        "added": added,
        "removed": removed,
        "changed": changed,
    }


def fetch_files(host: str, remote_root: str, manifest: dict, local_root: Path) -> list[dict]:
    records: list[dict] = []
    for relpath, meta in sorted(manifest.items()):
        target = local_root / relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                "scp",
                "-q",
                "-p",
                "-o",
                "BatchMode=yes",
                f"{host}:{remote_root}/{relpath}",
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"scp 失败 {relpath}: {proc.stderr.strip()[:200]}")
        actual = _sha256_local(target)
        try:
            local_ref = str(target.relative_to(REPO_ROOT))
        except ValueError:
            # 允许把产物落到仓库外（测试或临时目录），此时记绝对路径
            local_ref = str(target)
        records.append(
            {
                "path": relpath,
                "local_path": local_ref,
                "remote_sha256": meta["sha256"],
                "local_sha256": actual,
                "verified": actual == meta["sha256"],
                "mtime": meta["mtime"],
                "size": meta["size"],
            }
        )
    return records


def run(
    *,
    host: str = DEFAULT_HOST,
    remote_root: str = DEFAULT_REMOTE_ROOT,
    local_root: Path = RUNTIME_DIR,
    out_path: Path | None = DEFAULT_REPORT,
    dry_run: bool = False,
) -> dict:
    before = remote_manifest(host, remote_root)
    ckpt = remote_ckpt_inventory(host, remote_root)

    records: list[dict] = []
    if not dry_run and before:
        records = fetch_files(host, remote_root, before, local_root)

    after = remote_manifest(host, remote_root)
    stability = diff_manifests(before, after)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "host": host,
        "remote_root": remote_root,
        "dry_run": dry_run,
        "file_count": len(before),
        "files": records,
        "ckpt_inventory": [{"path": key, **value} for key, value in sorted(ckpt.items())],
        "remote_stability": stability,
        "all_verified": all(item["verified"] for item in records) if records else None,
        "notes": [
            "ckpt 只登记清单，不拉本体（体积大且 P0 只需可追溯锚点）",
            "禁止 rsync 整目录；本脚本仅精确 scp 清单内文件",
        ],
    }

    if out_path and not dry_run:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T5b 云端 23 域产物只读拉取")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--remote-root", default=DEFAULT_REMOTE_ROOT)
    parser.add_argument("--out", default=str(DEFAULT_REPORT))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    report = run(
        host=args.host,
        remote_root=args.remote_root,
        out_path=Path(args.out) if args.out else None,
        dry_run=args.dry_run,
    )
    print(
        f"[cloud23] files={report['file_count']} ckpt={len(report['ckpt_inventory'])} "
        f"verified={report['all_verified']} stable={report['remote_stability']['stable']} "
        f"dry_run={report['dry_run']}"
    )
    return 0 if report["remote_stability"]["stable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
