"""T4 RED：动态币池接线与回归（P1/P4/P8/P9/P14）。

- P1：池文件缺失 → 走 env，行为与今天一致
- P8：池存在 + mode=off → 遍历顺序 == 池的 members 声明序
- P9：per_coin_budget 与池大小无关
- P4：持仓币未入选 → 仍在池内（不漏管）
- P14：``rank`` 不出现在排序/预算任何读取路径（AST 断言）
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]

MEMBERS = ["BTC", "ETH", "SOL", "ADA", "LINK"]


@pytest.fixture(autouse=True)
def _no_machine_allowlist(monkeypatch):
    """池/env 优先级用例不受本机 config/.env 的 V15_COIN_ALLOWLIST 影响。

    白名单一旦非空会短路所有回落链路，机器级配置不应污染这些用例；
    白名单自身的行为由下方 test_allowlist_* 用例显式设置 env 覆盖。
    """
    monkeypatch.delenv("V15_COIN_ALLOWLIST", raising=False)


def _pool_file(tmp_path: Path, pool, selected=None) -> Path:
    p = tmp_path / "v15_coin_pool.json"
    p.write_text(
        json.dumps(
            {
                "schema": "v15_coin_pool.v1",
                "as_of_quarter": "2026Q4",
                "generated_at": "2026-12-21T11:00:00+08:00",
                "selected": selected or [{"coin": c, "rank": i + 1} for i, c in enumerate(pool)],
                "carried_over": [],
                "pool": pool,
                "degraded": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return p


def _universe(tmp_path: Path, members=None) -> Path:
    p = tmp_path / "asset_universe.json"
    p.write_text(
        json.dumps(
            {
                "schema": "asset_universe.v1",
                "classes": {"crypto": {"members": list(members or MEMBERS)}},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return p


# ── P1：池缺失 → env 生效，行为与今天一致 ─────────────────────────────
def test_pool_missing_falls_back_to_env(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_COINS", "btc,eth")
    out = load_coins_with_override("V15_COINS", ["SOL"], pool_path=tmp_path / "nope.json")
    assert out == ["BTC", "ETH"]


# ── 优先级：池 > env ────────────────────────────────────────────────────
def test_pool_wins_over_env(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_COINS", "DOGE")
    monkeypatch.setenv("V15_ASSET_UNIVERSE_PATH", str(_universe(tmp_path)))
    p = _pool_file(tmp_path, ["BTC", "ETH", "SOL"])
    assert load_coins_with_override("V15_COINS", ["XRP"], pool_path=p) == ["BTC", "ETH", "SOL"]


# ── 池损坏 → 继续回落 env（P2 的接线侧）────────────────────────────────
def test_bad_pool_falls_back_to_env(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_COINS", "BTC")
    bad = tmp_path / "v15_coin_pool.json"
    bad.write_text("{broken", encoding="utf-8")
    assert load_coins_with_override("V15_COINS", ["SOL"], pool_path=bad) == ["BTC"]


# ── P8：池顺序 == members 声明序 ───────────────────────────────────────
def test_pool_order_follows_members(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_ASSET_UNIVERSE_PATH", str(_universe(tmp_path)))
    p = _pool_file(tmp_path, ["LINK", "SOL", "BTC"], selected=[{"coin": "LINK", "rank": 1}])
    assert load_coins_with_override("V15_COINS", ["X"], pool_path=p) == ["BTC", "SOL", "LINK"]


def test_iterate_coins_off_mode_returns_pool_order(tmp_path, monkeypatch):
    import v15_trader

    monkeypatch.setattr(v15_trader, "V15_SELECT_MODE", "off")
    monkeypatch.setattr(v15_trader, "V15_VALUATION_RANK_ENABLED", False)
    monkeypatch.setattr(v15_trader, "COINS", ["BTC", "ETH", "SOL"])
    v15_trader._reset_select_context()
    assert v15_trader._iterate_coins() == ["BTC", "ETH", "SOL"]


# ── P9：per_coin_budget 与池大小无关 ───────────────────────────────────
def test_per_coin_budget_independent_of_pool_size(monkeypatch):
    import capital_manager as cm

    kwargs = {"symbol": "BTC", "available_budget": 600.0, "pos_count_override": 2}
    monkeypatch.setattr(cm, "FILTERED_COINS", ["BTC", "ETH", "SOL"])
    monkeypatch.setattr(cm, "V15CT_COINS", ["BTC", "ETH", "SOL"])
    small = cm.calculate_per_coin_allocation(**kwargs)["per_coin_budget"]

    monkeypatch.setattr(cm, "FILTERED_COINS", [f"C{i}" for i in range(20)])
    monkeypatch.setattr(cm, "V15CT_COINS", [f"C{i}" for i in range(20)])
    big = cm.calculate_per_coin_allocation(**kwargs)["per_coin_budget"]

    assert small == pytest.approx(big)


# ── P4：持仓币未入选 → 仍在池内 ────────────────────────────────────────
def test_held_coin_not_selected_still_in_pool(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_ASSET_UNIVERSE_PATH", str(_universe(tmp_path, MEMBERS + ["ZEC"])))
    p = _pool_file(tmp_path, ["BTC", "ETH", "SOL", "ZEC"], selected=[{"coin": "BTC", "rank": 1}])
    out = load_coins_with_override("V15_COINS", ["X"], pool_path=p)
    assert "ZEC" in out  # 持仓币（未入选 selected）永不被剔除
    assert out == ["BTC", "ETH", "SOL", "ZEC"]


# ── P14：rank 禁止进入排序/预算路径（AST）───────────────────────────────
def _forbidden_rank_hits(path: Path, func_names=()) -> list:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    hits = []

    def scan(node):
        for sub in ast.walk(node):
            if isinstance(sub, ast.Attribute) and sub.attr == "rank":
                hits.append(f"{path.name}:{getattr(sub, 'lineno', '?')} .rank")
            if isinstance(sub, ast.Subscript):
                sl = sub.slice
                if isinstance(sl, ast.Constant) and sl.value == "rank":
                    hits.append(f"{path.name}:{sub.lineno} ['rank']")
            if isinstance(sub, ast.Name) and sub.id == "rank":
                hits.append(f"{path.name}:{sub.lineno} name=rank")

    if func_names:
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and fn.name in func_names:
                scan(fn)
    else:
        scan(tree)
    return hits


def test_rank_not_consumed_anywhere():
    assert _forbidden_rank_hits(BASE_DIR / "lib" / "coin_ranker.py") == []
    assert (
        _forbidden_rank_hits(
            BASE_DIR / "core" / "v15_trader.py",
            func_names=("_iterate_coins", "_select_budget_multiplier", "_build_select_context"),
        )
        == []
    )


def test_coin_pool_object_has_no_rank_field():
    from lib.coin_pool_loader import CoinPool

    assert not any("rank" in f for f in CoinPool.__dataclass_fields__)


# ── A28：美股观察池禁止进入下单链路 ────────────────────────────────────
def _pool_file_with_watchlist(tmp_path: Path) -> Path:
    p = _pool_file(tmp_path, ["BTC", "ETH", "SOL"])
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw["watchlist"] = [
        {"coin": "NVDA", "asset_class": "us_stock", "rank": 1},
        {"coin": "AMD", "asset_class": "us_stock", "rank": 2},
    ]
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return p


def test_watchlist_never_enters_trading_coins(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_ASSET_UNIVERSE_PATH", str(_universe(tmp_path)))
    p = _pool_file_with_watchlist(tmp_path)
    assert load_coins_with_override("V15_COINS", ["X"], pool_path=p) == ["BTC", "ETH", "SOL"]


# ── 显式白名单 V15_COIN_ALLOWLIST：交易上限，优先于季度池 ────────────────
def test_allowlist_overrides_pool(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_COIN_ALLOWLIST", "btc, eth ,uni")
    monkeypatch.setenv("V15_ASSET_UNIVERSE_PATH", str(_universe(tmp_path)))
    p = _pool_file(tmp_path, ["BTC", "ETH", "SOL"])
    assert load_coins_with_override("V15_COINS", ["XRP"], pool_path=p) == ["BTC", "ETH", "UNI"]


def test_allowlist_dedupes_and_keeps_order(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_COIN_ALLOWLIST", "BTC,BTC,ETH")
    assert load_coins_with_override("V15_COINS", ["SOL"], pool_path=tmp_path / "nope.json") == [
        "BTC",
        "ETH",
    ]


def test_blank_allowlist_falls_back_to_pool(tmp_path, monkeypatch):
    from lib.token_pool_loader import load_coins_with_override

    monkeypatch.setenv("V15_COIN_ALLOWLIST", " , ")
    monkeypatch.setenv("V15_ASSET_UNIVERSE_PATH", str(_universe(tmp_path)))
    p = _pool_file(tmp_path, ["BTC", "ETH", "SOL"])
    assert load_coins_with_override("V15_COINS", ["X"], pool_path=p) == ["BTC", "ETH", "SOL"]


def test_allowlist_still_subject_to_martin_risk_filter(monkeypatch):
    """白名单只是上限：OKX 支持性 + 马丁风控仍生效（PEPE 属小市值被剔除）。"""
    import v15_trader

    old = list(v15_trader.COINS)
    monkeypatch.setenv("V15_COIN_ALLOWLIST", "BTC,ETH,PEPE")
    monkeypatch.setattr(v15_trader, "_last_pool_refresh_ts", 0.0)
    try:
        v15_trader.refresh_coin_pool()
        assert "BTC" in v15_trader.COINS
        assert "ETH" in v15_trader.COINS
        assert "PEPE" not in v15_trader.COINS
    finally:
        v15_trader.COINS[:] = old
