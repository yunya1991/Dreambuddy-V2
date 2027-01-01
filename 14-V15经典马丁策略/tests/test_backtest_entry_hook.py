"""V15 回测器可选风险入场钩子的集成测试。"""

from __future__ import annotations

import pytest
import v15_backtest as bt

H4_MS = 4 * 3_600_000


def _candle(ts: int, open_: float, high: float, low: float, close: float) -> dict:
    return {
        "t": ts,
        "o": open_,
        "h": high,
        "l": low,
        "c": close,
        "v": 1000.0,
    }


def _klines_with_one_addon_then_tp(n: int = 240) -> list[dict]:
    """前 200 根横盘，第 201 根触发首层加仓，第 202 根触发初始 TP。"""

    rows: list[dict] = []
    start = 1_700_000_000_000
    for i in range(n):
        ts = start + i * H4_MS
        if i == 200:
            rows.append(_candle(ts, 100.0, 100.4, 99.7, 100.0))
        elif i == 201:
            rows.append(_candle(ts, 100.0, 100.2, 91.0, 92.0))
        elif i == 202:
            rows.append(_candle(ts, 92.0, 105.0, 91.5, 104.5))
        else:
            # 轻微波动，避免指标除零；不改变 100 附近的基础结构。
            close = 100.0 + (0.1 if i % 2 == 0 else -0.1)
            rows.append(_candle(ts, 100.0, 100.3, 99.7, close))
    return rows


@pytest.fixture
def patched_signal_and_data(monkeypatch):
    klines = _klines_with_one_addon_then_tp()
    monkeypatch.setattr(
        bt,
        "v15_decision",
        lambda *a, **k: {"action": "OPEN_BULL", "confidence": 80, "vol_mult": 1.0},
    )
    # 关闭自动 BTC 风向标仍可能准备 BTC 数据；统一返回同结构 K 线，避免联网。
    monkeypatch.setattr(bt, "fetch_klines", lambda *a, **k: klines)
    return klines


def _run(klines, hook, *, max_addons=4):
    return bt.run_backtest(
        "TST",
        klines=klines,
        initial_capital=10_000.0,
        base_position_pct=0.10,
        max_addons=max_addons,
        confidence_threshold=0,
        long_only=True,
        use_btc_windvane=False,
        use_direction_gate=True,
        use_elder_ray=False,
        use_atr=False,
        use_kelly=False,
        use_trailing_tp=False,
        entry_risk_hook=hook,
    )


def test_entry_hook_can_block_open(patched_signal_and_data):
    contexts = []

    def hook(ctx):
        contexts.append(ctx)
        return {"allowed": False, "reason_codes": ["TEST_MACRO_BLOCK"]}

    result = _run(patched_signal_and_data, hook)

    assert result["metrics"]["total_trades"] == 0
    assert contexts, "hook should be called on an OPEN_BULL candidate"
    assert contexts[0]["direction"] == "LONG"
    assert contexts[0]["bar"]["t"] > 0


def test_risk_size_mult_scales_base_and_addon(patched_signal_and_data):
    def full_size(_ctx):
        return {"allowed": True, "size_mult": 1.0, "reason_codes": []}

    def half_size(_ctx):
        return {
            "allowed": True,
            "size_mult": 0.5,
            "reason_codes": ["COIN_SHORT_HEAT"],
        }

    full = _run(patched_signal_and_data, full_size)
    half = _run(patched_signal_and_data, half_size)

    full_trade = next(t for t in full["trades"] if t["entry_idx"] == 200)
    half_trade = next(t for t in half["trades"] if t["entry_idx"] == 200)
    base_addon = next(f for f in full_trade["layer_fills"] if f["level"] == 1)["notional"]
    half_addon = next(f for f in half_trade["layer_fills"] if f["level"] == 1)["notional"]
    assert half_addon == pytest.approx(base_addon * 0.5, rel=1e-6)
    assert half_trade["risk_size_mult"] == pytest.approx(0.5)
    assert "COIN_SHORT_HEAT" in half_trade["risk_reason_codes"]


def test_hook_can_supply_profile_ratios_and_grid_spacing(patched_signal_and_data):
    def defensive(_ctx):
        return {
            "allowed": True,
            "size_mult": 1.0,
            "addon_spacing_mult": 2.0,
            "addon_size_ratios": [0.7, 0.7, 0.7, 0.7],
            "reason_codes": ["COIN_SHORT_HEAT"],
        }

    result = _run(patched_signal_and_data, defensive)
    trade = next(t for t in result["trades"] if t["entry_idx"] == 200)

    # 初始网格间距扩大一倍后，-9% 的 K 线不应触发原 -8% 首层加仓。
    assert trade["levels_used"] == 1
    assert trade["addon_spacing_mult"] == pytest.approx(2.0)
    assert trade["risk_reason_codes"] == ["COIN_SHORT_HEAT"]


def test_hook_profile_ratio_is_recorded_on_addon(patched_signal_and_data):
    def profile(_ctx):
        return {
            "allowed": True,
            "size_mult": 1.0,
            "addon_size_ratios": [0.42, 0.42, 0.42, 0.42],
            "reason_codes": ["PROFILE_BASE22_EQUAL"],
        }

    result = _run(patched_signal_and_data, profile)
    trade = next(t for t in result["trades"] if t["entry_idx"] == 200)
    first_addon = next(f for f in trade["layer_fills"] if f["level"] == 1)

    assert first_addon["size_ratio_to_base"] == pytest.approx(0.42)
    assert trade["addon_size_ratios"][0] == pytest.approx(0.42)


def test_entry_hook_can_cap_addon_layers(patched_signal_and_data):
    def no_addons(_ctx):
        return {"allowed": True, "size_mult": 1.0, "max_addons": 0}

    result = _run(patched_signal_and_data, no_addons)

    trade = next(t for t in result["trades"] if t["entry_idx"] == 200)
    assert trade["levels_used"] == 1
    assert [f["level"] for f in trade["layer_fills"]] == [0]
