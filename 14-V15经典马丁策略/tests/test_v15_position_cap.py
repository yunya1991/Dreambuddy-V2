"""test_v15_position_cap.py — T9 单笔/总额名义上限（V15_MAX_POSITION_USD 等）。

Bug 背景（2026-12-21 云端实测，demo 账户）：
临时设 `V15_POOL_SIZE_USDT=40` 期望「最多 40 USDT」，实测开仓名义 $202.91：

    预算池 gross=$1137.6 net=$1137.6 eff_MIN=$30.0 (deducted=$0.0 pool_size=$40.0)
    [SOL] 开仓 LONG sz=3.51张 @57.81 保证金=$40.58 名义=$202.91

根因：`V15_POOL_SIZE_USDT` 是预算池**下限保障（floor）**——`gross=max(pool, avail)`，
余额 4065 时预算仍是千级，无法当上限用。

修复（见 docs/PLAN-V15-下单链路修复-T8T9.md T9 + 三图）：
1. 新增 `V15_MAX_POSITION_USD`（单笔名义上限）与 `V15_MAX_TOTAL_NOTIONAL_USD`
   （V15 总名义上限），**默认 0=不钳制** → 旧行为逐字段等价
2. 名义上限 → 保证金上限 `cap/LEVERAGE`，逐档（base + addon1..4）钳制
3. 钳制生效记 `capped_by_max_position`；总名义不足 → `allowed=False` +
   `capped_by_total_notional`
4. 钳制后低于交易所最小下单量 → trader 跳过并记 `below_min_notional`（禁止放大）
"""

from __future__ import annotations  # noqa: I001

import os
import sys
from pathlib import Path
from typing import Optional
from unittest.mock import patch

_HERE = Path(__file__).resolve().parent
_V15_ROOT = _HERE.parent
_LIB = _V15_ROOT / "lib"
if str(_V15_ROOT) not in sys.path:
    sys.path.insert(0, str(_V15_ROOT))  # noqa: guard-sys-path
if str(_V15_ROOT / "core") not in sys.path:
    sys.path.insert(0, str(_V15_ROOT / "core"))  # noqa: guard-sys-path
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))  # noqa: guard-sys-path


def _reload_cm(env: Optional[dict] = None):
    """注入 env 后重新加载 capital_manager（配置是 import-level 常量）。"""
    for mod in list(sys.modules.keys()):
        if mod in (
            "capital_manager",
            "config_loader",
            "okx_client",
            "symbol_mapper",
            "token_pool_loader",
            "strategy_params",
        ):
            del sys.modules[mod]
    backup = {}
    # T9 用例验证旧名义预算公式下的仓位上限；显式关闭新 margin envelope 默认值。
    merged_env = {"V15_MARGIN_TARGET_PCT": "0"}
    if env:
        merged_env.update(env)
    for k, v in merged_env.items():
        backup[k] = os.environ.get(k)
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = str(v)
    try:
        import capital_manager  # type: ignore

        return capital_manager
    finally:
        for k, v in backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _cap(avail=4065.0, eq=4065.0, used=0.0):
    """2026-12-21 云端观测到的余额量级（4065）。"""
    return {
        "mode": "dynamic",
        "budget_source": "okx_live_api",
        "fallback_used": False,
        "total_eq": eq,
        "avail_balance": avail,
        "used_margin": used,
        "balance_raw": {"ok": True, "total_eq": eq, "avail_balance": avail},
    }


def _alloc(cm, **kw):
    cm._resolve_capital_budget = lambda: _cap(avail=kw.get("avail", 4065.0))
    return cm.calculate_per_coin_allocation(
        "BTC",
        confidence=60,
        elder_ray=None,
        pos_count_override=0,
        v15_used_usd=kw.get("v15_used_usd", 0.0),
    )


_ALLOC_NUMERIC_KEYS = (
    "per_coin_budget",
    "base_usd",
    "addon1_usd",
    "addon2_usd",
    "addon3_usd",
    "addon4_usd",
    "total_usd",
    "drawdown_margin",
    "remaining_after",
    "available_budget",
    "budget_pool_gross",
    "budget_pool_net",
    "effective_min_margin",
)


