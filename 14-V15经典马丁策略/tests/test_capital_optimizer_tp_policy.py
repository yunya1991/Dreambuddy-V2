"""月度优化器与资产级 TP policy 的口径一致性测试。"""

import ast
import inspect
from types import SimpleNamespace

import pytest
import tp_policy
from asset_tp_profile_provider import (
    LEGACY_TP_PROFILE_SCHEMA,
    build_asset_tp_profile,
    canonical_asset_class,
    resolve_position_tp_profile,
)


def test_canonical_asset_class_accepts_stock_aliases_and_unknown_defaults_crypto():
    assert canonical_asset_class("stock") == "us_stock"
    assert canonical_asset_class("us_equity") == "us_stock"
    assert canonical_asset_class("crypto") == "crypto"
    assert canonical_asset_class("UNKNOWN_TOKEN_XYZ") == "crypto"


def test_canonical_asset_class_maps_etfs_to_us_stock_and_commodities_to_commodity_bucket():
    # ETF 与美股个股共用交易时段/TP profile 和 us_stock 类别配额。
    assert canonical_asset_class("SPY") == "us_stock"
    assert canonical_asset_class("QQQ") == "us_stock"
    # 商品在预算层独立成类；TP 参数仍沿用动态 crypto profile 口径。
    assert canonical_asset_class("XCU") == "commodity"
    assert canonical_asset_class("XAG") == "commodity"
    assert canonical_asset_class("XAU") == "commodity"


def test_build_stock_and_crypto_profiles_from_env(monkeypatch):
    monkeypatch.setenv("V15_STOCK_TP_BASE_PCT", "0.05")
    monkeypatch.setenv("V15_STOCK_TP_FLOOR_PCT", "0.03")
    monkeypatch.setenv("V15_STOCK_TP_CAP_PCT", "0.05")
    monkeypatch.setenv("V15_STOCK_TP_DECAY_START_HOURS", "24")
    monkeypatch.setenv("V15_STOCK_TP_DECAY_END_HOURS", "72")
    monkeypatch.setenv("TP_FLOOR_PCT", "0.04")
    monkeypatch.setenv("TP_CAP_PCT", "0.08")

    stock = build_asset_tp_profile("NET")
    assert stock["profile_schema"] == "asset_tp_profile_v1"
    assert stock["asset_class"] == "us_stock"
    assert stock["initial_mode"] == "anchored"
    assert stock["base_pct"] == pytest.approx(0.05)
    assert stock["floor_pct"] == pytest.approx(0.03)

    crypto = build_asset_tp_profile("UNI")
    assert crypto["asset_class"] == "crypto"
    assert crypto["initial_mode"] == "dynamic"
    assert crypto["floor_pct"] == pytest.approx(0.04)
    assert crypto["cap_pct"] == pytest.approx(0.08)


def test_resolve_position_profile_prefers_frozen_value_and_legacy_fallback():
    frozen = build_asset_tp_profile("NET")
    pos = {"asset_class": "us_stock", "tp_profile": frozen}
    assert resolve_position_tp_profile(pos) == frozen

    legacy = resolve_position_tp_profile({"asset_class": "us_stock"}, coin="NET")
    assert legacy["profile_schema"] == LEGACY_TP_PROFILE_SCHEMA
    assert legacy["floor_pct"] == pytest.approx(0.04)
    assert legacy["cap_pct"] == pytest.approx(0.08)


def test_initial_tp_pct_anchored_and_dynamic_semantics():
    stock = build_asset_tp_profile("NET")
    crypto = build_asset_tp_profile("UNI")

    # 美股锚定 profile.base，raw ATR/波动率 TP 不参与种子。
    assert tp_policy.initial_tp_pct(0.09, 1.0, stock) == pytest.approx(0.05)
    assert tp_policy.initial_tp_pct(0.05, 1.2, stock) == pytest.approx(0.05)

    # 加密保留动态 raw，并受 profile 上限约束；子形态系数生效。
    assert tp_policy.initial_tp_pct(0.05, 1.1, crypto) == pytest.approx(0.055)
    assert tp_policy.initial_tp_pct(0.20, 1.0, crypto) == pytest.approx(0.08)
    assert tp_policy.initial_tp_pct("bad", 1.0, crypto) >= crypto["floor_pct"]


