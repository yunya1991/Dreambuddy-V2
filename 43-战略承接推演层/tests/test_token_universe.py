# -*- coding: utf-8 -*-
"""P1-1：43 逐币宏观因子币种池（与 11 BCRM2.0 共享池对齐，运行时不复制名单）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension import token_universe as tu  # noqa: E402


def _write_registry(path: Path, tokens):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": 1, "tokens": tokens}, ensure_ascii=False), encoding="utf-8"
    )


def _write_artifact(path: Path, symbols, fallback_symbols=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": "bcrm2_universe.v1",
                "symbols": symbols,
                "fallback_symbols": fallback_symbols or [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_assets_category_to_asset_class(tmp_path):
    """registry category → 43 资产类映射（crypto/stock/metal）。"""
    registry = tmp_path / "token_registry.json"
    _write_registry(
        registry,
        [
            {"symbol": "AAA", "category": "crypto", "enabled": True},
            {"symbol": "BBB", "category": "stock", "enabled": True},
            {"symbol": "CCC", "category": "metal", "enabled": True},
            {"symbol": "DDD", "enabled": True},
        ],
    )
    snap = tu.TokenUniverse(registry_path=registry, artifact_path=tmp_path / "missing.json").load()
    assert snap["assets"]["AAA"]["asset_class"] == "crypto_usdt"
    assert snap["assets"]["BBB"]["asset_class"] == "us_stock"
    assert snap["assets"]["CCC"]["asset_class"] == "precious_metal"
    assert snap["assets"]["DDD"]["asset_class"] == "unknown"


def test_reads_live_registry_enabled_symbols(tmp_path):
    """主源为 11 实时共享池：仅 enabled、大写、去重保序，不出现硬编码名单。"""
    registry = tmp_path / "token_registry.json"
    _write_registry(
        registry,
        [
            {"symbol": "foo", "enabled": True},
            {"symbol": "BAR", "enabled": True},
            {"symbol": "DISABLED", "enabled": False},
            {"symbol": "foo", "enabled": True},
        ],
    )
    u = tu.TokenUniverse(
        registry_path=registry, artifact_path=tmp_path / "missing.json", ttl_seconds=28800
    )
    snap = u.load()
    assert snap["symbols"] == ["FOO", "BAR"]
    assert snap["source"] == "11-token-registry"
    assert snap["count"] == 2


def test_falls_back_to_artifact_symbols(tmp_path):
    """registry 缺失 → 读 P1-0 产物 symbols。"""
    artifact = tmp_path / "bcrm2_universe.json"
    _write_artifact(artifact, ["AAA", "BBB"])
    u = tu.TokenUniverse(
        registry_path=tmp_path / "nope.json", artifact_path=artifact, ttl_seconds=28800
    )
    snap = u.load()
    assert snap["symbols"] == ["AAA", "BBB"]
    assert snap["source"] == "11-bcrm2-universe-artifact"


def test_falls_back_to_artifact_default_symbols(tmp_path):
    """registry 缺失且产物 symbols 为空 → 用 11 default fallback_symbols。"""
    artifact = tmp_path / "bcrm2_universe.json"
    _write_artifact(artifact, [], ["CCC", "DDD"])
    u = tu.TokenUniverse(
        registry_path=tmp_path / "nope.json", artifact_path=artifact, ttl_seconds=28800
    )
    snap = u.load()
    assert snap["symbols"] == ["CCC", "DDD"]
    assert snap["source"] == "11-polling-trader-default-coins"


def test_unavailable_is_fail_open_empty(tmp_path):
    """所有来源缺失 → 返回空池 + unavailable，不抛异常、不猜默认值。"""
    u = tu.TokenUniverse(
        registry_path=tmp_path / "nope.json",
        artifact_path=tmp_path / "nope2.json",
        ttl_seconds=28800,
    )
    snap = u.load()
    assert snap["symbols"] == []
    assert snap["source"] == "unavailable"
    assert snap["error"]


def test_cache_within_ttl_and_force_refresh(tmp_path):
    """8h 内命中缓存不重复读盘；force=True 立即刷新并标记变更。"""
    registry = tmp_path / "token_registry.json"
    _write_registry(registry, [{"symbol": "AAA", "enabled": True}])
    u = tu.TokenUniverse(
        registry_path=registry, artifact_path=tmp_path / "missing.json", ttl_seconds=28800
    )
    first = u.load()
    assert first["from_cache"] is False

    _write_registry(registry, [{"symbol": "BBB", "enabled": True}])
    cached = u.load()
    assert cached["symbols"] == ["AAA"]
    assert cached["from_cache"] is True

    refreshed = u.load(force=True)
    assert refreshed["symbols"] == ["BBB"]
    assert refreshed["from_cache"] is False
    assert refreshed["changed"] is True


def test_zero_ttl_refreshes_each_call(tmp_path):
    registry = tmp_path / "token_registry.json"
    _write_registry(registry, [{"symbol": "AAA", "enabled": True}])
    u = tu.TokenUniverse(
        registry_path=registry, artifact_path=tmp_path / "missing.json", ttl_seconds=0
    )
    u.load()
    _write_registry(registry, [{"symbol": "BBB", "enabled": True}])
    snap = u.load()
    assert snap["symbols"] == ["BBB"]


def test_default_paths_match_11_shared_pool():
    """默认路径下 43 读到的池与 11 registry（enabled）逐币一致。"""
    registry = tu.DEFAULT_REGISTRY_PATH
    if not registry.exists():
        pytest.skip("11 共享池文件不在本机")
    raw = json.loads(registry.read_text(encoding="utf-8"))
    expected = [
        str(t.get("symbol", "")).strip().upper()
        for t in raw.get("tokens", [])
        if isinstance(t, dict) and t.get("enabled", True) and str(t.get("symbol", "")).strip()
    ]
    snap = tu.get_universe(force=True)
    assert snap["symbols"] == expected
    assert snap["source"] == "11-token-registry"


def test_universe_module_singleton_cache():
    """模块级单例：连续调用命中缓存（不再读盘）。"""
    first = tu.get_universe(force=True)
    second = tu.get_universe()
    assert second["from_cache"] is True
    assert second["symbols"] == first["symbols"]
