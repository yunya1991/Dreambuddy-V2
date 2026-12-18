#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 peer_groups.json 与 40 资产注册表一致（P0-09）。

约束：
  * 不新增 sys.path.insert；用 importlib 按文件路径加载 asset_classes。
  * 只读校验，不修改任何注册表。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_DOMAIN = os.path.dirname(_THIS_DIR)
_ASSET_CLASSES_PATH = os.path.join(_DOMAIN, "asset_classes.py")
_PEER_GROUPS_PATH = os.path.join(_DOMAIN, "config", "peer_groups.json")


def _load_asset_classes():
    spec = importlib.util.spec_from_file_location("dreambuddy_asset_classes", _ASSET_CLASSES_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载 {_ASSET_CLASSES_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def validate(asset_module, payload) -> list[str]:
    errors: list[str] = []
    classes = getattr(asset_module, "ASSET_CLASSES", {})
    symbol_class = getattr(asset_module, "SYMBOL_CLASS", {})

    for raw in payload.get("peer_groups") or []:
        name = str(raw.get("name") or "").strip()
        asset_class = str(raw.get("asset_class") or "").strip()
        leader = str(raw.get("leader") or "").strip().upper()
        members = [str(item).strip().upper() for item in raw.get("members") or []]

        meta = classes.get(asset_class)
        if not meta:
            errors.append(f"{name}: asset_class={asset_class} 不在 40 ASSET_CLASSES")
            continue
        registered = {str(item).upper() for item in meta.get("members") or []}
        missing = sorted(set(members) - registered)
        if missing:
            errors.append(f"{name}: 成员未登记 40 注册表: {missing}")
        if leader and leader not in members:
            errors.append(f"{name}: leader={leader} 不在 members 内")
        if not members:
            errors.append(f"{name}: members 为空")

    for raw in payload.get("pending_registration") or []:
        for symbol in raw.get("symbols") or []:
            key = str(symbol).strip().upper()
            if key in symbol_class:
                errors.append(f"pending {key} 实际上已登记 40 注册表，应移入 peer_group")

    return errors


def main() -> int:
    with open(_PEER_GROUPS_PATH, encoding="utf-8") as handle:
        payload = json.load(handle)
    module = _load_asset_classes()
    errors = validate(module, payload)
    if errors:
        print("peer_groups 校验失败：")
        for item in errors:
            print(f"  - {item}")
        return 1
    print(
        "peer_groups 校验通过："
        f"{len(payload.get('peer_groups') or [])} groups, "
        f"{len(payload.get('pending_registration') or [])} pending groups"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
