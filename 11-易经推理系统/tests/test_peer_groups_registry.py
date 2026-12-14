# -*- coding: utf-8 -*-
"""P0-09 peer_groups 注册表测试（不新增 sys.path.insert）。"""

from force_vector.valuation.peer_groups import (
    load_registry,
    load_validated,
    validate_registry,
)


def test_registry_validates_against_schema():
    registry = load_validated()
    assert registry.schema_version == "1.0"
    assert registry.min_members == 5
    assert registry.peer_groups
    assert validate_registry(registry) == []


def test_leader_belongs_to_members_and_symbols_are_unique():
    registry = load_registry()
    seen = set()
    for group in registry.peer_groups:
        assert group.leader in group.members, group.name
        for symbol in group.members:
            assert symbol not in seen, f"{symbol} duplicated"
            seen.add(symbol)


def test_crypto_group_sizes_reflect_reality():
    registry = load_registry()
    major = registry.by_name["crypto.l1_major"]
    assert major.status() == "ok"
    assert major.member_count == 6

    defi = registry.by_name["crypto.defi"]
    assert defi.status() == "insufficient"
    assert defi.member_count < 5


def test_symbol_lookup_and_pending():
    registry = load_registry()
    assert registry.group_for("btc").name == "crypto.l1_btc"
    assert registry.group_for("ETH").name == "crypto.l1_major"
    assert registry.group_for("NVDA").name == "us.semis"
    assert registry.group_for("XAU").name == "precious_metal.anchor"
    assert registry.group_for("TLT").name == "rates_credit.core"
    assert registry.group_for("ZEC") is None
    pending = registry.pending_for("ZEC")
    assert pending is not None
    assert pending.peer_group == "crypto.l1_privacy"


def test_pending_symbols_never_enter_peer_groups():
    registry = load_registry()
    for item in registry.pending:
        for symbol in item.symbols:
            assert registry.group_for(symbol) is None, symbol
