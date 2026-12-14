# -*- coding: utf-8 -*-
"""peer_groups — 估值可比组注册表（P0-09）。

层级：asset_class（40 注册表）→ peer_group（估值可比组）→ symbol。
注册表数据落在 `40-周期神经网络系统/config/peer_groups.json`，本模块只读。
未登记 40 资产注册表的标的进入 `pending_registration`，不得进入估值池。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

_SCHEMA_VERSION = "1.0"

# valuation/ → force_vector → memory_l4 → scripts → 11-易经推理系统 → repo
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.normpath(os.path.join(_THIS_DIR, "..", "..", "..", "..", ".."))
_DEFAULT_PATH = os.path.join(
    _REPO_ROOT, "40-周期神经网络系统", "config", "peer_groups.json"
)


@dataclass(frozen=True)
class PeerGroup:
    name: str
    asset_class: str
    leader: str
    members: Tuple[str, ...]
    note: str = ""

    @property
    def member_count(self) -> int:
        return len(self.members)

    def status(self, min_members: int = 5) -> str:
        return "ok" if self.member_count >= int(min_members) else "insufficient"


@dataclass(frozen=True)
class PendingGroup:
    peer_group: str
    symbols: Tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class Registry:
    schema_version: str
    updated_at: str
    source_of_truth: str
    min_members: int
    peer_groups: Tuple[PeerGroup, ...]
    pending: Tuple[PendingGroup, ...]
    by_name: Mapping[str, PeerGroup]
    by_symbol: Mapping[str, PeerGroup]

    def group_for(self, symbol: str) -> Optional[PeerGroup]:
        return self.by_symbol.get((symbol or "").upper())

    def pending_for(self, symbol: str) -> Optional[PendingGroup]:
        target = (symbol or "").upper()
        for item in self.pending:
            if target in item.symbols:
                return item
        return None


def registry_path() -> str:
    return os.environ.get("PEER_GROUPS_PATH") or _DEFAULT_PATH


def _dedupe(items: Iterable[str]) -> Tuple[str, ...]:
    seen = set()
    out: List[str] = []
    for item in items:
        value = str(item or "").strip().upper()
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return tuple(out)


def load_registry(path: Optional[str] = None) -> Registry:
    actual = path or registry_path()
    with open(actual, encoding="utf-8") as handle:
        payload = json.load(handle)

    groups: List[PeerGroup] = []
    for raw in payload.get("peer_groups") or []:
        members = _dedupe(raw.get("members") or [])
        leader = str(raw.get("leader") or "").strip().upper()
        groups.append(
            PeerGroup(
                name=str(raw.get("name") or "").strip(),
                asset_class=str(raw.get("asset_class") or "").strip(),
                leader=leader,
                members=members,
                note=str(raw.get("note") or ""),
            )
        )

    pending: List[PendingGroup] = []
    for raw in payload.get("pending_registration") or []:
        pending.append(
            PendingGroup(
                peer_group=str(raw.get("peer_group") or "").strip(),
                symbols=_dedupe(raw.get("symbols") or []),
                reason=str(raw.get("reason") or ""),
            )
        )

    by_name = {group.name: group for group in groups}
    by_symbol: Dict[str, PeerGroup] = {}
    for group in groups:
        for symbol in group.members:
            by_symbol.setdefault(symbol, group)

    return Registry(
        schema_version=str(payload.get("schema_version") or _SCHEMA_VERSION),
        updated_at=str(payload.get("updated_at") or ""),
        source_of_truth=str(payload.get("source_of_truth") or ""),
        min_members=int(payload.get("min_members") or 5),
        peer_groups=tuple(groups),
        pending=tuple(pending),
        by_name=by_name,
        by_symbol=by_symbol,
    )


def validate_registry(registry: Registry) -> List[str]:
    """返回错误列表；空列表表示通过。"""
    errors: List[str] = []
    names = set()
    seen_symbols: Dict[str, str] = {}

    if registry.schema_version.split(".")[0] != _SCHEMA_VERSION.split(".")[0]:
        errors.append(f"schema_version 不兼容: {registry.schema_version}")

    for group in registry.peer_groups:
        if not group.name:
            errors.append("peer_group 缺少 name")
        if group.name in names:
            errors.append(f"peer_group 重名: {group.name}")
        names.add(group.name)

        if not group.asset_class:
            errors.append(f"{group.name}: 缺少 asset_class")
        if not group.members:
            errors.append(f"{group.name}: members 为空")
        if group.leader and group.leader not in group.members:
            errors.append(f"{group.name}: leader={group.leader} 不在 members 内")

        for symbol in group.members:
            if symbol in seen_symbols:
                errors.append(
                    f"symbol {symbol} 同时属于 {seen_symbols[symbol]} 与 {group.name}"
                )
            seen_symbols[symbol] = group.name

    for item in registry.pending:
        for symbol in item.symbols:
            if symbol in seen_symbols:
                errors.append(f"pending symbol {symbol} 已出现在 peer_group {seen_symbols[symbol]}")
            if not item.reason:
                errors.append(f"pending {symbol}: 缺少 reason")

    return errors


def load_validated(path: Optional[str] = None) -> Registry:
    registry = load_registry(path)
    errors = validate_registry(registry)
    if errors:
        raise ValueError("peer_groups 注册表校验失败: " + "; ".join(errors))
    return registry


__all__ = [
    "PeerGroup",
    "PendingGroup",
    "Registry",
    "load_registry",
    "load_validated",
    "registry_path",
    "validate_registry",
]
