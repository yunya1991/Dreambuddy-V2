"""T2.2–T2.5 / T3：v15_trader 周期/估值选币接线 + 影子日志。

门禁：
- AC-A1：``V15_SELECT_MODE=off`` 时零 IO、``COINS`` 原序、``per_coin_budget`` 与基线逐项相等
- AC-A3：预算乘数 = ``k_class × k_coin × k_global``，线性作用于 ``per_coin_budget``
- AC-A4：加仓路径（``execute_addon``）不被接线波及
- AC-A9：影子日志字段齐全率 100%（``tier`` / ``tier_groups`` 必填）
- SPEC §5.2：``shadow`` 只算不用；子开关仅在 ``mode != off`` 时生效
"""

from __future__ import annotations

import ast
import builtins
import importlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
TRADER_SRC = BASE_DIR / "core" / "v15_trader.py"

POOL = {
    "pool_size_usdt": 200.0,
    "budget_pool_gross": 200.0,
    "v15_used_deducted": 0.0,
    "budget_pool_net": 200.0,
    "effective_min_margin": 10.0,
    "dynamic_min_applied": True,
    "pool_size": 200.0,
    "budget_source": "test",
    "fallback_used": False,
}


# ── 工具 ──────────────────────────────────────────────────────────────


def _trader():
    import v15_trader

    return v15_trader


def _mode_off(trader, monkeypatch):
    monkeypatch.setattr(trader, "V15_SELECT_MODE", "off")
    monkeypatch.setattr(trader, "V15_CYCLE_ALLOC_ENABLED", False)
    monkeypatch.setattr(trader, "V15_VALUATION_RANK_ENABLED", False)
    trader._reset_select_context()


def _write_fixtures(tmp_path, pct_by_coin):
    """落一份 allocation_plan.json + 一份最新 BDSM 快照。"""
    now = datetime.now(timezone.utc)
    alloc = tmp_path / "allocation_plan.json"
    alloc.write_text(
        json.dumps(
            {
                "schema": "allocation_plan.v1",
                "generated_at": now.isoformat(),
                "as_of_quarter": "2026-Q4",
                "saa": {"CRYPTO": 0.10},
                "target": {"CRYPTO": 0.12},
                "rel_delta": {"CRYPTO": 0.2167},
                "band": {"status": "outside_band", "hit": ["CRYPTO"]},
                "direction": None,
            }
        ),
        encoding="utf-8",
    )

    snap_dir = tmp_path / "snap"
    snap_dir.mkdir()
    snap = {
        "snapshot_date": now.strftime("%Y-%m-%d"),
        "generated_at": now.isoformat(),
        "version": "test",
        "coins": {
            c: {
                "valuation_v2": {
                    "schema": "valuation_v2.snapshot.v1",
                    "status": "active",
                    "degraded": [],
                    "fundamental_valuation_percentile": pct,
                }
            }
            for c, pct in pct_by_coin.items()
        },
        "valuation_health": {},
    }
    (snap_dir / f"bdsm_snapshot_{now.strftime('%Y%m%d')}.json").write_text(
        json.dumps(snap), encoding="utf-8"
    )
    return alloc, snap_dir


def _mode_on(trader, monkeypatch, alloc, snap_dir, *, class_on=True, rank_on=True, guard=True):
    monkeypatch.setattr(trader, "V15_SELECT_MODE", "on")
    monkeypatch.setattr(trader, "V15_CYCLE_ALLOC_ENABLED", class_on)
    monkeypatch.setattr(trader, "V15_VALUATION_RANK_ENABLED", rank_on)
    monkeypatch.setattr(trader, "V15_OVERALL_EXPENSIVE_GUARD", guard)
    monkeypatch.setattr(trader, "V15_ALLOC_PLAN_PATH", alloc)
    monkeypatch.setattr(trader, "V15_VALUATION_SNAPSHOT_DIR", snap_dir)
    trader._reset_select_context()


# ── T2.4：mode=off 字节等价 ───────────────────────────────────────────


