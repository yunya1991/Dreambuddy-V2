"""v2 保证金 envelope 口径回归测试。

设计（2026-12-31 用户确认）：
- per_coin_budget = 首单 + 全部启用加仓网格的真实保证金合计；
- 单币标准 16% 权益，强度带 10%~20%；
- 账户级口径：外部仓位（如 SOL）也占用 80% 总保证金额度；
- 交易层不得再用 decision.vol_mult/size_mult 二次缩放 v2 预算；
- v1 旧仓保留旧公式，避免存量网格补挂数量突变。
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "core", _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        # V15 测试沿用既有 core/lib 导入引导
        sys.path.insert(0, sp)  # noqa: guard-sys-path


def _cap(eq=1000.0, avail=1000.0, used=0.0):
    return {
        "mode": "dynamic",
        "budget_source": "test",
        "fallback_used": False,
        "total_eq": eq,
        "avail_balance": avail,
        "used_margin": used,
    }


def _patch_target_env(cm, **overrides):
    defaults = {
        "V15_MARGIN_TARGET_PCT": 0.80,
        "V15_ENVELOPE_CENTER_MULT": 1.0,
        "V15_COIN_BUDGET_MIN_RATIO": 0.625,
        "V15_COIN_BUDGET_MAX_RATIO": 1.25,
        "V15_COIN_MARGIN_CAP_PCT": 0.20,
        "V15_BASE_ENVELOPE_RATIO": 0.22,
        "MAX_CONCURRENT_POSITIONS": 5,
        "MAX_ADDONS_PER_POSITION": 3,
        "BASE_POSITION_PCT": 0.22,
        "ADDON1_PCT": 0.05,
        "ADDON2_PCT": 0.10,
        "ADDON3_PCT": 0.20,
        "ADDON4_PCT": 0.35,
        "MIN_MARGIN_USD": 12.0,
        "V15_DYNAMIC_MIN_MARGIN": False,
        "V15_AVAIL_CASH_BUFFER": 1.10,
        # 本文件原有 envelope 用例固定 risk_on/static；defensive 新默认另由策略测试覆盖。
        "V15_BUDGET_TIER_DEFAULT": "risk_on",
        "V15_BUDGET_TIER_MODE": "static",
        "V15_CLASS_BUDGET_ENABLED": True,
        "V15_CLASS_QUOTA_ENFORCE": True,
        "V15_SLOT_GROUP_QUOTAS_RAW": "",
        "V15_SLOT_GROUP_HARD_CAPS_RAW": "",
        "V15_CLASS_BUDGET_WEIGHTS_RAW": "",
    }
    defaults.update(overrides)
    return patch.multiple(cm, **defaults)


def _call(cm, **kw):
    kwargs = {
        "confidence": 50,
        "elder_ray": None,
        "pos_count_override": 0,
        "budget_multiplier": 1.0,
    }
    kwargs.update(kw)
    return cm.calculate_per_coin_allocation("UNI", **kwargs)


class TestMarginEnvelopeAllocation:
    def test_standard_envelope_equals_16pct_and_sums_layers(self):
        import capital_manager as cm

        with (
            _patch_target_env(cm),
            patch.object(cm, "_resolve_capital_budget", return_value=_cap()),
            patch(
                "strategy_params.get_coin_strategy_params",
                return_value={"volatility": {"vol_ratio": 1.0}},
            ),
        ):
            alloc = _call(cm)

        assert alloc["budget_schema"] == "margin_envelope_v2"
        # 1000 × 80% / 5 = 160
        assert alloc["per_coin_budget"] == 160.0
        assert alloc["planned_margin_total"] == 160.0
        layers = [
            alloc["base_usd"],
            alloc["addon1_usd"],
            alloc["addon2_usd"],
            alloc["addon3_usd"],
        ]
        assert abs(sum(layers) - 160.0) < 0.05
        assert alloc["addon4_usd"] == 0.0
        # 默认 normalized：22/5/10/20 原始比例在启用层内归一化。
        assert alloc["layer_profile"] == "normalized"
        assert alloc["layer_weights"][0] == pytest.approx(22 / 57, abs=1e-6)
        assert alloc["base_usd"] == pytest.approx(160.0 * 22 / 57, abs=0.05)
        assert alloc["base_usd"] / alloc["addon1_usd"] == pytest.approx(22 / 5, rel=1e-3)
        assert alloc["addon2_usd"] / alloc["addon1_usd"] == pytest.approx(2.0, rel=1e-3)
        assert alloc["addon3_usd"] / alloc["addon1_usd"] == pytest.approx(4.0, rel=1e-3)

    @pytest.mark.parametrize(
        "profile,expected",
        [
            (
                "base22_equal",
                [0.22, 0.26, 0.26, 0.26],
            ),
            (
                "base22_pyramid",
                [0.22, 0.78 * 5 / 35, 0.78 * 10 / 35, 0.78 * 20 / 35],
            ),
        ],
    )
    def test_layer_profiles_share_same_envelope_total(self, profile, expected):
        import capital_manager as cm

        with (
            _patch_target_env(cm),
            patch.object(cm, "V15_LAYER_PROFILE", "normalized", create=True),
            patch.object(cm, "_resolve_capital_budget", return_value=_cap()),
            patch(
                "strategy_params.get_coin_strategy_params",
                return_value={"volatility": {"vol_ratio": 1.0}},
            ),
        ):
            alloc = _call(cm, layer_profile=profile)

        assert alloc["layer_profile"] == profile
        assert alloc["layer_weights"] == pytest.approx(expected, abs=1e-6)
        layers = [
            alloc["base_usd"],
            alloc["addon1_usd"],
            alloc["addon2_usd"],
            alloc["addon3_usd"],
        ]
        assert sum(layers) == pytest.approx(alloc["per_coin_budget"], abs=0.05)
        assert alloc["per_coin_budget"] == pytest.approx(160.0, abs=1e-6)

    def test_three_profiles_keep_budget_envelope_invariant(self):
        import capital_manager as cm

        results = {}
        for profile in ("normalized", "base22_equal", "base22_pyramid"):
            with (
                _patch_target_env(cm),
                patch.object(cm, "V15_LAYER_PROFILE", "normalized", create=True),
                patch.object(cm, "_resolve_capital_budget", return_value=_cap()),
                patch(
                    "strategy_params.get_coin_strategy_params",
                    return_value={"volatility": {"vol_ratio": 1.0}},
                ),
            ):
                results[profile] = _call(cm, layer_profile=profile)

        for alloc in results.values():
            assert alloc["per_coin_budget"] == pytest.approx(160.0)
            assert alloc["planned_margin_total"] == pytest.approx(160.0)
        assert (
            results["normalized"]["envelope_bounds"] == results["base22_equal"]["envelope_bounds"]
        )

    def test_class_budget_caps_envelope_and_audits_fields(self):
        import asset_budget_policy as abp
        import capital_manager as cm

        klass_policy = abp.build_class_budget(
            asset_class="crypto",
            equity=1000.0,
            total_slots=5,
            slot_quota=3,
            budget_tier="risk_on",
            class_used_margin=360.0,
            class_positions=1,
        )
        # target=480, remaining=120, per-coin standard=160。
        assert klass_policy["class_budget_remaining_usd"] == pytest.approx(120.0)

        with (
            _patch_target_env(cm),
            patch.object(cm, "_resolve_capital_budget", return_value=_cap()),
            patch(
                "strategy_params.get_coin_strategy_params",
                return_value={"volatility": {"vol_ratio": 1.0}},
            ),
        ):
            alloc = _call(
                cm,
                asset_class="crypto",
                class_budget=klass_policy,
                layer_profile="base22_pyramid",
            )

        assert alloc["allowed"] is True
        assert alloc["asset_class"] == "crypto"
        assert alloc["budget_tier"] == "risk_on"
        assert alloc["class_target_pct"] == pytest.approx(0.48)
        assert alloc["class_budget_remaining_usd"] == pytest.approx(120.0)
        assert alloc["per_coin_budget"] == pytest.approx(120.0, abs=0.05)
        layers = [
            alloc["base_usd"],
            alloc["addon1_usd"],
            alloc["addon2_usd"],
            alloc["addon3_usd"],
        ]
        assert sum(layers) == pytest.approx(120.0, abs=0.05)

    def test_class_quota_block_prevents_allocation(self):
        import asset_budget_policy as abp
        import capital_manager as cm

        klass_policy = abp.build_class_budget(
            asset_class="us_stock",
            equity=1000.0,
            total_slots=5,
            slot_quota=2,
            budget_tier="neutral",
            class_used_margin=10.0,
            class_positions=2,
        )
        assert klass_policy["allowed_for_new_position"] is False

        with (
            _patch_target_env(cm),
            patch.object(cm, "_resolve_capital_budget", return_value=_cap()),
            patch(
                "strategy_params.get_coin_strategy_params",
                return_value={"volatility": {"vol_ratio": 1.0}},
            ),
        ):
            alloc = _call(cm, asset_class="us_stock", class_budget=klass_policy)

        assert alloc["allowed"] is False
        assert "CLASS_SLOT_QUOTA_EXCEEDED" in alloc["reason"]
        assert alloc["asset_class"] == "us_stock"
        assert alloc["budget_tier"] == "neutral"

    def test_runtime_class_budget_auto_builds_and_blocks_quota(self):
        import capital_manager as cm

        with (
            _patch_target_env(
                cm,
                V15_CLASS_BUDGET_ENABLED=True,
                V15_CLASS_QUOTA_ENFORCE=True,
                V15_CLASS_SLOT_QUOTAS_RAW="crypto:3,us_stock:2",
                # 令组硬顶等于软配额，隔离“溢出借给其他组闲置槽”的新动态行为。
                V15_SLOT_GROUP_HARD_CAPS_RAW="crypto:3,tradfi:2",
                V15_BUDGET_TIER_DEFAULT="risk_on",
                V15_BUDGET_TIER_MODE="static",
            ),
            patch.object(cm, "_resolve_capital_budget", return_value=_cap()),
            patch(
                "strategy_params.get_coin_strategy_params",
                return_value={"volatility": {"vol_ratio": 1.0}},
            ),
        ):
            alloc = _call(
                cm,
                pos_count_override=3,
                asset_class="crypto",
                class_used_margin=300.0,
                class_positions=3,
            )

        assert alloc["allowed"] is False
        assert "SLOT_GROUP_HARD_CAP_EXCEEDED" in alloc["reason"]
        assert alloc["asset_class"] == "crypto"
        assert alloc["slot_group"] == "crypto"
        assert alloc["class_positions"] == 3
        assert alloc["budget_tier"] == "risk_on"

    def test_phase_d_trim_zeroes_disabled_layers_without_reallocating(self):
        import capital_manager as cm

        alloc = {
            "base_usd": 22.0,
            "addon1_usd": 11.14,
            "addon2_usd": 22.29,
            "addon3_usd": 44.57,
            "addon4_usd": 0.0,
            "total_usd": 100.0,
            "per_coin_budget": 100.0,
            "planned_margin_total": 100.0,
        }

        trimmed = cm.apply_phase_d_addon_trim(alloc, effective_max_addons=1, baseline_max_addons=3)

        assert [
            trimmed["base_usd"],
            trimmed["addon1_usd"],
            trimmed["addon2_usd"],
            trimmed["addon3_usd"],
            trimmed["addon4_usd"],
        ] == [22.0, 11.14, 0.0, 0.0, 0.0]
        # 关档是缩减实际挂单预算，不把被删层金额重分配给保留层。
        assert trimmed["total_usd"] == pytest.approx(33.14, abs=0.01)
        # envelope/planned 字段保留开仓时的满档预算口径，供类别额度保守核算。
        assert trimmed["per_coin_budget"] == 100.0
        assert trimmed["planned_margin_total"] == 100.0
        assert trimmed["phase_d_disabled_layers"] == [2, 3]

    def test_phase_d_shadow_does_not_trim(self):
        import capital_manager as cm

        alloc = {
            "base_usd": 22.0,
            "addon1_usd": 26.0,
            "addon2_usd": 26.0,
            "addon3_usd": 26.0,
            "addon4_usd": 0.0,
            "total_usd": 100.0,
        }

        result = cm.apply_phase_d_addon_trim(
            alloc,
            effective_max_addons=1,
            baseline_max_addons=3,
            shadow=True,
        )

        assert result is alloc
        assert result["addon2_usd"] == 26.0
        assert result["addon3_usd"] == 26.0
        assert "phase_d_disabled_layers" not in result

    def test_base_envelope_share_remains_22pct_with_four_addons(self):
        import capital_manager as cm

        with (
            _patch_target_env(cm, MAX_ADDONS_PER_POSITION=4),
            patch.object(cm, "V15_BASE_ENVELOPE_RATIO", 0.22, create=True),
            patch.object(cm, "V15_LAYER_PROFILE", "base22_pyramid", create=True),
        ):
            _, weights, profile = cm._active_grid_weights(0.22, "base22_pyramid")

        assert profile == "base22_pyramid"

        assert weights[0] == pytest.approx(0.22, abs=1e-9)
        assert sum(weights) == pytest.approx(1.0)
        addon_sum = sum(weights[1:])
        assert addon_sum == pytest.approx(0.78, abs=1e-9)
        assert weights[1:] == pytest.approx(
            [0.78 * x / 0.70 for x in [0.05, 0.10, 0.20, 0.35]], abs=1e-9
        )

    def test_signal_mult_is_centered_before_envelope_band(self):
        import capital_manager as cm

        with (
            _patch_target_env(cm),
            patch.object(cm, "V15_ENVELOPE_CENTER_MULT", 1.6),
        ):
            cap = _cap()
            pool = cm._resolve_v15_budget_pool(cap)
            env = cm._compute_margin_envelope(
                cap=cap,
                pool_info=pool,
                remaining_slots=0,
                combined_mult=1.6,
                budget_multiplier=1.0,
                eff_base_pct=0.22,
                effective_min_margin=12.0,
            )

        # 原始 1.6x 是近期实盘强趋势信号的典型值；除以 1.6 后应回到 16% 中枢。
        assert env["signal_scale_centered"] == pytest.approx(1.0)
        assert env["per_coin_budget"] == pytest.approx(160.0)

    def test_max_signal_can_still_reach_20pct_cap(self):
        import capital_manager as cm

        with (
            _patch_target_env(cm),
            patch.object(cm, "V15_ENVELOPE_CENTER_MULT", 1.6),
        ):
            cap = _cap()
            pool = cm._resolve_v15_budget_pool(cap)
            env = cm._compute_margin_envelope(
                cap=cap,
                pool_info=pool,
                remaining_slots=0,
                combined_mult=2.0,
                budget_multiplier=1.0,
                eff_base_pct=0.22,
                effective_min_margin=12.0,
            )

        assert env["signal_scale_centered"] == pytest.approx(1.25)
        assert env["per_coin_budget"] == pytest.approx(200.0)

    def test_weak_signal_still_uses_10pct_floor_after_centering(self):
        import capital_manager as cm

        with (
            _patch_target_env(cm),
            patch.object(cm, "V15_ENVELOPE_CENTER_MULT", 1.6),
        ):
            cap = _cap()
            pool = cm._resolve_v15_budget_pool(cap)
            env = cm._compute_margin_envelope(
                cap=cap,
                pool_info=pool,
                remaining_slots=0,
                combined_mult=0.33,
                budget_multiplier=1.0,
                eff_base_pct=0.22,
                effective_min_margin=12.0,
            )

        assert env["signal_scale_centered"] == pytest.approx(0.20625)
        assert env["per_coin_budget"] == pytest.approx(100.0)

    def test_budget_multiplier_applies_after_signal_centering(self):
        import capital_manager as cm

        with (
            _patch_target_env(cm),
            patch.object(cm, "V15_ENVELOPE_CENTER_MULT", 1.6),
        ):
            cap = _cap()
            pool = cm._resolve_v15_budget_pool(cap)
            env = cm._compute_margin_envelope(
                cap=cap,
                pool_info=pool,
                remaining_slots=0,
                combined_mult=1.6,
                budget_multiplier=1.1,
                eff_base_pct=0.22,
                effective_min_margin=12.0,
            )

        assert env["budget_scale"] == pytest.approx(1.1)
        assert env["strength_scale"] == pytest.approx(1.1)
        assert env["per_coin_budget"] == pytest.approx(176.0)

    def test_default_center_constant_matches_endpoint_mapping(self):
        import capital_manager as cm

        assert cm.V15_ENVELOPE_CENTER_MULT == pytest.approx(1.60)

    def test_backtest_addon_ratio_normalization_defaults_equal(self):
        import v15_backtest as bt

        assert bt.normalize_addon_size_ratios(None, 3) == [1.0, 1.0, 1.0]
        assert bt.normalize_addon_size_ratios([0.5, 1.0], 3) == [0.5, 1.0, 1.0]
        assert bt.normalize_addon_size_ratios([0.5, 1.0, 2.0, 4.0], 3) == [0.5, 1.0, 2.0]

    def test_strength_is_clamped_to_20pct_band(self):
        import capital_manager as cm

        with (
            _patch_target_env(cm),
            patch.object(cm, "_resolve_capital_budget", return_value=_cap()),
            patch(
                "strategy_params.get_coin_strategy_params",
                return_value={"volatility": {"vol_ratio": 1.0}},
            ),
        ):
            # conf=100 → combined_mult 远高于 1.25，应被夹到 20% 权益。
            alloc = _call(cm, confidence=100)

        assert alloc["per_coin_budget"] == 200.0
        assert abs(alloc["total_usd"] - 200.0) < 0.05

    def test_account_wide_used_margin_below_floor_blocks_new_entry(self):
        import capital_manager as cm

        # 外部 SOL 等仓位导致已用 750/目标 800，剩余目标空间 50 < 单币下限 100，
        # 账户级口径下不再开「低于 10% 权益」的缩水新仓。
        with (
            _patch_target_env(cm),
            patch.object(
                cm,
                "_resolve_capital_budget",
                return_value=_cap(eq=1000, avail=300, used=750),
            ),
            patch(
                "strategy_params.get_coin_strategy_params",
                return_value={"volatility": {"vol_ratio": 1.0}},
            ),
        ):
            alloc = _call(cm)

        assert alloc["per_coin_budget"] == 0.0
        assert alloc["allowed"] is False
        assert "下限" in alloc["reason"]

    def test_available_cash_cap_uses_buffer(self):
        import capital_manager as cm

        with (
            _patch_target_env(cm),
            patch.object(
                cm,
                "_resolve_capital_budget",
                return_value=_cap(eq=1000, avail=150, used=0),
            ),
            patch(
                "strategy_params.get_coin_strategy_params",
                return_value={"volatility": {"vol_ratio": 1.0}},
            ),
        ):
            # 强信号 desired=200，但现金缓冲后 150/1.10=136.36 成为硬约束。
            alloc = _call(cm, confidence=100)

        assert alloc["per_coin_budget"] == pytest.approx(136.36, abs=0.1)

    def test_target_pool_reports_remaining_margin_not_notional_grossup(self):
        import capital_manager as cm

        with _patch_target_env(cm, V15_MARGIN_TARGET_PCT=0.8):
            pool = cm._resolve_v15_budget_pool(_cap(eq=1000, used=300))

        # 目标 800 - 已用 300 = 500 保证金空间；不再 ×5/2.4。
        assert pool["budget_unit"] == "margin"
        assert pool["target_margin"] == 800.0
        assert pool["budget_pool_gross"] == 500.0
        assert pool["budget_pool_net"] == 500.0


class TestAccountBalanceParsing:
    def test_account_level_avail_eq_is_used(self):
        import capital_manager as cm

        fake_client = MagicMock()
        fake_client.get_balance.return_value = {
            "ok": True,
            "total_eq": 3648.9,
            "avail_eq": 1294.67,
            "assets": {"USDT": {"avail": 1294.67, "frozen": 2359.3}},
        }
        with patch.object(cm, "_get_okx_client", return_value=fake_client):
            bal = cm.get_account_balance()

        assert bal["avail_balance"] == 1294.67
        assert bal["used_margin"] == 2359.3


class TestTraderEnvelopeV2NoSignalRescale:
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

    def _alloc(self):
        return {
            "allowed": True,
            "budget_schema": "margin_envelope_v2",
            "base_usd": 40.0,
            "addon1_usd": 8.0,
            "addon2_usd": 18.0,
            "addon3_usd": 34.0,
            "addon4_usd": 0.0,
            "total_usd": 100.0,
            "per_coin_budget": 100.0,
            "degraded": [],
            "max_position_usd": None,
            "max_total_notional_usd": None,
            "budget_pool_gross": 500.0,
            "budget_pool_net": 500.0,
            "v15_used_deducted": 0.0,
            "pool_size_usdt": 700.0,
            "effective_min_margin": 12.0,
            "adjustments": {},
        }

    def _patch_common(self, vt, client, size_fn, alloc):
        return (
            patch.object(vt, "_get_dynamic_params", lambda *a, **k: dict(self._PARAMS)),
            patch.object(vt, "_get_phase_d_gateway", lambda: None),
            patch.object(vt, "_get_phase_e_gateway", lambda: None),
            patch.object(vt, "_get_risk_engine", lambda: None),
            patch.object(vt, "_select_budget_multiplier", lambda c: 1.0),
            patch.object(vt, "AUTO_EXECUTE", True),
            patch.object(vt, "_log", lambda m: None),
            patch.object(vt, "get_contract_info", lambda cl, inst: (1.0, 0.01)),
            patch.object(vt, "calc_lot_sz", size_fn),
            patch.object(
                vt,
                "_v15_place_order",
                lambda **k: {"ok": True, "ord_id": "x", "sz": k["sz"]},
            ),
            patch.object(vt, "_sync_tp_sl_orders", lambda *a, **k: None),
            patch.object(vt, "_place_addon_grid_orders", lambda *a, **k: None),
            patch(
                "capital_manager.calculate_per_coin_allocation",
                lambda *a, **k: dict(alloc),
            ),
        )

    def test_open_uses_envelope_without_vol_or_size_mult(self):
        import v15_trader as vt

        state = {"positions": {}, "total_trades": 0}
        decision = {
            "confidence": 62,
            "action": "OPEN_BULL",
            "tier": 8,
            "vol_mult": 0.7,
            "size_mult": 0.5,
        }
        size_fn = MagicMock(return_value=20.0)
        client = MagicMock()
        client.set_leverage.return_value = {"code": "0"}
        client.get_leverage_info.return_value = {
            "ok": True,
            "rows": [{"posSide": "long", "lever": "5"}],
        }
        client.get_balance.return_value = {"ok": True, "avail_eq": 10000.0}

        with contextlib.ExitStack() as stack:
            for ctx in self._patch_common(vt, client, size_fn, self._alloc()):
                stack.enter_context(ctx)
            ok = vt.execute_open_position(client, "UNI", decision, state)

        assert ok is True
        # base margin $40 × 5x = $200；旧逻辑会再乘 0.7×0.5。
        assert size_fn.call_args.args[0] == pytest.approx(200.0)
        pos = state["positions"]["UNI"]
        assert pos["budget_schema"] == "margin_envelope_v2"
        assert pos["signal_vol_mult"] == 0.7
        assert pos["signal_size_mult"] == 0.5
        assert pos["vol_mult"] == 1.0

    def test_stock_open_persists_asset_tp_profile(self):
        import v15_trader as vt

        state = {"positions": {}, "total_trades": 0}
        decision = {"confidence": 62, "action": "OPEN_BULL", "tier": 8}
        size_fn = MagicMock(return_value=20.0)
        client = MagicMock()
        client.set_leverage.return_value = {"code": "0"}
        client.get_leverage_info.return_value = {
            "ok": True,
            "rows": [{"posSide": "long", "lever": "5"}],
        }
        client.get_balance.return_value = {"ok": True, "avail_eq": 10000.0}

        with contextlib.ExitStack() as stack:
            for ctx in self._patch_common(vt, client, size_fn, self._alloc()):
                stack.enter_context(ctx)
            ok = vt.execute_open_position(client, "NET", decision, state)

        assert ok is True
        pos = state["positions"]["NET"]
        assert pos["asset_class"] == "us_stock"
        assert pos["take_profit_pct"] == pytest.approx(0.05)
        assert pos["tp_profile"]["profile_schema"] == "asset_tp_profile_v1"
        assert pos["tp_profile"]["floor_pct"] == pytest.approx(0.02)
        assert pos["tp_profile"]["decay_end_hours"] == 72.0

    def test_insufficient_available_margin_blocks_before_order(self):
        import v15_trader as vt

        state = {"positions": {}, "total_trades": 0}
        decision = {"confidence": 62, "action": "OPEN_BULL", "tier": 8}
        size_fn = MagicMock(return_value=20.0)
        client = MagicMock()
        client.set_leverage.return_value = {"code": "0"}
        client.get_leverage_info.return_value = {
            "ok": True,
            "rows": [{"posSide": "long", "lever": "5"}],
        }
        # 连首单 $40 都不够；full envelope $100 更不够。
        client.get_balance.return_value = {"ok": True, "avail_eq": 20.0}
        place = MagicMock(return_value={"ok": True})

        with contextlib.ExitStack() as stack:
            for ctx in self._patch_common(vt, client, size_fn, self._alloc()):
                stack.enter_context(ctx)
            stack.enter_context(patch.object(vt, "_v15_place_order", place))
            ok = vt.execute_open_position(client, "UNI", decision, state)

        assert ok is False
        place.assert_not_called()
        assert "UNI" not in state["positions"]


class TestGridSchemaScaling:
    def _run_grid(self, schema, vol_mult, addon_usd=10.0):
        import v15_trader as vt

        size_fn = MagicMock(return_value=1.0)
        client = MagicMock()
        client.place_order.return_value = {"ok": True, "ord_id": "o1"}
        pos = {
            "inst_id": "UNI-USDT-SWAP",
            "direction": "LONG",
            "open_price": 100.0,
            "addon_pct": 0.08,
            "addon1_usd": addon_usd,
            "addon2_usd": 0.0,
            "addon3_usd": 0.0,
            "addon4_usd": 0.0,
            "leverage": 5.0,
            "timing_mult": 1.0,
            "ai_effective_max_addons": 1,
        }
        if schema:
            pos["budget_schema"] = schema
        if vol_mult is not None:
            pos["vol_mult"] = vol_mult

        with (
            patch.object(vt, "AUTO_EXECUTE", True),
            patch.object(vt, "_RAW_COINS", ["UNI"]),
            patch.object(vt, "_cancel_addon_grid_orders"),
            patch.object(vt, "get_contract_info", return_value=(1.0, 1.0)),
            patch.object(vt, "calc_lot_sz", size_fn),
        ):
            vt._place_addon_grid_orders(client, "UNI", pos)
        return size_fn.call_args.args[0]

    def test_v2_grid_uses_envelope_without_vol_mult(self):
        notional = self._run_grid("margin_envelope_v2", vol_mult=0.35)
        # $10 layer margin × 5x = $50；v2 忽略旧信号 vol_mult。
        assert notional == pytest.approx(50.0)

    def test_legacy_grid_keeps_vol_mult_formula(self):
        notional = self._run_grid(None, vol_mult=0.35)
        # 旧仓：$10 × 0.35 × 5x = $17.5。
        assert notional == pytest.approx(17.5)
