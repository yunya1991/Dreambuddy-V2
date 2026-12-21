"""T2/T3 RED：scripts/refresh_coin_pool.py 漏斗与闸门单测。

覆盖 PLAN T2（R1–R5 纯函数 + dry-run 差异）与部分 P3/P4/P16/P17。
实现前必须全红（模块不存在）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPT = BASE_DIR / "scripts" / "refresh_coin_pool.py"

_spec = importlib.util.spec_from_file_location("refresh_coin_pool", SCRIPT)
rc = importlib.util.module_from_spec(_spec)
sys.modules["refresh_coin_pool"] = rc  # dataclass 需要模块已注册
_spec.loader.exec_module(rc)

MEMBERS = ["BTC", "ETH", "SOL", "AVAX", "LINK", "ADA", "DOGE", "PEPE", "WIF", "ZEC"]


def _universe(tmp_path: Path, members=None, schema="asset_universe.v1", stocks=None) -> Path:
    classes = {"crypto": {"members": list(members or MEMBERS)}}
    if stocks is not None:
        classes["us_stock"] = {"members": list(stocks)}
    p = tmp_path / "asset_universe.json"
    p.write_text(
        json.dumps(
            {
                "schema": schema,
                "generated_at": "2026-12-21T10:55:00+08:00",
                "source_sha256": "a" * 64,
                "member_counts": {"crypto": len(members or MEMBERS)},
                "classes": classes,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return p


def _val_view(rows):
    """构造 valuation_reader.ValuationView（tier/V 映射）。"""
    from lib.valuation_reader import CoinValuation, ValuationView

    coins = {c: CoinValuation(c, t, v, None) for c, t, v in rows}
    return ValuationView(coins=coins)


# ── T2.1 宽池读取与漂移（P13）──────────────────────────────────────────
def test_load_universe_ok(tmp_path):
    u_path = _universe(tmp_path)
    classes = tmp_path / "asset_classes.py"
    classes.write_text("# exported from this\n", encoding="utf-8")
    import os

    os.utime(classes, (1_700_000_000, 1_700_000_000))
    u = rc.load_universe(u_path, classes)
    assert u.members == tuple(MEMBERS)
    assert u.degraded == ()


def test_load_universe_stale_when_source_newer(tmp_path):
    classes = tmp_path / "asset_classes.py"
    classes.write_text("# members edited after export\n", encoding="utf-8")
    u_path = _universe(tmp_path)
    # 让 asset_classes.py 明显新于导出产物
    import os

    os.utime(u_path, (1_700_000_000, 1_700_000_000))
    os.utime(classes, (1_800_000_000, 1_800_000_000))
    u = rc.load_universe(u_path, classes)
    assert "universe_stale" in u.degraded


def test_load_universe_missing(tmp_path):
    u = rc.load_universe(tmp_path / "nope.json", tmp_path / "asset_classes.py")
    assert u.members == ()
    assert "universe_stale" in u.degraded


def test_load_universe_reads_stock_class(tmp_path):
    """A25：宽池同时读 ``classes.us_stock.members``（美股观察池候选）。"""
    u_path = _universe(tmp_path, stocks=["nvda", "AMD"])
    assert rc.load_universe(u_path, tmp_path / "asset_classes.py").stocks == ("NVDA", "AMD")


def test_load_universe_without_stock_class_is_empty(tmp_path):
    u_path = _universe(tmp_path)
    assert rc.load_universe(u_path, tmp_path / "asset_classes.py").stocks == ()


# ── T2.2 R1：交易所支持 ∩ 马丁风控 ─────────────────────────────────────
def test_apply_r1_filters_with_reasons():
    members = ["BTC", "ETH", "PEPE"]
    kept, dropped = rc.apply_r1(
        members,
        supported_fn=lambda c, ex="okx": c != "ETH",
        safe_fn=lambda c: c != "PEPE",
    )
    assert kept == ("BTC",)
    assert dropped == {"ETH": "not_supported_okx", "PEPE": "not_martin_safe"}


# ── T2.3 R2：估值门槛，上游全空则不施加（P3）────────────────────────────
def test_apply_r2_keeps_only_tier_and_v():
    view = _val_view([("BTC", "L1", 0.6), ("ETH", "L0.5", 0.2), ("SOL", "L1", 0.1)])
    kept, dropped, degraded = rc.apply_r2(("BTC", "ETH", "SOL"), view, min_v=0.2)
    assert kept == ("BTC", "ETH")
    assert dropped == {"SOL": "v_below_min"}
    assert degraded == ()


def test_apply_r2_not_applied_when_all_disabled():
    from lib.valuation_reader import CoinValuation, ValuationView

    view = ValuationView(
        coins={c: CoinValuation(c) for c in ("BTC", "ETH")},
        degraded=("val_all_disabled",),
    )
    kept, dropped, degraded = rc.apply_r2(("BTC", "ETH"), view, min_v=0.2)
    assert kept == ("BTC", "ETH")  # 绝不因上游空清空池
    assert dropped == {}
    assert "val_all_disabled" in degraded


def test_apply_r2_not_applied_when_snapshot_missing():
    from lib.valuation_reader import CoinValuation, ValuationView

    view = ValuationView(
        coins={c: CoinValuation(c) for c in ("BTC", "ETH")},
        degraded=("val_no_snapshot",),
    )
    kept, dropped, degraded = rc.apply_r2(("BTC", "ETH"), view, min_v=0.2)
    assert kept == ("BTC", "ETH")
    assert dropped == {}
    assert "val_no_snapshot" in degraded


def test_apply_r2_not_applied_when_all_neutral(tmp_path):
    """云端实况：快照存在但全是中性兜底占位（V=0.0），R2 必须不施加。"""
    from lib.valuation_reader import CoinValuation, ValuationView

    view = ValuationView(
        coins={
            "BTC": CoinValuation("BTC", "L1", 0.0, None),
            "ETH": CoinValuation("ETH", "L1", 0.0, None),
        },
        degraded=("key_missing", "val_partial"),
        upstream_health={"neutral_all": True, "coverage_ratio": 0.0, "available_coins": 10},
    )
    kept, dropped, degraded = rc.apply_r2(("BTC", "ETH"), view, min_v=0.2)
    assert kept == ("BTC", "ETH")
    assert dropped == {}
    assert "val_neutral_all" in degraded


def test_apply_r2_applies_when_coverage_real():
    from lib.valuation_reader import CoinValuation, ValuationView

    view = ValuationView(
        coins={
            "BTC": CoinValuation("BTC", "L1", 0.6, None),
            "ETH": CoinValuation("ETH", "L1", 0.05, None),
        },
        upstream_health={"neutral_all": False, "coverage_ratio": 0.8},
    )
    kept, dropped, degraded = rc.apply_r2(("BTC", "ETH"), view, min_v=0.2)
    assert kept == ("BTC",)
    assert dropped == {"ETH": "v_below_min"}
    assert degraded == ()


def test_apply_r2_drops_non_l1_tiers():
    view = _val_view([("BTC", "L2", 0.9), ("ETH", "L3", 0.9), ("SOL", None, None)])
    kept, dropped, _ = rc.apply_r2(("BTC", "ETH", "SOL"), view, min_v=0.2)
    assert kept == ()
    assert set(dropped.values()) == {"tier_not_allowed"}


# ── T2.4 R3：阶段 A 不施加 / 阶段 B 中位数否决（P17）────────────────────
def _write_shadow(shadow_dir: Path, days: int, conf_by_coin):
    shadow_dir.mkdir(parents=True, exist_ok=True)
    for i in range(days):
        rec = {
            "coins": [
                {"c": c, "tech_conf": vals[i % len(vals)]} for c, vals in conf_by_coin.items()
            ]
        }
        (shadow_dir / f"select_202611{i + 1:02d}.jsonl").write_text(
            json.dumps(rec) + "\n", encoding="utf-8"
        )


def test_apply_r3_phase_a_when_coverage_short(tmp_path):
    shadow = tmp_path / "shadow"
    _write_shadow(shadow, 5, {"BTC": [10]})
    kept, info = rc.apply_r3(("BTC",), shadow)
    assert kept == ("BTC",)
    assert info["phase"] == "A_skip"
    assert "tech_unavailable" in info["degraded"]
    assert info["vetoed"] == {}


def test_apply_r3_phase_b_median_veto(tmp_path):
    shadow = tmp_path / "shadow"
    # BTC 单日低分但中位数达标；SOL 持续低分 → 否决
    _write_shadow(shadow, 20, {"BTC": [90] * 9 + [10], "SOL": [40] * 10})
    kept, info = rc.apply_r3(("BTC", "SOL"), shadow, min_conf=60)
    assert info["phase"] == "B"
    assert kept == ("BTC",)
    assert info["vetoed"] == {"SOL": "tech_conf_below_min"}


# ── T2.5 R4：L1 先、组内 V 降序、截断 ──────────────────────────────────
def test_apply_r4_sort_and_truncate():
    entries = [
        {"coin": "BTC", "tier": "L0.5", "V": 0.9},
        {"coin": "ETH", "tier": "L1", "V": 0.3},
        {"coin": "SOL", "tier": "L1", "V": 0.5},
        {"coin": "ADA", "tier": "L0.5", "V": 0.95},
    ]
    out = rc.apply_r4(entries, max_size=3)
    assert [e["coin"] for e in out] == ["SOL", "ETH", "ADA"]
    assert [e["rank"] for e in out] == [1, 2, 3]


def test_apply_r4_falls_back_to_input_order_without_valuation():
    """估值不可用时不得用占位 tier 排序（N6）：按传入序截断。"""
    entries = [
        {"coin": "BTC", "tier": None, "V": None},
        {"coin": "ETH", "tier": "L1", "V": 0.0},
        {"coin": "SOL", "tier": "L1", "V": 0.0},
    ]
    out = rc.apply_r4(entries, max_size=2, by_tier=False)
    assert [e["coin"] for e in out] == ["BTC", "ETH"]


# ── T2.3b R2-stock：美股无估值覆盖 → R2 不施加（A26）───────────────────
def test_apply_r2_stock_not_applied_but_flagged():
    kept, dropped, degraded = rc.apply_r2_stock(("NVDA", "AMD"))
    assert kept == ("NVDA", "AMD")
    assert dropped == {}
    assert degraded == ("val_uncovered",)


def test_apply_r2_stock_empty_has_no_flag():
    assert rc.apply_r2_stock(()) == ((), {}, ())


# ── T2.5b R4 双配额：crypto selected / us_stock watchlist（A27）─────────
def _crypto(n, start_v=0.9):
    return [{"coin": f"C{i}", "tier": "L1", "V": round(start_v - i * 0.01, 4)} for i in range(n)]


def _stocks(n):
    return [{"coin": f"S{i}", "tier": None, "V": None} for i in range(n)]


def test_apply_r4_quota_splits_classes():
    selected, watchlist = rc.apply_r4_quota(
        _crypto(20), _stocks(10), crypto_quota=15, stock_quota=5
    )
    assert len(selected) == 15
    assert len(watchlist) == 5
    assert all(e["asset_class"] == "crypto" for e in selected)
    assert all(e["asset_class"] == "us_stock" for e in watchlist)
    assert [e["rank"] for e in selected] == list(range(1, 16))
    assert [e["rank"] for e in watchlist] == list(range(1, 6))


def test_apply_r4_quota_orders_stocks_by_tech_conf():
    stocks = _stocks(5)
    scores = {"S0": 10, "S1": 90, "S2": 50}
    _, watchlist = rc.apply_r4_quota([], stocks, crypto_quota=15, stock_quota=5, tech_scores=scores)
    # 有分按降序；无分保持 members 声明序排末尾
    assert [e["coin"] for e in watchlist] == ["S1", "S2", "S0", "S3", "S4"]


def test_apply_r4_quota_backfills_from_other_class():
    """加密严重不足（只有 2 个）→ 美股溢出项补位，总量仍受两类配额之和约束。"""
    selected, watchlist = rc.apply_r4_quota(_crypto(2), _stocks(10), crypto_quota=15, stock_quota=5)
    assert [e["coin"] for e in selected] == ["C0", "C1"]
    # 美股先占满 5 席，再用溢出项补加密缺口（可用上限 = 15+5-2 = 18，但只有 10 只美股）
    assert [e["coin"] for e in watchlist] == [f"S{i}" for i in range(10)]


def test_apply_r4_quota_crypto_overflow_fills_stock_deficit():
    selected, watchlist = rc.apply_r4_quota(_crypto(20), _stocks(2), crypto_quota=15, stock_quota=5)
    # 美股只有 2 只 → 加密溢出补 3 席
    assert len(watchlist) == 2
    assert len(selected) == 18
    assert [e["coin"] for e in selected[:15]] == [f"C{i}" for i in range(15)]


# ── T2.8 技术分：v15-api fail-open ──────────────────────────────────────
def test_fetch_tech_scores_empty_coins_no_degraded():
    assert rc.fetch_tech_scores(()) == ({}, ())


def test_fetch_tech_scores_unreachable_fails_open():
    scores, degraded = rc.fetch_tech_scores(("NVDA",), "http://127.0.0.1:9", timeout=0.5)
    assert scores == {}
    assert degraded == ("tech_api_unavailable",)


# ── T2.6 R5：持仓并入 + 稳定序（P4/P16）────────────────────────────────
def test_apply_r5_carried_over_and_members_order():
    pool, degraded = rc.apply_r5(
        selected=("SOL", "BTC"),
        carried_over=("ZEC", "ETH"),
        members=tuple(MEMBERS),
    )
    assert pool == ("BTC", "ETH", "SOL", "ZEC")
    assert degraded == ()


def test_apply_r5_unknown_carried_appended():
    pool, degraded = rc.apply_r5(("BTC",), ("XYZ",), ("BTC", "ETH"))
    assert pool == ("BTC", "XYZ")
    assert "carried_over_unverified" in degraded


# ── T2.7 dry-run 差异（新增/剔除/持仓保护）──────────────────────────────
def test_build_diff_three_sections():
    diff = rc.build_diff(
        previous=("BTC", "ETH", "SOL"),
        pool=("BTC", "SOL", "WIF", "ZEC"),
        carried_over=("ZEC",),
    )
    assert diff["added"] == ["WIF"]
    assert diff["removed"] == ["ETH"]
    assert diff["protected"] == ["ZEC"]


# ── T3 写盘闸门 ─────────────────────────────────────────────────────────
CLOUD_HOST = "VM-0-5-ubuntu"
GIT_EMAIL = "ops@example.com"
FIVE = ["BTC", "ETH", "SOL", "ADA", "LINK"]


def _repo(
    tmp_path: Path,
    members=None,
    monkeypatch=None,
    host=CLOUD_HOST,
    email=GIT_EMAIL,
    stocks=None,
    tech_scores=None,
):
    """搭一个可跑的假仓库：universe / empty snapshot / shadow / state / 历史目录。"""
    members = members or FIVE
    u_path = _universe(tmp_path, members, stocks=stocks)
    classes = tmp_path / "asset_classes.py"
    classes.write_text("# source older than export\n", encoding="utf-8")
    import os

    os.utime(classes, (1_700_000_000, 1_700_000_000))
    snap = tmp_path / "bdsm"
    snap.mkdir(exist_ok=True)
    shadow = tmp_path / "shadow"
    history = tmp_path / "pool_history"
    state = tmp_path / "v15_state.json"
    state.write_text(json.dumps({"positions": {}}), encoding="utf-8")
    pool = tmp_path / "v15_coin_pool.json"

    monkeypatch.setattr(rc, "_hostname", lambda: host)
    monkeypatch.setattr(rc, "_git_email", lambda: email)
    monkeypatch.setattr(rc, "fetch_tech_scores", lambda *a, **k: (dict(tech_scores or {}), ()))
    monkeypatch.setenv("V15_POOL_CLOUD_HOSTS", CLOUD_HOST)

    return {
        "argv": [
            "--universe-path",
            str(u_path),
            "--asset-classes-path",
            str(classes),
            "--pool-path",
            str(pool),
            "--history-dir",
            str(history),
            "--state-path",
            str(state),
            "--shadow-dir",
            str(shadow),
            "--snapshot-dir",
            str(snap),
        ],
        "pool": pool,
        "history": history,
    }


def _apply_args(ctx, **extra):
    args = list(ctx["argv"]) + ["--apply", "--approved-by", GIT_EMAIL, "--expect-host", CLOUD_HOST]
    for k, v in extra.items():
        args += [f"--{k.replace('_', '-')}", v]
    return args


def test_apply_watchlist_holds_stocks_but_pool_stays_crypto(tmp_path, monkeypatch):
    """A27/A28：美股只进 ``watchlist``，交易池 ``pool`` 不含美股。"""
    ctx = _repo(
        tmp_path,
        stocks=["NVDA", "AMD", "AAPL"],
        monkeypatch=monkeypatch,
        tech_scores={"NVDA": 88, "AMD": 60, "AAPL": 40},
    )
    assert rc.main(_apply_args(ctx)) == 0
    raw = json.loads(ctx["pool"].read_text(encoding="utf-8"))

    assert [e["coin"] for e in raw["watchlist"]] == ["NVDA", "AMD", "AAPL"]
    assert [e["asset_class"] for e in raw["watchlist"]] == ["us_stock"] * 3
    assert not set(raw["pool"]) & {"NVDA", "AMD", "AAPL"}
    assert all(e["asset_class"] == "crypto" for e in raw["selected"])
    assert raw["quota"] == {"crypto": 15, "stock": 5}
    assert "val_uncovered" in raw["degraded"]


def test_dry_run_never_writes(tmp_path, monkeypatch):
    ctx = _repo(tmp_path, monkeypatch=monkeypatch)
    assert rc.main(ctx["argv"] + ["--dry-run"]) == 0
    assert not ctx["pool"].exists()


def test_apply_requires_approved_by(tmp_path, monkeypatch):
    ctx = _repo(tmp_path, monkeypatch=monkeypatch)
    assert rc.main(list(ctx["argv"]) + ["--apply", "--expect-host", CLOUD_HOST]) == 3
    assert not ctx["pool"].exists()


def test_apply_email_mismatch(tmp_path, monkeypatch):
    ctx = _repo(tmp_path, monkeypatch=monkeypatch)
    args = _apply_args(ctx)
    idx = args.index("--approved-by") + 1
    args[idx] = "someone@else.com"
    assert rc.main(args) == 3
    assert not ctx["pool"].exists()


def test_apply_expect_host_mismatch(tmp_path, monkeypatch):
    ctx = _repo(tmp_path, monkeypatch=monkeypatch)
    args = _apply_args(ctx)
    idx = args.index("--expect-host") + 1
    args[idx] = "some-other-host"
    assert rc.main(args) == 3


def test_apply_local_host_rejected(tmp_path, monkeypatch):
    ctx = _repo(tmp_path, monkeypatch=monkeypatch, host="MacBook-Pro.local")
    args = _apply_args(ctx)
    idx = args.index("--expect-host") + 1
    args[idx] = "MacBook-Pro.local"
    assert rc.main(args) == 3


def test_apply_refuses_small_pool(tmp_path, monkeypatch):
    ctx = _repo(tmp_path, members=["BTC", "ETH"], monkeypatch=monkeypatch)
    ctx["pool"].write_text('{"schema":"legacy"}', encoding="utf-8")
    assert rc.main(_apply_args(ctx)) == 3
    assert ctx["pool"].read_text(encoding="utf-8") == '{"schema":"legacy"}'


def test_apply_is_idempotent_within_quarter(tmp_path, monkeypatch):
    ctx = _repo(tmp_path, monkeypatch=monkeypatch)
    assert rc.main(_apply_args(ctx)) == 0
    first = json.loads(ctx["pool"].read_text(encoding="utf-8"))
    assert rc.main(_apply_args(ctx)) == 0
    second = json.loads(ctx["pool"].read_text(encoding="utf-8"))
    first.pop("generated_at")
    second.pop("generated_at")
    assert first == second
    assert first["pool"] == FIVE


def test_rollback_restores_archive(tmp_path, monkeypatch):
    ctx = _repo(tmp_path, monkeypatch=monkeypatch)
    assert rc.main(_apply_args(ctx)) == 0
    quarter = json.loads(ctx["pool"].read_text(encoding="utf-8"))["as_of_quarter"]
    archived = ctx["history"] / f"{quarter}.json"
    assert archived.exists()

    # 人为改坏当前池，再回滚
    ctx["pool"].write_text(json.dumps({"schema": "broken"}), encoding="utf-8")
    before = sorted(p.name for p in ctx["history"].glob("*.json"))
    assert rc.main(list(ctx["argv"]) + ["--rollback", quarter]) == 0
    assert json.loads(ctx["pool"].read_text(encoding="utf-8")) == json.loads(
        archived.read_text(encoding="utf-8")
    )
    assert sorted(p.name for p in ctx["history"].glob("*.json")) == before