def test_mode_off_zero_io(monkeypatch):
    """off 时不得读任何上游文件（否则不叫"字节等价"）。"""
    t = _trader()
    _mode_off(t, monkeypatch)

    opened = []

    def _spy(file, *a, **k):
        opened.append(str(file))
        raise AssertionError(f"V15_SELECT_MODE=off 不应打开文件：{file}")

    monkeypatch.setattr(builtins, "open", _spy)
    try:
        assert t._select_budget_multiplier("BTC") == 1.0
        assert t._iterate_coins() == list(t.COINS)
    finally:
        monkeypatch.undo()

    assert opened == []


def test_mode_off_ignores_subswitches(monkeypatch):
    """off 时子开关取值被忽略（不是与关系），仍不读上游、不改序。"""
    t = _trader()
    _mode_off(t, monkeypatch)
    monkeypatch.setattr(t, "V15_CYCLE_ALLOC_ENABLED", True)
    monkeypatch.setattr(t, "V15_VALUATION_RANK_ENABLED", True)

    assert t._select_budget_multiplier("BTC") == 1.0
    assert t._iterate_coins() == list(t.COINS)


def test_mode_off_per_coin_budget_equals_baseline(monkeypatch):
    """AC-A1：off 下 per_coin_budget 与不传乘数的基线完全相等。"""
    t = _trader()
    _mode_off(t, monkeypatch)

    import capital_manager

    cm = importlib.reload(capital_manager)
    monkeypatch.setattr(cm, "_resolve_v15_budget_pool", lambda *a, **k: dict(POOL))

    kw = {"confidence": 70, "available_budget": 1000, "pos_count_override": 0}
    baseline = cm.calculate_per_coin_allocation("BTC", **kw)
    with_select = cm.calculate_per_coin_allocation(
        "BTC", budget_multiplier=t._select_budget_multiplier("BTC"), **kw
    )
    assert with_select == baseline
    assert with_select["per_coin_budget"] - baseline["per_coin_budget"] == 0


# ── T2.2：乘数 = k_class × k_coin × k_global ─────────────────────────


def test_multiplier_composition(monkeypatch, tmp_path):
    """BTC pct=9.475 → V=0.8105、k_coin=1.1621；类别 1.2167；k_global=1.0。"""
    t = _trader()
    alloc, snap = _write_fixtures(tmp_path, {"BTC": 9.475})
    _mode_on(t, monkeypatch, alloc, snap)

    ctx = t._get_select_context()
    assert ctx["k_class"] == pytest.approx(1.2167, abs=1e-4)
    assert ctx["k_global"] == pytest.approx(1.0)
    assert ctx["v_map"]["BTC"] == pytest.approx(0.8105, abs=1e-9)
    # 1.2167 × 1.1621 × 1.0
    assert t._select_budget_multiplier("BTC") == pytest.approx(1.413927, abs=1e-5)


def test_multiplier_overall_guard(monkeypatch, tmp_path):
    """4 个有值币 mean_V=-0.4575 < -0.3 → k_global=0.7 全体打折。

    4 个币都必须落在当前交易池内（白名单口径），否则被池过滤后只剩 <4 个值、守卫不触发。
    """
    t = _trader()
    alloc, snap = _write_fixtures(tmp_path, {"BTC": 87.5, "ETH": 95.0, "UNI": 99.0, "ZEC": 10.0})
    _mode_on(t, monkeypatch, alloc, snap)

    assert t._get_select_context()["k_global"] == pytest.approx(0.7)
    # 1.2167 × clamp(1+0.2×-0.75=0.85) × 0.7
    assert t._select_budget_multiplier("BTC") == pytest.approx(0.723937, abs=1e-5)


def test_rank_switch_off_keeps_multiplier_one(monkeypatch, tmp_path):
    """VALUATION_RANK_ENABLED=false → 币种层不参与（S3：仅类别系数）。"""
    t = _trader()
    alloc, snap = _write_fixtures(tmp_path, {"BTC": 9.475})
    _mode_on(t, monkeypatch, alloc, snap, rank_on=False)

    assert t._select_budget_multiplier("BTC") == pytest.approx(1.2167, abs=1e-4)


# ── T2.3：遍历顺序 ───────────────────────────────────────────────────