def test_backtest_profile_resolution_prefers_position_frozen_profile():
    import v15_backtest as bt

    stock = build_asset_tp_profile("NET")
    crypto = build_asset_tp_profile("UNI")
    pos = {
        "entry_idx": 0,
        "current_level": 0,
        "entry_price": 100.0,
        "base_tp_pct": 0.05,
        "tp_pct": 0.05,
        "tp_profile": stock,
    }

    # 即使调用方传入 crypto 全局 policy，持仓冻结的美股 profile 优先。
    # bar 12 × 4H = 48h：5% 线性衰减到 3.5%。
    assert bt._resolve_position_tp_price(pos, 12, crypto) == pytest.approx(103.5)


def test_entry_tp_profile_helper_applies_mult_and_clamp():
    import v15_backtest as bt

    profile = build_asset_tp_profile("NET")
    assert bt._resolve_entry_tp_pct(0.09, 1.0, profile, custom_tp_pct_used=False) == pytest.approx(
        0.05
    )
    assert bt._resolve_entry_tp_pct(0.04, 0.8, profile, custom_tp_pct_used=False) == pytest.approx(
        0.04
    )


def test_optimizer_profile_kwargs_and_verify_call(monkeypatch):
    from bayesian_optimizer import V15CapitalOptimizer

    optimizer = object.__new__(V15CapitalOptimizer)
    kwargs = optimizer._tp_profile_kwargs("NET")
    assert kwargs["tp_profile"]["asset_class"] == "us_stock"
    assert kwargs["apply_signal_vol_to_levels"] is False

    captured = {}

    def fake_run_backtest(**kwargs):
        captured.update(kwargs)
        return {
            "metrics": {
                "total_return_pct": 0.01,
                "max_drawdown_pct": 0.02,
                "sharpe_ratio": 0.1,
                "win_rate": 0.5,
                "total_trades": 2,
                "level_distribution": {},
            }
        }

    optimizer.coins = ["NET"]
    optimizer.initial_capital = 1000.0
    optimizer._klines_cache = {"NET": [{"close": 100.0} for _ in range(220)]}
    optimizer._coin_volatility = {"NET": 0.02}
    optimizer._btc_volatility = 0.02
    optimizer.run_backtest = fake_run_backtest
    optimizer.bt_module = SimpleNamespace(_elder_ray_floor=0.9, _elder_ray_ceil=1.5)
    optimizer.fixed_leverage = 5.0
    optimizer.fixed_base_position_pct = 0.22
    optimizer.fixed_tp_pct_btc = 0.04
    optimizer._calculate_objective_score = lambda *a, **k: 1.0

    result = optimizer._run_verify_backtest({})

    assert result["valid_coins"] == 1
    assert captured["tp_profile"]["asset_class"] == "us_stock"
    assert captured["apply_signal_vol_to_levels"] is False
    assert "custom_tp_pct" not in captured


def test_all_optimizer_backtest_calls_receive_profile_kwargs():
    from bayesian_optimizer import V15CapitalOptimizer

    source = inspect.getsource(V15CapitalOptimizer)
    tree = ast.parse(source)

    missing = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_self_run_backtest = (
            isinstance(func, ast.Attribute)
            and func.attr == "run_backtest"
            and isinstance(func.value, ast.Name)
            and func.value.id == "self"
        )
        if not is_self_run_backtest:
            continue

        has_profile_kwarg = any(kw.arg == "tp_profile" for kw in node.keywords)
        has_mapping_splat = any(kw.arg is None for kw in node.keywords)
        if not (has_profile_kwarg or has_mapping_splat):
            missing.append(node.lineno)

    assert not missing, f"以下 self.run_backtest 调用缺少 tp_profile/**profile kwargs: {missing}"
    assert 'tp_pct_btc"] * vol_ratio' not in source
    assert 'tp_pct_btc"]*vol_ratio' not in source


def test_capital_rebuild_cmd_carries_current_coins():
    import v15_trader as vt

    cmd = vt._build_capital_rebuild_cmd(["BTC", "NET", ""])
    assert cmd[-2:] == ["--coins", "BTC,NET"]

    default_cmd = vt._build_capital_rebuild_cmd([])
    assert "--coins" not in default_cmd
