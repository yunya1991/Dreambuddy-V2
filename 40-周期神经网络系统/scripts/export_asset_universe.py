#!/usr/bin/env python3
"""导出 40 域资产宇宙 → config/asset_universe.json

用途：14 域（V15 动态币池）需要知道 40 域研究了哪些资产，但 B-001 禁止跨域 import
Python 模块；`asset_classes.py` 里的 `ASSET_CLASSES` 又含 `dict.fromkeys(...)` 调用，
外部无法用 `ast.literal_eval` 安全求值。故由 40 域自己导出 JSON 产物，下游只读 JSON。

设计要点：
- 同域加载用 `importlib` 按文件路径执行，不使用 sys.path.insert（B-003）
- 产物带 `source_sha256`，下游可据此发现 40 域口径漂移
- 幂等：同样输入两次导出，除 `generated_at` 外逐字节相同

用法：
    python3 40-周期神经网络系统/scripts/export_asset_universe.py [--check]

    --check  只校验现有产物是否与当前 asset_classes.py 一致（退出码 1=过期）
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

DOMAIN_ROOT = Path(__file__).resolve().parent.parent
SOURCE = DOMAIN_ROOT / "asset_classes.py"
TARGET = DOMAIN_ROOT / "config" / "asset_universe.json"
SCHEMA = "asset_universe.v1"


def _load_asset_classes():
    """按文件路径加载 asset_classes.py（同域，等价于普通 import，但不碰 sys.path）。"""
    spec = importlib.util.spec_from_file_location("_asset_classes_40", SOURCE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载 {SOURCE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_payload() -> dict:
    mod = _load_asset_classes()
    classes = getattr(mod, "ASSET_CLASSES", None)
    if not isinstance(classes, dict) or not classes:
        raise RuntimeError("asset_classes.py 未定义 ASSET_CLASSES 或为空")

    normalized: dict[str, dict] = {}
    for name, body in classes.items():
        entry = dict(body)
        members = entry.get("members")
        if isinstance(members, (list, tuple)):
            entry["members"] = list(members)
        normalized[name] = entry

    counts = {
        name: len(entry["members"])
        for name, entry in normalized.items()
        if isinstance(entry.get("members"), list)
    }

    anchors = getattr(mod, "G1_ANCHORS", None)
    if isinstance(anchors, (list, tuple)):
        anchors = list(anchors)

    universe = getattr(mod, "VALIDATION_UNIVERSE", None)
    if isinstance(universe, (list, tuple)):
        universe = list(universe)

    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "source": "40-周期神经网络系统/asset_classes.py",
        "source_sha256": _sha256(SOURCE),
        "classes": normalized,
        "member_counts": counts,
        "g1_anchors": anchors,
        "validation_universe": universe,
    }


def _dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 40 域资产宇宙 JSON")
    parser.add_argument("--check", action="store_true", help="只校验产物是否与源码一致")
    parser.add_argument("--stdout", action="store_true", help="输出到标准输出，不写盘")
    args = parser.parse_args(argv)

    payload = build_payload()

    if args.stdout:
        sys.stdout.write(_dump(payload))
        return 0

    if args.check:
        if not TARGET.exists():
            print(f"CHECK_FAIL 产物不存在: {TARGET}")
            return 1
        existing = json.loads(TARGET.read_text(encoding="utf-8"))
        if existing.get("source_sha256") != payload["source_sha256"]:
            print("CHECK_FAIL source_sha256 不一致：asset_classes.py 已变更，需重新导出")
            return 1
        print(
            f"CHECK_OK schema={existing.get('schema')} crypto={existing['member_counts'].get('crypto')}"
        )
        return 0

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(_dump(payload), encoding="utf-8")
    crypto = payload["member_counts"].get("crypto")
    print(
        f"WROTE {TARGET} schema={SCHEMA} classes={len(payload['classes'])} crypto_members={crypto}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