def test_iterate_coins_ranked_when_on(monkeypatch, tmp_path):
    """L1 组内 V 降序：ZEC(V=0.8) 排在 BTC(V=-0.75) 之前。"""
    t = _trader()
    alloc, snap = _write_fixtures(tmp_path, {"BTC": 87.5, "ZEC": 10.0})
    _mode_on(t, monkeypatch, alloc, snap)

    ranked = t._iterate_coins()
    assert ranked[:2] == ["ZEC", "BTC"]
    assert sorted(ranked) == sorted(t.COINS)


def test_iterate_coins_shadow_keeps_original_order(monkeypatch, tmp_path):
    """shadow = 只算不用：顺序与预算都不变。"""
    t = _trader()
    alloc, snap = _write_fixtures(tmp_path, {"BTC": 87.5, "ZEC": 10.0})
    _mode_on(t, monkeypatch, alloc, snap)
    monkeypatch.setattr(t, "V15_SELECT_MODE", "shadow")
    t._reset_select_context()

    assert t._iterate_coins() == list(t.COINS)
    assert t._select_budget_multiplier("BTC") == 1.0


# ── T2.5：加仓 / 持仓路径不受影响（AC-A4） ───────────────────────────


def _function_node(name):
    tree = ast.parse(TRADER_SRC.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{name} 未在 v15_trader.py 中找到")


def test_execute_addon_untouched():
    """execute_addon 内不得出现预算乘数（乘数只作用于开仓）。"""
    banned = []
    for node in ast.walk(_function_node("execute_addon")):
        if isinstance(node, ast.Name) and "budget_multiplier" in node.id:
            banned.append(node.id)
        elif isinstance(node, ast.Attribute) and "budget_multiplier" in node.attr:
            banned.append(node.attr)
        elif isinstance(node, ast.Name) and node.id.startswith("_select_"):
            banned.append(node.id)
    assert banned == [], f"加仓路径被波及：{banned}"


def test_only_open_position_loop_reordered():
    """只有开仓遍历改序；持仓管理仍走 COINS 原序（不收缩存量）。"""
    src = TRADER_SRC.read_text(encoding="utf-8")
    assert src.count("for coin in _iterate_coins():") == 1
    assert "for coin in COINS:" in src


# ── T3：影子日志（SPEC §8，新产物键 data/shadow/select_*.jsonl） ──────

SHADOW_FIELDS = (
    "ts",
    "quarter",
    "band",
    "k_class",
    "k_global",
    "mean_V",
    "alloc_as_of",
    "val_as_of",
    "tier_groups",
    "coins",
    "degraded",
    "mode",
)


def _shadow_setup(t, monkeypatch, tmp_path):
    alloc, snap = _write_fixtures(tmp_path, {"BTC": 87.5, "ZEC": 10.0})
    _mode_on(t, monkeypatch, alloc, snap)
    monkeypatch.setattr(t, "V15_SELECT_MODE", "shadow")
    shadow_dir = tmp_path / "shadow"
    monkeypatch.setattr(t, "V15_SHADOW_DIR", shadow_dir)
    t._reset_select_context()
    return shadow_dir


def test_shadow_log_fields_complete(monkeypatch, tmp_path):
    """AC-A9：字段齐全，tier / tier_groups 必填且覆盖全部币。"""
    t = _trader()
    shadow_dir = _shadow_setup(t, monkeypatch, tmp_path)

    t._emit_select_shadow_log()

    files = list(shadow_dir.glob("select_*.jsonl"))
    assert len(files) == 1
    rec = json.loads(files[0].read_text(encoding="utf-8").strip())

    for k in SHADOW_FIELDS:
        assert k in rec, f"影子日志缺字段 {k}"
    assert rec["mode"] == "shadow"
    assert rec["k_class"] == pytest.approx(1.2167, abs=1e-4)
    assert set(rec["tier_groups"]) == {"L1", "L0.5", "L2", "L3", "none"}

    # 每币都有 tier 键（值可为 null，但键必须在）
    assert len(rec["coins"]) == len(t.COINS)
    assert all("tier" in c for c in rec["coins"])

    # tier_groups 覆盖全部币且不重不漏
    flat = [c for group in rec["tier_groups"].values() for c in group]
    assert sorted(flat) == sorted(t.COINS)

    # L1 组内 V 降序：ZEC(V=0.8) 在 BTC(V=-0.75) 前
    assert rec["tier_groups"]["L1"] == ["ZEC", "BTC"]
    # 无值组保持原书写序（币池会随 V15_COINS 扩，故按当前 COINS 推导）
    assert rec["tier_groups"]["none"] == [c for c in t.COINS if c not in ("BTC", "ZEC")]

    # ranked_idx 与 tier_groups 口径一致
    assert [c["c"] for c in sorted(rec["coins"], key=lambda x: x["ranked_idx"])] == [
        c for group in ("L1", "L0.5", "L2", "L3", "none") for c in rec["tier_groups"][group]
    ]


def test_shadow_log_appends_one_line_per_poll(monkeypatch, tmp_path):
    """每轮 poll 追加一行，同一天同一文件。"""
    t = _trader()
    shadow_dir = _shadow_setup(t, monkeypatch, tmp_path)

    t._emit_select_shadow_log()
    t._emit_select_shadow_log()

    files = list(shadow_dir.glob("select_*.jsonl"))
    assert len(files) == 1
    lines = [ln for ln in files[0].read_text(encoding="utf-8").splitlines() if ln]
    assert len(lines) == 2
    for ln in lines:
        assert json.loads(ln)["mode"] == "shadow"


def test_shadow_log_skipped_in_off_mode(monkeypatch, tmp_path):
    """off 不写影子日志，且不打开任何文件。"""
    t = _trader()
    _mode_off(t, monkeypatch)
    shadow_dir = tmp_path / "shadow"
    monkeypatch.setattr(t, "V15_SHADOW_DIR", shadow_dir)

    opened = []

    def _spy(file, *a, **k):
        opened.append(str(file))
        raise AssertionError(f"V15_SELECT_MODE=off 不应写影子日志：{file}")

    monkeypatch.setattr(builtins, "open", _spy)
    try:
        assert t._emit_select_shadow_log() is None
    finally:
        monkeypatch.undo()

    assert opened == []
    assert not shadow_dir.exists()


def test_shadow_log_does_not_change_decisions(monkeypatch, tmp_path):
    """写日志不得反过来影响顺序与预算（shadow 只算不用）。"""
    t = _trader()
    _shadow_setup(t, monkeypatch, tmp_path)

    before_order = t._iterate_coins()
    before_k = t._select_budget_multiplier("BTC")
    t._emit_select_shadow_log()

    assert before_order == list(t.COINS)
    assert before_k == 1.0
    assert t._iterate_coins() == list(t.COINS)
    assert t._select_budget_multiplier("BTC") == 1.0


def test_shadow_log_fail_open(monkeypatch, tmp_path):
    """落盘失败不得抛异常打断交易主流程。"""
    t = _trader()
    _shadow_setup(t, monkeypatch, tmp_path)

    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(t, "V15_SHADOW_DIR", blocker / "shadow")

    assert t._emit_select_shadow_log() is None  # 内部已吞掉异常


# ── T4：技术指标字段（I13，只展示不回流决策） ────────────────────────


def _record_with_decisions(t, decisions):
    t._reset_select_context()
    t._poll_decisions.update(decisions)
    return t._select_shadow_record(t._get_select_context())


def test_tech_fields_recorded(monkeypatch, tmp_path):
    """本轮算过决策的币，记录 tech_conf / tech_tier / 主指标。"""
    t = _trader()
    _shadow_setup(t, monkeypatch, tmp_path)
    rec = _record_with_decisions(
        t,
        {
            "BTC": {
                "action": "OPEN_BULL",
                "confidence": 75,
                "tier": 3,
                "trend_signal": "macd_bull",
            }
        },
    )

    btc = next(c for c in rec["coins"] if c["c"] == "BTC")
    assert btc["tech_conf"] == 75
    assert btc["tech_tier"] == "Tier3"
    assert btc["tech_action"] == "OPEN_BULL"
    assert btc["tech_main"] == "macd_bull"


def test_tech_fields_null_when_no_decision(monkeypatch, tmp_path):
    """持仓币本轮不算技术信号 → 字段为 null 并给原因，不额外拉 K 线。"""
    t = _trader()
    _shadow_setup(t, monkeypatch, tmp_path)
    rec = _record_with_decisions(t, {})

    for coin in rec["coins"]:
        assert coin["tech_conf"] is None
        assert coin["tech_tier"] is None
        assert coin["tech_reason"] == "no_decision_this_poll"


@pytest.mark.parametrize(
    "tier, expected", [(1, "Tier1"), (16, "Tier16"), (17, None), (None, None), (0, None)]
)
def test_tech_tier_range(monkeypatch, tmp_path, tier, expected):
    t = _trader()
    _shadow_setup(t, monkeypatch, tmp_path)
    rec = _record_with_decisions(t, {"BTC": {"action": "WAIT", "confidence": 60, "tier": tier}})

    btc = next(c for c in rec["coins"] if c["c"] == "BTC")
    assert btc["tech_tier"] == expected


def test_tech_fields_do_not_change_ranking(monkeypatch, tmp_path):
    """AC-A22：加/不加技术字段，ranked 与 tier_groups 逐元素相等。"""
    t = _trader()
    _shadow_setup(t, monkeypatch, tmp_path)

    without = _record_with_decisions(t, {})
    with_dec = _record_with_decisions(
        t,
        {c: {"action": "OPEN_BULL", "confidence": 80, "tier": 1} for c in t.COINS},
    )

    assert with_dec["tier_groups"] == without["tier_groups"]
    assert [c["ranked_idx"] for c in with_dec["coins"]] == [
        c["ranked_idx"] for c in without["coins"]
    ]
    assert [c["k"] for c in with_dec["coins"]] == [c["k"] for c in without["coins"]]


def test_coin_ranker_has_no_tech_param():
    """T4.3：排序/预算函数签名里没有 tech 相关入参（类型层面挡住技术分回流）。"""
    import inspect

    from lib.coin_ranker import budget_multiplier, rank_coins

    for fn in (rank_coins, budget_multiplier):
        params = list(inspect.signature(fn).parameters)
        assert not [
            p for p in params if "tech" in p.lower()
        ], f"{fn.__name__} 出现 tech 入参: {params}"


def test_reset_clears_poll_decisions(monkeypatch, tmp_path):
    t = _trader()
    _shadow_setup(t, monkeypatch, tmp_path)
    t._poll_decisions["BTC"] = {"confidence": 70, "tier": 1}
    t._reset_select_context()
    assert t._poll_decisions == {}


# ── T4：v15_signal 暴露 Tier1-16 编号（纯记录字段） ──────────────────

SIGNAL_SRC = BASE_DIR / "core" / "v15_signal.py"


def test_signal_tier_branches_structurally_complete():
    """每个 `# Tier N:` 分支体的首句必须是 `tier = N`，共 16 层 × 多空 2 侧。"""
    import re

    src = SIGNAL_SRC.read_text(encoding="utf-8")
    tree = ast.parse(src)
    lines = src.splitlines()

    found = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        i = node.lineno - 2
        while i >= 0 and not lines[i].strip():
            i -= 1
        if i < 0:
            continue
        m = re.match(r"# Tier (\d+):", lines[i].strip())
        if not m:
            continue
        first = node.body[0]
        assert isinstance(first, ast.Assign), f"Tier {m.group(1)} 分支首句不是赋值"
        target = first.targets[0]
        assert (
            isinstance(target, ast.Name) and target.id == "tier"
        ), f"Tier {m.group(1)} 分支首句未记录 tier"
        assert first.value.value == int(m.group(1))
        found[int(m.group(1))] = found.get(int(m.group(1)), 0) + 1

    assert found == dict.fromkeys(range(1, 17), 2), f"分支覆盖不完整: {found}"


def test_signal_result_declares_tier():
    """返回值声明 tier（正常路径 + 两条早退路径）。"""
    src = SIGNAL_SRC.read_text(encoding="utf-8")
    assert '"tier": tier,' in src
    assert src.count('"tier": None,') >= 2
