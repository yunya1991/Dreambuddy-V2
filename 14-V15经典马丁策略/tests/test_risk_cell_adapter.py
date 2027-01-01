"""分格回测适配器：入场时点 risk_type 标签与 profile 独立证据聚合。"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "core", _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import risk_cell_adapter as rca  # noqa: E402

PROFILES = ("normalized", "base22_equal", "base22_pyramid")


def _trade(pnl_usd=10.0, pnl_pct=1.0, entry_idx=10, total_cost=1000.0):
    return {
        "entry_idx": entry_idx,
        "pnl_usd": pnl_usd,
        "pnl_pct": pnl_pct,
        "total_cost": total_cost,
    }


def _run(symbol, profile, param_set, trades, *, evidence=None):
    return {
        "symbol": symbol,
        "profile": profile,
        "param_set": param_set,
        "strategy_id": "martin_grid_v1",
        "trades": trades,
        "evidence": evidence or {},
    }


def _fake_labeler(labels_by_symbol):
    def labeler(trade, run):
        symbol = run["symbol"]
        risk_type, trend = labels_by_symbol[symbol]
        return {
            "risk_type": risk_type,
            "trend_state": trend,
            "risk_band": "middle",
            "asset_class": "crypto" if symbol in {"BTC", "UNI"} else "us_stock",
            "labeled_at_entry_idx": trade.get("entry_idx"),
        }

    return labeler


def test_profile_ratios_are_relative_to_base_layer():
    ratios = rca.profile_addon_ratios("base22_equal", max_addons=3)
    assert len(ratios) == 3
    assert all(r > 0 for r in ratios)

    pyramid = rca.profile_addon_ratios("base22_pyramid", max_addons=3)
    assert pyramid[2] > pyramid[1] > pyramid[0]


def test_trades_are_labeled_at_entry_and_grouped_by_cell_and_profile():
    runs = []
    labels = {
        "BTC": ("deep_drawdown", "below_ma200"),
        "NVDA": ("moderate_drawdown", "above_ma200"),
    }
    for symbol in ("BTC", "NVDA"):
        for profile in PROFILES:
            champion_trades = [_trade(pnl_usd=8.0, pnl_pct=0.8)] * 32
            candidate_trades = [_trade(pnl_usd=12.0, pnl_pct=1.2)] * 32
            runs.append(_run(symbol, profile, "champion", champion_trades))
            runs.append(_run(symbol, profile, "candidate", candidate_trades))

    reports = rca.build_cell_reports(
        runs,
        asset_resolver=lambda s: "crypto" if s in {"BTC", "UNI"} else "us_stock",
        risk_labeler=_fake_labeler(labels),
        profiles=PROFILES,
    )

    btc_key = "deep_drawdown|martin_grid_v1|crypto"
    nvda_key = "moderate_drawdown|martin_grid_v1|us_stock"
    assert set(reports) == {btc_key, nvda_key}

    btc = reports[btc_key]
    assert btc["completed_cycles"] == 32
    assert btc["regime_count"] == 1
    assert set(btc["profile_results"]) == set(PROFILES)
    normalized = btc["profile_results"]["normalized"]
    assert normalized["completed_cycles"] == 32
    assert normalized["champion_return_pct"] > 0
    assert normalized["candidate_return_pct"] > normalized["champion_return_pct"]
    assert normalized["improvement_pct"] > 0
    # 每个 profile 必须来自独立 run，而不是事后给同一批交易改标签。
    assert normalized["run_count"] >= 1
    assert btc["sample_scope"]["symbols"] == ["BTC"]


def test_cell_evidence_is_conservative_across_profiles():
    evidence_by_profile = {
        "normalized": {
            "walk_forward": {"passed": True, "folds": 4, "purge_bars": 24, "embargo_bars": 6},
            "pbo": 0.2,
            "dsr": 0.98,
            "plateau": {"passed": True, "neighbor_positive_ratio": 0.8},
            "stress": {"passed": True, "worst_loss_pct_equity": 0.1},
            "trial_sharpe_std": 0.4,
        },
        "base22_equal": {
            "walk_forward": {"passed": True, "folds": 4, "purge_bars": 24, "embargo_bars": 6},
            "pbo": 0.3,
            "dsr": 0.96,
            "plateau": {"passed": True, "neighbor_positive_ratio": 0.75},
            "stress": {"passed": True, "worst_loss_pct_equity": 0.12},
            "trial_sharpe_std": 0.4,
        },
        "base22_pyramid": {
            "walk_forward": {"passed": False, "folds": 4, "purge_bars": 24, "embargo_bars": 6},
            "pbo": 0.7,
            "dsr": 0.8,
            "plateau": {"passed": False},
            "stress": {"passed": True, "worst_loss_pct_equity": 0.15},
            "trial_sharpe_std": 0.4,
        },
    }
    runs = []
    for profile in PROFILES:
        trades = [_trade(pnl_usd=10, pnl_pct=1.0)] * 31
        runs.append(
            _run(
                "BTC",
                profile,
                "candidate",
                trades,
                evidence=evidence_by_profile[profile],
            )
        )
        runs.append(_run("BTC", profile, "champion", trades))

    reports = rca.build_cell_reports(
        runs,
        asset_resolver=lambda s: "crypto",
        risk_labeler=_fake_labeler({"BTC": ("deep_drawdown", "below_ma200")}),
        profiles=PROFILES,
    )
    cell = reports["deep_drawdown|martin_grid_v1|crypto"]

    # 保守聚合：DSR 取最低、PBO 取最高、WF/高原必须全部 profile 通过。
    assert cell["dsr"] == 0.8
    assert cell["pbo"] == 0.7
    assert cell["walk_forward"]["passed"] is False
    assert cell["plateau"]["passed"] is False
    assert cell["stress"]["passed"] is True


def test_execute_profile_matrix_runs_each_profile_and_labels_trades():
    day_ms = 86_400_000
    base_ts = 1_700_000_000_000
    entry_ts = base_ts + 90 * day_ms
    daily = [{"t": base_ts + i * day_ms, "h": 101.0, "l": 99.0, "c": 100.0} for i in range(80)]
    klines = [
        {"t": entry_ts - (99 - i) * 4 * 3_600_000, "h": 101, "l": 99, "c": 100} for i in range(100)
    ]

    calls = []

    def provider(symbol):
        return {"4h": klines, "1d": daily, "1w": []}

    def backtest_fn(symbol, bars, params, **kwargs):
        calls.append((symbol, params, kwargs["addon_size_ratios"]))
        return {
            "trades": [
                {"entry_idx": 90, "pnl_pct": 1.1, "pnl_usd": 11.0, "total_cost": 1000.0}
                for _ in range(31)
            ],
            "metrics": {"total_trades": 31},
        }

    runs, reports = rca.execute_profile_matrix(
        ["BTC", "NVDA"],
        champion_params={"trailing_atr_mult": 1.0},
        candidate_params={"trailing_atr_mult": 1.1},
        market_data_provider=provider,
        backtest_fn=backtest_fn,
        asset_resolver=lambda s: "crypto" if s == "BTC" else "us_stock",
    )

    assert len(calls) == 12  # 2 symbols × 2 param sets × 3 profiles
    assert len(runs) == 12
    assert all(run["trades"][0]["risk_label"]["risk_type"] for run in runs)
    assert any("|crypto" in key for key in reports)
    assert any("|us_stock" in key for key in reports)
    for cell in reports.values():
        assert set(cell["profile_results"]) == set(PROFILES)


def test_execute_matrix_builds_walk_forward_cscv_and_plateau_evidence():
    bar_ms = 4 * 3_600_000
    base_ts = 1_700_000_000_000
    klines = [{"t": base_ts + i * bar_ms, "h": 101.0, "l": 99.0, "c": 100.0} for i in range(600)]
    daily = [{"t": base_ts + i * 86_400_000, "h": 101.0, "l": 99.0, "c": 100.0} for i in range(300)]

    def provider(symbol):
        return {"4h": klines, "1d": daily, "1w": []}

    def backtest_fn(symbol, bars, params, **kwargs):
        atr = float(params.get("trailing_atr_mult") or 1.0)
        pnl = 20.0 if atr >= 1.05 else 10.0
        return {
            "trades": [
                {
                    "entry_idx": min(idx, len(bars) - 10),
                    "pnl_pct": pnl / 1000.0 * 100.0,
                    "pnl_usd": pnl,
                    "total_cost": 1000.0,
                    "side": "LONG",
                    "layer_fills": [
                        {
                            "level": 0,
                            "price": 100.0,
                            "size": 10.0,
                            "notional": 1000.0,
                        }
                    ],
                }
                for idx in range(220, 600, 40)
            ],
            "metrics": {},
        }

    grid = [
        {"name": "atr_down", "params": {"trailing_atr_mult": 1.05}},
        {"name": "atr_up", "params": {"trailing_atr_mult": 1.15}},
        {"name": "start_down", "params": {"trailing_start_ratio": 0.72}},
        {"name": "start_up", "params": {"trailing_start_ratio": 0.88}},
    ]
    _, reports = rca.execute_profile_matrix(
        ["BTC"],
        champion_params={"trailing_atr_mult": 1.0},
        candidate_params={"trailing_atr_mult": 1.1},
        market_data_provider=provider,
        backtest_fn=backtest_fn,
        asset_resolver=lambda s: "crypto",
        trade_labeler=lambda trade, **kwargs: {
            "risk_type": "deep_drawdown",
            "trend_state": "below_ma200",
            "asset_class": "crypto",
            "labeled_at_ms": kwargs["klines_4h"][
                min(int(trade.get("entry_idx") or 0), len(kwargs["klines_4h"]) - 1)
            ]["t"],
        },
        parameter_grid=grid,
        wf_config={
            "folds": 4,
            "warmup_bars": 200,
            "purge_bars": 24,
            "embargo_bars": 6,
        },
    )

    assert reports
    for cell in reports.values():
        for profile in PROFILES:
            result = cell["profile_results"][profile]
            assert result["cscv"]["combinations"] == 70
            assert result["cscv"]["active_blocks"] >= 4
            assert result["cscv"]["pbo"] is not None
            assert result["plateau"]["neighbor_count"] == 4
            assert result["stress"]["passed"] is True
            assert result["stress"]["evidence_complete"] is True
            assert result["stress"]["risk_cap_enabled"] is False
            assert result["stress"]["gate_semantics"] == (
                "evidence_completeness_only_v1_no_loss_cap"
            )
            assert result["stress"]["cycles_audited"] == result["completed_cycles"]
            assert result["stress"]["worst_loss_to_margin_pct"] is not None
            assert result["walk_forward"]["folds"] == 4
            assert result["walk_forward"]["positive_fold_ratio"] == 1.0
            assert result["walk_forward"]["passed"] is True


def test_empty_market_data_short_circuits_and_records_source():
    def backtest_fn(*args, **kwargs):
        raise AssertionError("backtest should not run without 4h data")

    runs, reports = rca.execute_profile_matrix(
        ["NVDA"],
        champion_params={},
        candidate_params={},
        market_data_provider=lambda symbol: {
            "4h": [],
            "1d": [],
            "1w": [],
            "_sources": {"4h": "unavailable"},
        },
        backtest_fn=backtest_fn,
        asset_resolver=lambda s: "us_stock",
    )

    assert reports == {}
    assert len(runs) == 1
    assert runs[0]["scope"] == "data_error"
    assert runs[0]["data_error"] == "NO_4H_MARKET_DATA"
    assert runs[0]["data_sources"] == {"4h": "unavailable"}


def test_successful_run_records_market_data_sources():
    bars = [{"t": 1_700_000_000_000 + i * 14_400_000, "c": 100.0} for i in range(250)]

    # 通过一个带交易的最小回测验证数据源字段透传。
    def one_trade(*a, **k):
        return {
            "trades": [
                {
                    "entry_idx": 220,
                    "side": "LONG",
                    "pnl_usd": 1.0,
                    "total_cost": 100.0,
                    "layer_fills": [{"level": 0, "notional": 100.0}],
                }
            ],
            "metrics": {"effective_addon_pct": 8.0},
        }

    runs, reports = rca.execute_profile_matrix(
        ["NVDA"],
        champion_params={},
        candidate_params={},
        market_data_provider=lambda symbol: {
            "4h": bars,
            "1d": [],
            "1w": [],
            "_sources": {"4h": "okx"},
        },
        backtest_fn=one_trade,
        asset_resolver=lambda s: "us_stock",
        trade_labeler=lambda trade, **kwargs: {
            "risk_type": "unknown",
            "asset_class": "us_stock",
            "labeled_at_ms": bars[220]["t"],
        },
        profiles=("normalized",),
        leverage=2.0,
    )
    full_runs = [r for r in runs if r.get("scope") == "full"]
    assert full_runs
    assert all(r["data_sources"] == {"4h": "okx"} for r in full_runs)
    assert all(r["grid_step_pct"] == 8.0 for r in full_runs)
    stress = next(iter(reports.values()))["profile_results"]["normalized"]["stress"]
    assert stress["leverage_used"] == 2.0
    assert stress["worst_audit"]["assumptions"]["leverage"] == 2.0


def test_missing_profile_run_is_reported_as_missing_evidence():
    runs = [
        _run("BTC", "normalized", "candidate", [_trade()] * 31),
        _run("BTC", "normalized", "champion", [_trade()] * 31),
    ]
    reports = rca.build_cell_reports(
        runs,
        asset_resolver=lambda s: "crypto",
        risk_labeler=_fake_labeler({"BTC": ("deep_drawdown", "below_ma200")}),
        profiles=PROFILES,
    )
    cell = reports["deep_drawdown|martin_grid_v1|crypto"]
    assert cell["completed_cycles"] == 0
    assert "base22_equal" in cell["missing_profiles"]
    assert "base22_pyramid" in cell["missing_profiles"]
    assert cell["profile_results"]["normalized"]["completed_cycles"] == 31
