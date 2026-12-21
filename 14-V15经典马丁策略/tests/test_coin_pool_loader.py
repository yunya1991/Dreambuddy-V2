"""T1 RED：coin_pool_loader 单测（PLAN T1 · SPEC §3 / §5 · P1/P2/P8/P16）。

实现前必须全红（ModuleNotFoundError）。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)

MEMBERS = ["BTC", "ETH", "SOL", "AVAX", "LINK", "ADA", "DOGE", "PEPE", "WIF"]


def _universe(tmp_path: Path, members=None) -> Path:
    p = tmp_path / "asset_universe.json"
    p.write_text(
        json.dumps(
            {
                "schema": "asset_universe.v1",
                "generated_at": "2026-12-21T10:55:00+08:00",
                "source_sha256": "0" * 64,
                "member_counts": {"crypto": len(members or MEMBERS)},
                "classes": {"crypto": {"members": list(members or MEMBERS)}},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return p


def _pool_file(tmp_path: Path, **over) -> Path:
    base = {
        "schema": "v15_coin_pool.v1",
        "as_of_quarter": "2026Q4",
        "generated_at": "2026-12-21T11:00:00+08:00",
        "approved_by": "zhangjiangtao <x@y.com>",
        "approved_commit": "1737872e61",
        "universe": {
            "source": "40-周期神经网络系统/config/asset_universe.json",
            "source_sha256": "0" * 64,
            "declared": 9,
            "tradable": ["BTC", "ETH", "SOL"],
            "dropped": {},
        },
        "filters": {
            "valuation": {"min_v": 0.2, "degraded": []},
            "technical": {"min_conf": 60, "window_days": 20, "phase": "A_skip"},
        },
        "selected": [
            {"coin": "SOL", "rank": 1, "tier": "L1", "V": 0.62},
            {"coin": "BTC", "rank": 2, "tier": "L1", "V": 0.41},
            {"coin": "ETH", "rank": 3, "tier": "L0.5", "V": 0.30},
        ],
        "carried_over": ["ZEC"],
        "pool": ["SOL", "BTC", "ETH", "ZEC"],
        "previous_pool": ["BTC", "ETH"],
        "degraded": [],
        "environment": {"capital_mode": "dynamic", "host": "VM-0-5-ubuntu"},
    }
    base.update(over)
    p = tmp_path / "v15_coin_pool.json"
    p.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    return p


# ① 池文件不存在 → None，且不得因缺池去读 asset_classes.py（P1）
def test_missing_file_returns_none(tmp_path):
    from lib.coin_pool_loader import inspect_coin_pool, load_coin_pool

    missing = tmp_path / "nope.json"
    assert load_coin_pool(missing, _universe(tmp_path), now=NOW) is None

    r = inspect_coin_pool(missing, tmp_path / "no_universe.json", now=NOW)
    assert r.pool == ()
    assert r.reason == "pool_missing"
    # 空池不产生上下文降级噪声
    assert r.context_degraded == ()


# ② schema 错 → None + pool_schema_mismatch（P2）
def test_schema_mismatch(tmp_path):
    from lib.coin_pool_loader import inspect_coin_pool, load_coin_pool

    p = _pool_file(tmp_path, schema="v15_coin_pool.v0")
    assert load_coin_pool(p, _universe(tmp_path), now=NOW) is None
    assert inspect_coin_pool(p, _universe(tmp_path), now=NOW).reason == "pool_schema_mismatch"


# ③ JSON 损坏 → pool_bad_json（P2）
def test_bad_json(tmp_path):
    from lib.coin_pool_loader import inspect_coin_pool, load_coin_pool

    p = tmp_path / "v15_coin_pool.json"
    p.write_text("{not json", encoding="utf-8")
    assert load_coin_pool(p, _universe(tmp_path), now=NOW) is None
    assert inspect_coin_pool(p, _universe(tmp_path), now=NOW).reason == "pool_bad_json"


# ④ pool 元素非字符串 / 重复 → pool_malformed
@pytest.mark.parametrize("bad", [["BTC", 1, "ETH"], ["BTC", "btc", "ETH"], []])
def test_pool_malformed(tmp_path, bad):
    from lib.coin_pool_loader import inspect_coin_pool, load_coin_pool

    p = _pool_file(tmp_path, pool=bad)
    r = inspect_coin_pool(p, _universe(tmp_path), now=NOW)
    assert r.reason == "pool_malformed"
    assert load_coin_pool(p, _universe(tmp_path), now=NOW) is None


# ⑤ 季度超期 → 仍返回池，只打 pool_stale（SPEC §5：不停摆）
def test_stale_quarter_still_usable(tmp_path):
    from lib.coin_pool_loader import inspect_coin_pool, load_coin_pool

    p = _pool_file(tmp_path, as_of_quarter="2026Q3")
    r = inspect_coin_pool(p, _universe(tmp_path), now=NOW)
    assert r.reason is None
    assert "pool_stale" in r.degraded
    assert load_coin_pool(p, _universe(tmp_path), now=NOW) is not None


# ⑥ 返回顺序 == crypto.members 声明序；非 members 币追加尾部；记 universe_order_changed（P8/P16）
def test_order_follows_members_declaration(tmp_path):
    from lib.coin_pool_loader import inspect_coin_pool, load_coin_pool

    p = _pool_file(tmp_path, pool=["ZEC", "SOL", "BTC", "ETH"])
    r = inspect_coin_pool(p, _universe(tmp_path), now=NOW)
    assert r.pool == ("BTC", "ETH", "SOL", "ZEC")
    assert "universe_order_changed" in r.degraded
    assert load_coin_pool(p, _universe(tmp_path), now=NOW).pool == ("BTC", "ETH", "SOL", "ZEC")


# ⑥b 顺序已合规时不产生 universe_order_changed
def test_order_already_declared_is_quiet(tmp_path):
    from lib.coin_pool_loader import inspect_coin_pool

    p = _pool_file(tmp_path, pool=["BTC", "ETH", "SOL"])
    r = inspect_coin_pool(p, _universe(tmp_path), now=NOW)
    assert r.pool == ("BTC", "ETH", "SOL")
    assert r.degraded == ()


# ⑦ 池级 degraded 以 pool: 前缀并入运行期 context（P1-6）
def test_context_degraded_prefixed(tmp_path):
    from lib.coin_pool_loader import inspect_coin_pool

    p = _pool_file(
        tmp_path,
        as_of_quarter="2026Q3",
        pool=["BTC", "ETH", "SOL", "ZEC"],
        carried_over=["ZEC"],
        degraded=["carried_over_unverified"],
    )
    r = inspect_coin_pool(p, _universe(tmp_path), now=NOW)
    assert r.context_degraded == ("pool:pool_stale", "pool:carried_over_unverified")
    # 原始码不带前缀，便于日志检索
    assert "pool_stale" in r.degraded


# ⑧ 交接字段原样透传（审计用，不参与排序）
def test_passthrough_fields(tmp_path):
    from lib.coin_pool_loader import load_coin_pool

    p = _pool_file(tmp_path)
    pool = load_coin_pool(p, _universe(tmp_path), now=NOW)
    assert pool.as_of_quarter == "2026Q4"
    assert pool.selected == ("SOL", "BTC", "ETH")
    assert pool.carried_over == ("ZEC",)
    assert pool.generated_at == "2026-12-21T11:00:00+08:00"


# ⑨ 美股观察池：只解析、不入 pool（A27/A28）
def test_watchlist_parsed_but_never_enters_pool(tmp_path):
    from lib.coin_pool_loader import load_coin_pool

    p = _pool_file(
        tmp_path,
        watchlist=[
            {"coin": "NVDA", "asset_class": "us_stock", "rank": 1, "tech_conf": 78},
            {"coin": "AMD", "asset_class": "us_stock", "rank": 2, "tech_conf": 61},
        ],
    )
    pool = load_coin_pool(p, _universe(tmp_path), now=NOW)
    assert pool.watchlist == ("NVDA", "AMD")
    assert "NVDA" not in pool.pool
    assert "AMD" not in pool.pool


def test_watchlist_defaults_empty(tmp_path):
    from lib.coin_pool_loader import load_coin_pool

    pool = load_coin_pool(_pool_file(tmp_path), _universe(tmp_path), now=NOW)
    assert pool.watchlist == ()
