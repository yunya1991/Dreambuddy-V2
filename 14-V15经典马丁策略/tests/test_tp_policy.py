import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_LIB = _ROOT / "lib"
_CORE = _ROOT / "core"
for _p in (_LIB, _CORE):
    if str(_p) not in sys.path:
        # V15 测试沿用既有模块导入引导
        sys.path.insert(0, str(_p))  # noqa: guard-sys-path


def test_stock_profile_matches_user_range():
    import tp_policy as tp

    p = tp.profile_for_asset_class("us_stock")
    assert p["base_pct"] == pytest.approx(0.05)
    assert p["cap_pct"] == pytest.approx(0.05)
    assert p["floor_pct"] == pytest.approx(0.02)
    assert p["decay_start_hours"] == 24
    assert p["decay_end_hours"] == 72


def test_stock_decay_5_to_2_over_24_to_72_hours():
    import tp_policy as tp

    p = tp.profile_for_asset_class("us_stock")
    assert tp.decay_tp_pct(0.05, 0, p) == pytest.approx(0.05)
    assert tp.decay_tp_pct(0.05, 24, p) == pytest.approx(0.05)
    assert tp.decay_tp_pct(0.05, 48, p) == pytest.approx(0.035)
    assert tp.decay_tp_pct(0.05, 72, p) == pytest.approx(0.02)
    assert tp.decay_tp_pct(0.05, 200, p) == pytest.approx(0.02)


def test_crypto_profile_keeps_legacy_4_to_8_and_floor_4():
    import tp_policy as tp

    p = tp.profile_for_asset_class("crypto")
    assert p["floor_pct"] == pytest.approx(0.04)
    assert p["cap_pct"] == pytest.approx(0.08)
    assert tp.decay_tp_pct(0.08, 48, p) == pytest.approx(0.06)
    assert tp.decay_tp_pct(0.08, 200, p) == pytest.approx(0.04)


def test_target_price_direction_and_invalid_hours():
    import tp_policy as tp

    p = tp.profile_for_asset_class("us_stock")
    assert tp.target_price(100.0, "LONG", 0.05, 0, p) == pytest.approx(105.0)
    assert tp.target_price(100.0, "SHORT", 0.05, 0, p) == pytest.approx(95.0)
    # 异常持仓时长按 0h 处理，不能把 TP 打成 0 或负。
    assert tp.target_price(100.0, "LONG", 0.05, None, p) == pytest.approx(105.0)


def test_estimate_exit_cost_uses_notional_and_duration():
    import tp_policy as tp

    cost = tp.estimate_exit_cost_usd(
        open_notional=100.0,
        exit_notional=102.0,
        duration_hours=72.0,
        fee_rate=0.0005,
        funding_rate_per_8h=0.0001,
        avg_notional=101.0,
    )
    # 开/平仓手续费 0.05 + 0.051；资金费 9×0.0001×101=0.0909
    assert cost == pytest.approx(0.1919, abs=1e-6)


def test_backtest_tp_price_decays_from_last_addon_time():
    import tp_policy as tp
    import v15_backtest as bt

    profile = tp.profile_for_asset_class("us_stock")
    pos = {
        "entry_idx": 0,
        "last_addon_idx": 10,
        "current_level": 1,
        "entry_price": 100.0,
        "direction": "LONG",
        "base_tp_pct": 0.05,
        "tp_pct": 0.05,
    }
    # 第 22 根 bar：距最后一次加仓 12 根 4H=48h，5% 线性衰减到 3.5%。
    assert bt._resolve_position_tp_price(pos, 22, profile) == pytest.approx(103.5)

    pos["current_level"] = 0
    pos["entry_idx"] = 10
    assert bt._resolve_position_tp_price(pos, 22, profile) == pytest.approx(103.5)


def test_backtest_can_isolate_tp_from_signal_vol_mult():
    import v15_backtest as bt

    assert bt._scale_level_by_signal_vol(0.05, 0.7, enabled=False) == pytest.approx(0.05)
    assert bt._scale_level_by_signal_vol(0.05, 0.7, enabled=True) == pytest.approx(0.035)


def test_backtest_exit_cost_includes_fees_and_accrued_funding():
    import v15_backtest as bt

    pos = {
        "total_cost": 100.0,
        "total_size": 1.0,
        "funding_cost_usd": 0.09,
    }
    cost = bt._exit_transaction_cost_usd(pos, exit_price=102.0, fee_rate=0.0005)
    assert cost == pytest.approx(0.191, abs=1e-9)

    stop_cost = bt._exit_transaction_cost_usd(
        pos,
        exit_price=102.0,
        fee_rate=0.0005,
        slippage_rate=0.0005,
        is_take_profit=False,
    )
    # 额外平仓名义 102 × 5bp = 0.051。
    assert stop_cost == pytest.approx(0.242, abs=1e-9)
