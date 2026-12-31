"""杠杆同步与真实杠杆口径回归测试。

线上事故（2026-12-31）：账户为 long_short_mode，set_leverage 未传 posSide，
OKX 返回 51000 Parameter posSide error；代码仅告警后继续下单。结果：
- HYPE 实际 10x（模型按 5x 计算），强平价贴近第一档网格；
- ANTHROPIC/PANW/NET 实际最高 3x，所需保证金被低估 1.67x，容易 51008。
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for p in (_ROOT, _ROOT / "core", _ROOT / "lib"):
    sp = str(p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path — V15 测试沿用既有 core/lib 导入引导


_CFG = {
    "dry_run": False,
    "simulated": False,
    "api_key": "a",
    "secret_key": "b",
    "passphrase": "c",
    "base_url": "https://www.okx.com",
    "default_inst_id": "BTC-USDT-SWAP",
    "default_usdt_amount": 100,
    "default_leverage": 5.0,
}


class TestSetLeveragePosSide:
    def test_set_leverage_includes_pos_side_for_hedge_mode(self):
        from okx_client import OKXSimulatedClient

        client = OKXSimulatedClient(config=_CFG)
        post = MagicMock(return_value={"code": "0", "msg": "", "data": [{}]})
        client._post = post

        client.set_leverage("HYPE-USDT-SWAP", 5, mgn_mode="isolated", pos_side="long")

        body = post.call_args.args[1]
        assert body["instId"] == "HYPE-USDT-SWAP"
        assert body["posSide"] == "long"

    def test_place_order_forwards_pos_side_to_set_leverage(self):
        from okx_client import OKXSimulatedClient

        client = OKXSimulatedClient(config=_CFG)
        client.set_leverage = MagicMock(return_value={"code": "0"})
        client._post = MagicMock(return_value={"code": "0", "data": [{"ordId": "x"}]})
        client._has_credentials = MagicMock(return_value=True)
        client._audit_log = MagicMock()

        client.place_order(
            inst_id="HYPE-USDT-SWAP",
            side="buy",
            sz=1,
            td_mode="isolated",
            pos_side="long",
        )

        kwargs = client.set_leverage.call_args.kwargs
        assert kwargs.get("pos_side") == "long"

    def test_get_leverage_info_returns_rows(self):
        from okx_client import OKXSimulatedClient

        client = OKXSimulatedClient(config=_CFG)
        client._get = MagicMock(
            return_value={
                "code": "0",
                "data": [{"posSide": "long", "lever": "3", "mgnMode": "isolated"}],
            }
        )

        info = client.get_leverage_info("ANTHROPIC-USDT-SWAP")
        assert info["ok"] is True
        assert info["rows"][0]["lever"] == "3"


class TestEffectiveLeverageForSizing:
    def test_helper_sets_requested_side_and_reads_actual(self):
        import v15_trader as vt

        client = MagicMock()
        client.set_leverage.return_value = {"code": "51000", "msg": "lever too high"}
        client.get_leverage_info.return_value = {
            "ok": True,
            "rows": [
                {"posSide": "short", "lever": "3"},
                {"posSide": "long", "lever": "3"},
            ],
        }

        lev = vt._resolve_effective_leverage(client, "ANTHROPIC-USDT-SWAP", "long")

        assert lev == 3.0
        kwargs = client.set_leverage.call_args.kwargs
        assert kwargs["pos_side"] == "long"
        assert kwargs["leverage"] == vt.LEVERAGE

    def test_helper_fails_open_to_config_leverage(self):
        import v15_trader as vt

        client = MagicMock()
        client.get_leverage_info.side_effect = RuntimeError("network")

        lev = vt._resolve_effective_leverage(client, "BTC-USDT-SWAP", "long")
        assert lev == vt.LEVERAGE


class TestOpenPositionUsesActualLeverage:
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
    _ALLOC = {
        "allowed": True,
        "base_usd": 8.0,
        "per_coin_budget": 36.0,
        "addon1_usd": 8.0,
        "addon2_usd": 8.0,
        "addon3_usd": 8.0,
        "addon4_usd": 8.0,
        "degraded": [],
        "max_position_usd": None,
        "max_total_notional_usd": None,
        "budget_pool_gross": 100.0,
        "budget_pool_net": 100.0,
        "v15_used_deducted": 0.0,
        "pool_size_usdt": 700.0,
        "effective_min_margin": 12.0,
        "adjustments": {},
    }

    def test_open_size_uses_exchange_3x_and_persists_leverage(self):
        import v15_trader as vt

        state = {"positions": {}, "total_trades": 0}
        decision = {"confidence": 70, "action": "OPEN_BULL", "tier": 1}
        placed = []
        size_fn = MagicMock(return_value=24.0)

        client = MagicMock()
        client.set_leverage.return_value = {
            "code": "51000",
            "msg": "max leverage 3x",
        }
        client.get_leverage_info.return_value = {
            "ok": True,
            "rows": [{"posSide": "long", "lever": "3"}],
        }

        with (
            patch.object(vt, "_get_dynamic_params", lambda *a, **k: dict(self._PARAMS)),
            patch.object(vt, "_get_phase_d_gateway", lambda: None),
            patch.object(vt, "_get_risk_engine", lambda: None),
            patch.object(vt, "_select_budget_multiplier", lambda c: 1.0),
            patch.object(vt, "AUTO_EXECUTE", True),
            patch.object(vt, "_log", lambda m: None),
            patch.object(vt, "get_contract_info", lambda cl, inst: (1.0, 0.01)),
            patch.object(vt, "calc_lot_sz", size_fn),
            patch.object(vt, "_v15_place_order", lambda **k: placed.append(k) or {"ok": True}),
            patch.object(vt, "_sync_tp_sl_orders", lambda *a, **k: None),
            patch.object(vt, "_place_addon_grid_orders", lambda *a, **k: None),
            patch(
                "capital_manager.calculate_per_coin_allocation",
                lambda *a, **k: dict(self._ALLOC),
            ),
        ):
            ok = vt.execute_open_position(client, "ANTHROPIC", decision, state)

        assert ok is True
        assert len(placed) == 1
        assert placed[0]["sz"] == 24.0
        assert state["positions"]["ANTHROPIC"]["leverage"] == 3.0
        # 传给张数计算的名义 = 底仓保证金 × vol_mult × timing_mult × 实际 3x。
        pos = state["positions"]["ANTHROPIC"]
        expected_notional = (
            float(pos["base_usd"]) * float(pos["vol_mult"]) * float(pos["timing_mult"]) * 3.0
        )
        assert abs(size_fn.call_args.args[0] - expected_notional) < 1e-6


class TestGridUsesPersistedLeverage:
    def test_grid_notional_uses_pos_leverage(self):
        import v15_trader as vt

        client = MagicMock()
        client.place_order.return_value = {"ok": True, "ord_id": "o1"}
        pos = {
            "inst_id": "BTC-USDT-SWAP",
            "direction": "LONG",
            "open_price": 100.0,
            "addon_pct": 0.08,
            "addon1_usd": 100.0,
            "addon2_usd": 0.0,
            "addon3_usd": 0.0,
            "addon4_usd": 0.0,
            "vol_mult": 1.0,
            "timing_mult": 1.0,
            "leverage": 3.0,
            "ai_effective_max_addons": 1,
        }
        size_fn = MagicMock(return_value=1.0)

        with (
            patch.object(vt, "AUTO_EXECUTE", True),
            patch.object(vt, "_RAW_COINS", ["BTC"]),
            patch.object(vt, "_cancel_addon_grid_orders"),
            patch.object(vt, "get_contract_info", return_value=(1.0, 0.01)),
            patch.object(vt, "calc_lot_sz", size_fn),
        ):
            vt._place_addon_grid_orders(client, "BTC", pos)

        assert size_fn.call_count == 1
        # 100 margin × 3x = 300 notional；旧逻辑用全局 5x 得 500。
        assert size_fn.call_args.args[0] == 300.0