class TestT9PositionCap:
    def test_t9_1_single_position_notional_capped(self):
        """T9-1: 余额 4065 + V15_MAX_POSITION_USD=40 → base_usd×5 ≤ 40，张数按名义反算。"""
        cm = _reload_cm({"V15_MAX_POSITION_USD": "40", "V15_MAX_TOTAL_NOTIONAL_USD": "0"})
        alloc = _alloc(cm)

        assert alloc["degraded"] == ["capped_by_max_position"], alloc.get("degraded")
        assert alloc["max_position_usd"] == 40.0
        notional_cap = 40.0
        assert alloc["base_usd"] * cm.LEVERAGE <= notional_cap + 1e-6, (
            f"单笔名义应 ≤ {notional_cap}，实际 base_usd=${alloc['base_usd']} "
            f"× {cm.LEVERAGE} = ${alloc['base_usd'] * cm.LEVERAGE:.2f}"
        )
        assert abs(alloc["base_usd"] - notional_cap / cm.LEVERAGE) < 1e-6
        assert (
            alloc["base_usd_before_cap"] > alloc["base_usd"]
        ), f"钳制前应更大: before=${alloc['base_usd_before_cap']} after=${alloc['base_usd']}"
        # 加仓档逐档同样不得越界（每档都是独立下单笔）
        for k in (1, 2, 3, 4):
            assert (
                alloc[f"addon{k}_usd"] * cm.LEVERAGE <= notional_cap + 1e-6
            ), f"addon{k} 名义越界: {alloc[f'addon{k}_usd'] * cm.LEVERAGE:.2f}"

    def test_cap_below_min_margin_still_allowed(self):
        """cap=40 → 保证金 8 < eff_MIN(30)：上限优先，不得被 MIN 门禁判成「资金不足」。"""
        cm = _reload_cm({"V15_MAX_POSITION_USD": "40", "V15_MAX_TOTAL_NOTIONAL_USD": "0"})
        alloc = _alloc(cm)
        assert alloc["effective_min_margin"] > alloc["base_usd"], "本用例前提：cap < eff_MIN"
        assert alloc["allowed"] is True, alloc.get("reason")

    def test_t9_2_no_cap_is_equivalent(self):
        """T9-2: 未设上限 → 与「设 1e9（不生效）」逐字段相同，且 degraded 为空。"""
        cm_off = _reload_cm({"V15_MAX_POSITION_USD": "0", "V15_MAX_TOTAL_NOTIONAL_USD": "0"})
        off = _alloc(cm_off)

        cm_huge = _reload_cm(
            {"V15_MAX_POSITION_USD": "1000000000", "V15_MAX_TOTAL_NOTIONAL_USD": "1000000000"}
        )
        huge = _alloc(cm_huge)

        assert off["degraded"] == [], off.get("degraded")
        assert off["max_position_usd"] is None
        assert off["max_total_notional_usd"] is None
        assert off["base_usd_before_cap"] == off["base_usd"]
        for k in _ALLOC_NUMERIC_KEYS:
            assert off[k] == huge[k], f"未设上限与上限不生效应等价: {k} {off[k]} != {huge[k]}"

    def test_t9_4b_total_notional_uses_actual_open_margin(self):
        """T9-4b: 已用名义按实际开仓保证金算，不能用钳制前的 per_coin_budget（云端踩坑）。"""
        cm = _reload_cm({"V15_MAX_POSITION_USD": "20", "V15_MAX_TOTAL_NOTIONAL_USD": "100"})
        cm._resolve_capital_budget = lambda: _cap()
        # ETH 实际 4 保证金(=20 名义) 但 per_coin_budget 是钳制前 303.46
        state = {"ETH": {"base_usd": 4.0, "sz": 0.09, "per_coin_budget": 303.46}}
        alloc = cm.calculate_per_coin_allocation(
            "SOL",
            confidence=65,
            elder_ray=None,
            pos_count_override=1,
            v15_used_usd=303.46,
            v15_state_positions=state,
        )
        assert (
            alloc["allowed"] is True
        ), f"已用名义应按 4×5=20 计（剩余 80），实际 reason={alloc.get('reason')}"
        assert alloc["degraded"] == ["capped_by_max_position"], alloc.get("degraded")

    def test_t9_4_total_notional_exhausted_skips(self):
        """T9-4: 总名义被其他持仓占满 → allowed=False + capped_by_total_notional。"""
        cm = _reload_cm({"V15_MAX_POSITION_USD": "0", "V15_MAX_TOTAL_NOTIONAL_USD": "100"})
        # v15_used=40 保证金 → 已用名义 200 > cap 100
        cm._resolve_capital_budget = lambda: _cap()
        alloc = cm.calculate_per_coin_allocation(
            "BTC",
            confidence=60,
            elder_ray=None,
            pos_count_override=0,
            v15_used_usd=40.0,
        )
        assert alloc["allowed"] is False, alloc
        assert alloc["degraded"] == ["capped_by_total_notional"], alloc.get("degraded")
        assert "capped_by_total_notional" in alloc["reason"]


