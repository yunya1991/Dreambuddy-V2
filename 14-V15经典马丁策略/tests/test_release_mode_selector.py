import json

import release_mode_selector as sel

WEEK = 7 * 24 * 3600 * 1000
DAY = 24 * 3600 * 1000


def _trade(mode: str, coin: str, exit_ms: int, pnl: float, entry_ms=None):
    return {
        "mode": mode,
        "coin": coin,
        "entry_ts_ms": entry_ms if entry_ms is not None else exit_ms - DAY,
        "exit_ts_ms": exit_ms,
        "pnl_usd": pnl,
        "cost_usd": 1.0,
    }


def _config(**overrides):
    params = {
        "lookback_days": 3650,
        "min_closed_trades": 3,
        "score_drawdown_floor_usd": 100.0,
        "min_score_edge": 0.05,
        "confirmation_weeks": 2,
        "default_mode": "joint",
    }
    params.update(overrides)
    return sel.ReleaseModeSelectorConfig(**params)


def test_selector_only_uses_trades_closed_before_each_week():
    outcomes = {
        "depth_only": {
            "BTC": [
                _trade("depth_only", "BTC", 1 * DAY, 100),
                _trade("depth_only", "BTC", 2 * DAY, 100),
                _trade("depth_only", "BTC", 6 * DAY, 100),
                # 在第一周选择点之后才平仓，禁止前视。
                _trade("depth_only", "BTC", 8 * DAY, 9999),
            ]
        }
    }
    grid = [WEEK]

    artifact = sel.build_weekly_allocations(outcomes, grid, _config())
    selection = artifact["weeks"][0]["allocations"]["BTC"]

    assert selection["mode"] == "depth_only"
    assert selection["closed_trades"] == 3
    assert selection["window_end_ms"] == WEEK
    assert selection["scores"]["depth_only"]["pnl_usd"] == 300.0


def test_selector_defaults_when_evidence_is_insufficient():
    outcomes = {
        "time_only": {
            "BTC": [
                _trade("time_only", "BTC", 1 * DAY, 100),
                _trade("time_only", "BTC", 2 * DAY, 100),
            ]
        }
    }
    artifact = sel.build_weekly_allocations(outcomes, [WEEK], _config(min_closed_trades=3))
    selection = artifact["weeks"][0]["allocations"]["BTC"]

    assert selection["mode"] == "joint"
    assert selection["reason"] == "insufficient_evidence"
    assert selection["eligible_modes"] == []


def test_hysteresis_requires_consecutive_confirmation_before_switch():
    outcomes = {
        "depth_only": {
            "BTC": [
                _trade("depth_only", "BTC", 1 * DAY, 10),
                _trade("depth_only", "BTC", 2 * DAY, 10),
                _trade("depth_only", "BTC", 3 * DAY, 10),
            ]
        },
        "time_only": {
            "BTC": [
                _trade("time_only", "BTC", 1 * DAY, -10),
                _trade("time_only", "BTC", 2 * DAY, -10),
                _trade("time_only", "BTC", 3 * DAY, -10),
                # 第二周前出现的新证据；第二周仅第一次确认，不能立即切换。
                _trade("time_only", "BTC", 8 * DAY, 500),
                _trade("time_only", "BTC", 9 * DAY, 500),
                _trade("time_only", "BTC", 10 * DAY, 500),
            ]
        },
        "joint": {"BTC": []},
    }
    grid = [WEEK, 2 * WEEK, 3 * WEEK]

    artifact = sel.build_weekly_allocations(outcomes, grid, _config())
    modes = [week["allocations"]["BTC"]["mode"] for week in artifact["weeks"]]
    pending = [week["allocations"]["BTC"].get("pending_mode") for week in artifact["weeks"]]
    switched = [week["allocations"]["BTC"]["switched"] for week in artifact["weeks"]]

    assert modes == ["depth_only", "depth_only", "time_only"]
    assert pending[1] == "time_only"
    # 第一周从默认 joint 选择 depth 也算一次 allocation 切换。
    assert switched == [True, False, True]
    assert artifact["latest"]["BTC"]["mode"] == "time_only"


def test_provider_returns_latest_effective_allocation_and_round_trips_json(tmp_path):
    artifact = {
        "schema": sel.ALLOCATION_SCHEMA,
        "weeks": [
            {
                "week_key": "2027W01",
                "as_of_ms": WEEK,
                "valid_from_ms": WEEK,
                "allocations": {
                    "BTC": {"mode": "depth_only", "selected_by": "test"},
                },
            },
            {
                "week_key": "2027W02",
                "as_of_ms": 2 * WEEK,
                "valid_from_ms": 2 * WEEK,
                "allocations": {
                    "BTC": {"mode": "time_only", "selected_by": "test"},
                },
            },
        ],
        "latest": {"BTC": {"mode": "time_only"}},
    }
    path = tmp_path / "alloc.json"
    path.write_text(json.dumps(artifact), encoding="utf-8")

    provider = sel.WeeklyAllocationProvider.from_json_file(path)
    assert provider.mode_for("BTC", WEEK - 1, default="joint") == "joint"
    assert provider.mode_for("BTC", WEEK, default="joint") == "depth_only"
    choice = provider.selection_for("btc", 2 * WEEK + DAY)
    assert choice["mode"] == "time_only"
    assert choice["week_key"] == "2027W02"
    assert provider.mode_for("MISSING", 3 * WEEK, default="joint") == "joint"


def test_monday_floor_aligns_to_utc_monday():
    # 2027-01-06T00:00Z 是周三；周一生成点应为 2027-01-04T00:00Z。
    wednesday = 1799193600000
    assert sel.monday_floor_ms(wednesday) == 1799020800000


def test_backtest_trade_outcome_uses_bar_close_to_avoid_lookahead():
    rows = [{"t": 1000}, {"t": 1000 + 4 * 3600 * 1000}]
    trade = {
        "entry_idx": 0,
        "exit_idx": 1,
        "pnl_usd": 12.5,
        "transaction_cost_usd": 1.2,
        "funding_cost_usd": 0.3,
    }
    outcome = sel.outcome_from_backtest_trade("btc", "joint", trade, rows, 4 * 3600 * 1000)
    assert outcome["exit_ts_ms"] == rows[1]["t"] + 4 * 3600 * 1000
    assert outcome["entry_ts_ms"] == rows[0]["t"] + 4 * 3600 * 1000
    assert outcome["cost_usd"] == 1.5
    assert outcome["pnl_usd"] == 12.5


def test_weekly_grid_contains_weekly_points():
    start = 1799020800000  # 2027-01-04T00:00Z Monday
    grid = sel.weekly_grid(start, start + 2 * WEEK)
    assert grid == [start, start + WEEK, start + 2 * WEEK]
