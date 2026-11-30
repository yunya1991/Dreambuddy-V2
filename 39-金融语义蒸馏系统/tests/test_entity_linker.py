# -*- coding: utf-8 -*-
"""entity_linker 契约测试（SPEC-20261130 §4.6）。"""

import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "entity_linker.py"

UNIVERSE = {
    "version": "test",
    "symbols": {
        "NVDA": {
            "name": "NVIDIA",
            "asset_class": "equity_us",
            "exchange": "NASDAQ",
            "aliases": ["英伟达", "nvidia"],
        },
        "BTC": {
            "name": "Bitcoin",
            "asset_class": "crypto",
            "exchange": "CRYPTO",
            "aliases": ["比特币", "bitcoin"],
        },
        "600519.SH": {
            "name": "贵州茅台",
            "asset_class": "equity_cn",
            "exchange": "SSE",
            "aliases": ["贵州茅台", "茅台"],
        },
    },
}


def load():
    spec = importlib.util.spec_from_file_location("entity_linker_under_test", MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def linker():
    m = load()
    return m.EntityLinker(UNIVERSE)


def test_chinese_alias_maps_to_symbol():
    ents = linker().link("英伟达发布新一代AI芯片")
    assert ents and ents[0]["symbol"] == "NVDA"
    assert ents[0]["confidence"] >= 0.8
    assert ents[0]["asset_class"] == "equity_us"


def test_explicit_cashtag_is_highest_confidence():
    ents = linker().link("$BTC 突破 10 万美元")
    assert ents[0]["symbol"] == "BTC"
    assert ents[0]["confidence"] >= 0.95


def test_a_share_code_suffix():
    ents = linker().link("贵州茅台(600519.SH)发布年报")
    symbols = [e["symbol"] for e in ents]
    assert "600519.SH" in symbols


def test_unknown_uppercase_is_not_symbol():
    # CEO/ATM 不在 universe → 禁止当标的
    assert linker().link("CEO 表示 ATM 机业务增长") == []


def test_multi_entities_and_scope():
    lk = linker()
    ents = lk.link("英伟达与比特币同时大涨")
    symbols = {e["symbol"] for e in ents}
    assert symbols == {"NVDA", "BTC"}
    assert lk.scope_of(ents) == "multi"
    assert lk.scope_of(ents[:1]) == "single"
    assert lk.scope_of([]) == "macro"


def test_missing_universe_fails_open(tmp_path):
    m = load()
    lk = m.EntityLinker.from_path(tmp_path / "missing.json")
    assert lk.link("英伟达发布新品") == []
    assert lk.scope_of([]) == "macro"
