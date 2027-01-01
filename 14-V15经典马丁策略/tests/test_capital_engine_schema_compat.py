"""CapitalManagerEngine 旧 state schema 向前兼容测试。

线上 engine_state.json 的 current_params 曾被优化器返回的 8 个智能参数整体覆盖，
缺少 tp_pct_btc / base_position_pct / leverage / addon* 等资金字段。引擎读取后
必须与当前默认 schema 合并，避免月度任务在第一轮回测即 KeyError。
"""

import json

import capital_manager_engine as cme
import pytest

PARTIAL_SMART_PARAMS = {
    "trailing_atr_mult": 1.0,
    "trailing_start_ratio": 0.8,
    "elder_ray_floor": 0.9,
    "elder_ray_ceil": 1.5,
    "btc_windvane_confirm_days": 3,
    "max_base_holding_hours": 29.9,
    "max_post_addon_hours": 37.7,
    "golden_window_hours": 11.1,
}


@pytest.fixture
def engine_env(tmp_path, monkeypatch):
    state_file = tmp_path / "engine_state.json"
    history_file = tmp_path / "optimization_history.json"
    config_file = tmp_path / ".env.v15"
    monkeypatch.setattr(cme, "STATE_FILE", state_file)
    monkeypatch.setattr(cme, "OPTIMIZATION_HISTORY", history_file)
    monkeypatch.setattr(cme, "CONFIG_FILE", config_file)

    def make_engine(state_payload=None, config_text=""):
        if state_payload is not None:
            state_file.write_text(json.dumps(state_payload), encoding="utf-8")
        config_file.write_text(config_text, encoding="utf-8")
        return cme.CapitalManagerEngine()

    return make_engine


def test_load_state_merges_partial_current_params_with_defaults(engine_env):
    engine = engine_env(
        {
            "current_params": dict(PARTIAL_SMART_PARAMS),
            "optimization_count": 1,
        }
    )

    params = engine.state["current_params"]
    defaults = engine._get_default_params()

    # 旧的优化结果必须保留
    assert params["trailing_atr_mult"] == pytest.approx(1.0)
    assert params["golden_window_hours"] == pytest.approx(11.1)

    # 缺失的资金/回测字段由默认 schema 补齐
    for key in (
        "tp_pct_btc",
        "base_position_pct",
        "leverage",
        "addon1_pct",
        "addon2_pct",
        "addon3_pct",
        "max_concurrent_positions",
        "total_budget",
    ):
        assert key in params, key
        assert params[key] == defaults[key], key


def test_run_backtest_accepts_legacy_partial_params(engine_env, monkeypatch):
    import v15_backtest as vbt

    engine = engine_env(
        {
            "current_params": dict(PARTIAL_SMART_PARAMS),
            "optimization_count": 1,
        }
    )

    candles = [{"close": 100.0} for _ in range(220)]
    monkeypatch.setattr(vbt, "fetch_klines", lambda *args, **kwargs: candles)
    monkeypatch.setattr(vbt, "calc_30d_volatility", lambda klines: 0.02)

    captured = {}

    def fake_backtest(**kwargs):
        captured.update(kwargs)
        return {
            "metrics": {
                "total_return_pct": 0.0,
                "max_drawdown_pct": 0.0,
                "sharpe_ratio": 0.0,
                "win_rate": 0.0,
                "total_trades": 0,
            },
            "trades": [],
        }

    monkeypatch.setattr(vbt, "run_backtest", fake_backtest)

    result = engine.run_backtest(["BTC"])

    assert result["total_trades"] == 0
    assert "custom_tp_pct" not in captured
    profile = captured["tp_profile"]
    assert profile["asset_class"] == "crypto"
    assert profile["floor_pct"] == pytest.approx(0.04)
    assert captured["apply_signal_vol_to_levels"] is False


def test_run_optimization_persists_and_writes_complete_params(engine_env, monkeypatch):
    config_text = "\n".join(
        [
            "BASE_POSITION_PCT=0.22",
            "LEVERAGE=5",
            "ADDON1_PCT=0.20",
            "ADDON2_PCT=0.05",
            "ADDON3_PCT=0.10",
            "MAX_CONCURRENT_POSITIONS=5",
            "TREND_FILTER_MODE=none",
            "TREND_FILTER_PERIOD=200",
            "V15_MAX_BASE_HOLDING_HOURS=48",
            "V15_MAX_POST_ADDON_HOURS=24",
            "V15_GOLDEN_WINDOW_HOURS=12",
        ]
    )
    engine = engine_env(
        {"current_params": dict(PARTIAL_SMART_PARAMS)},
        config_text=config_text,
    )
    monkeypatch.setattr(engine, "run_backtest", lambda coins: {})

    import bayesian_optimizer

    class FakeOptimizer:
        best_score = 12.34

        def __init__(self, coins, initial_capital):
            self.coins = coins
            self.initial_capital = initial_capital

        def iterate_optimize(self, **kwargs):
            return dict(PARTIAL_SMART_PARAMS), [{"round": 1}]

    monkeypatch.setattr(bayesian_optimizer, "V15CapitalOptimizer", FakeOptimizer)

    result = engine.run_optimization(["BTC"], init_points=1, iterations=1, apply=True)

    assert result["best_score"] == pytest.approx(12.34)

    persisted = json.loads(cme.STATE_FILE.read_text(encoding="utf-8"))
    params = persisted["current_params"]
    assert params["trailing_atr_mult"] == pytest.approx(1.0)
    assert params["tp_pct_btc"] == engine._get_default_params()["tp_pct_btc"]
    assert params["base_position_pct"] == pytest.approx(
        engine._get_default_params()["base_position_pct"]
    )

    updated_config = cme.CONFIG_FILE.read_text(encoding="utf-8")
    assert "BASE_POSITION_PCT=" in updated_config
    assert "V15_GOLDEN_WINDOW_HOURS=11.1" in updated_config
