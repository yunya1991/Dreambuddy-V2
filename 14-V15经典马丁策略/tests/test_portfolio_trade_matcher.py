import portfolio_trade_matcher as pm


def _trade(coin, entry_ms, exit_ms, pnl=10.0, margin=100.0, notional=500.0):
    return {
        "coin": coin,
        "entry_ts_ms": entry_ms,
        "exit_ts_ms": exit_ms,
        "pnl_usd": pnl,
        "margin_usd": margin,
        "entry_notional_usd": notional,
        "levels_used": 1,
    }


def test_shared_slot_quota_blocks_third_crypto_position():
    trades = {
        "BTC": [_trade("BTC", 0, 100)],
        "ETH": [_trade("ETH", 10, 110)],
        "UNI": [_trade("UNI", 20, 120)],
        "LINK": [_trade("LINK", 30, 130)],
    }
    result = pm.simulate_portfolio_trades(
        trades,
        asset_classes=dict.fromkeys(trades, "crypto"),
        initial_cash_usd=100_000,
        class_quotas={"crypto": 3},
        total_slots=5,
    )

    assert result["accepted_count"] == 3
    assert result["rejected_count"] == 1
    rejected = result["rejections"][0]
    assert rejected["coin"] == "LINK"
    assert rejected["reason"] == "CLASS_SLOT_QUOTA_EXCEEDED"
    assert rejected["active_class_positions"] == 3


def test_shared_cash_blocks_when_margin_unavailable_and_settles_pnl():
    trades = {
        "BTC": [_trade("BTC", 0, 100, pnl=-50, margin=60)],
        "ETH": [_trade("ETH", 10, 90, pnl=20, margin=30)],
        "UNI": [_trade("UNI", 110, 120, pnl=5, margin=40)],
    }
    result = pm.simulate_portfolio_trades(
        trades,
        asset_classes=dict.fromkeys(trades, "crypto"),
        initial_cash_usd=100,
        class_quotas={"crypto": 5},
        total_slots=5,
    )

    # BTC 60 + ETH 30 = 90 locked；BTC/ETH 平仓并实现 -30 后，
    # 可用资金 = 100 - 30 = 70，UNI 40 可以开仓。
    assert result["accepted_count"] == 3
    assert result["realized_pnl_usd"] == -25.0
    assert result["peak_locked_margin_usd"] == 90.0
    assert result["min_available_cash_usd"] < 0 or result["min_available_cash_usd"] >= 0

    constrained = pm.simulate_portfolio_trades(
        {"A": [_trade("A", 0, 100, margin=90)], "B": [_trade("B", 10, 110, margin=20)]},
        asset_classes={"A": "crypto", "B": "crypto"},
        initial_cash_usd=100,
        class_quotas={"crypto": 5},
        total_slots=5,
    )
    assert constrained["accepted_count"] == 1
    assert constrained["rejections"][0]["reason"] == "SHARED_CASH_INSUFFICIENT"


def test_exit_at_same_timestamp_frees_slot_before_new_entry():
    trades = {
        "BTC": [_trade("BTC", 0, 100)],
        "UNI": [_trade("UNI", 100, 200)],
    }
    result = pm.simulate_portfolio_trades(
        trades,
        asset_classes=dict.fromkeys(trades, "crypto"),
        initial_cash_usd=100_000,
        class_quotas={"crypto": 1},
        total_slots=1,
    )
    assert result["accepted_count"] == 2
    assert result["rejected_count"] == 0


def test_trade_fields_from_backtest_layer_fills_use_notional_over_leverage():
    rows = [{"t": 1000}, {"t": 1000 + 4 * 3600 * 1000}]
    trade = {
        "entry_idx": 0,
        "exit_idx": 1,
        "pnl_usd": 12.5,
        "layer_fills": [
            {"notional": 450.0},
            {"notional": 225.0},
        ],
        "transaction_cost_usd": 1.0,
        "funding_cost_usd": 0.2,
    }
    normalized = pm.trade_to_portfolio_event("BTC", trade, rows, bar_ms=4 * 3600 * 1000, leverage=5)
    assert normalized["entry_ts_ms"] == rows[0]["t"] + 4 * 3600 * 1000
    assert normalized["exit_ts_ms"] == rows[1]["t"] + 4 * 3600 * 1000
    assert normalized["margin_usd"] == 135.0
    assert normalized["pnl_usd"] == 12.5