class TestT9TraderGuards:
    _PARAMS = {
        "current_price": 100.0,
        "stop_loss_triggered": False,
        "stop_loss_type": "BTC_WINDVANE",
        "take_profit_pct": 0.04,
        "addon_pct": 0.08,
        "stop_loss_price": None,
        "elder_ray": None,
        "volatility": {},
        "klines_4h": None,
    }

    @staticmethod
    def _alloc(**over):
        alloc = {
            "allowed": True,
            "base_usd": 8.0,
            "per_coin_budget": 36.0,
            "addon1_usd": 8.0,
            "addon2_usd": 8.0,
            "addon3_usd": 8.0,
            "addon4_usd": 8.0,
            "degraded": ["capped_by_max_position"],
            "max_position_usd": 40.0,
            "max_total_notional_usd": None,
            "base_usd_before_cap": 40.58,
            "budget_pool_gross": 1137.6,
            "budget_pool_net": 1137.6,
            "v15_used_deducted": 0.0,
            "pool_size_usdt": 40.0,
            "effective_min_margin": 30.0,
            "adjustments": {},
        }
        alloc.update(over)
        return alloc

    def _run(self, alloc, lot_sz=1.0, ct_val=0.01, decision_extra=None):
        import v15_trader as vt

        logs, placed = [], []
        state = {"positions": {}, "total_trades": 0}
        # tier=1（结构信号）配合 conf=70 满足 2026-12-30 起的 tier 分级入场门槛（60）
        decision = {"confidence": 70, "action": "OPEN_BULL", "tier": 1}
        if decision_extra:
            decision.update(decision_extra)
        client = type("C", (), {})()
        with (
            patch.object(vt, "_get_dynamic_params", lambda *a, **k: dict(self._PARAMS)),
            patch.object(vt, "_get_phase_d_gateway", lambda: None),
            patch.object(vt, "_get_risk_engine", lambda: None),
            patch.object(vt, "_select_budget_multiplier", lambda c: 1.0),
            patch.object(vt, "AUTO_EXECUTE", True),
            patch.object(vt, "_log", lambda m: logs.append(m)),
            patch.object(vt, "get_contract_info", lambda cl, inst: (lot_sz, ct_val)),
            patch.object(vt, "_v15_place_order", lambda **k: placed.append(k) or {"ok": True}),
            patch.object(vt, "_sync_tp_sl_orders", lambda *a, **k: None),
            patch.object(vt, "_place_addon_grid_orders", lambda *a, **k: None),
            patch("capital_manager.calculate_per_coin_allocation", lambda *a, **k: dict(alloc)),
        ):
            ok = vt.execute_open_position(client, "SOL", decision, state)
        return ok, placed, logs

    def test_notional_hard_gate_applies_in_trader(self):
        """trader 第二道硬闸：上限 40 → sz 按 40 名义反算 = 40 张（不是 8×5=40? 见下）。"""
        ok, placed, logs = self._run(self._alloc())
        assert ok is True, f"应开仓成功，logs={logs}"
        assert len(placed) == 1
        # 40 名义 / (ctVal 0.01 × px 100) = 40 张
        assert placed[0]["sz"] == 40.0, f"张数应按钳制后名义反算，实际 {placed[0].get('sz')}"

    def test_trader_hard_gate_blocks_amplified_notional(self):
        """vol_mult>1 把名义放回上限之上时，硬闸仍把名义压回上限内。"""
        alloc = self._alloc(base_usd=8.0, max_position_usd=40.0)
        ok, placed, logs = self._run(alloc, decision_extra={"vol_mult": 8.0})
        assert ok is True, logs
        notional = placed[0]["sz"] * 0.01 * 100.0
        assert abs(notional - 40.0) < 1e-6, f"硬闸应把名义压到 40，实际 {notional:.2f}, logs={logs}"
        assert any("单笔名义硬闸" in m for m in logs), f"应记录硬闸日志: {logs}"

    def test_t9_3_below_min_notional_skips_without_place(self):
        """T9-3: 钳制后 < minSz×ctVal×px → 跳过 + below_min_notional，不下单。"""
        alloc = self._alloc(
            base_usd=0.4,
            per_coin_budget=1.0,
            max_position_usd=2.0,
            addon1_usd=0.1,
            addon2_usd=0.1,
            addon3_usd=0.1,
            addon4_usd=0.1,
        )
        # 名义 2 → 2 张；最小下单 3 张 → 必须跳过，不得放大到 3 张
        ok, placed, logs = self._run(alloc, lot_sz=3.0, ct_val=0.01)
        assert ok is False, f"低于最小下单量应跳过，logs={logs}"
        assert not placed, "低于最小下单量不得下单"
        assert any("below_min_notional" in m for m in logs), f"日志缺 below_min_notional: {logs}"
