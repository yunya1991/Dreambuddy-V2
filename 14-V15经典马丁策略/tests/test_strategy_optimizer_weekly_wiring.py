"""Task6 接线：engine universe/gate 与 trader 周度命令。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "core", _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path


def test_engine_universe_manifest_and_weekly_gate_fail_closed():
    import capital_manager_engine as cme

    engine = cme.CapitalManagerEngine()
    manifest = engine.build_optimizer_universe(
        ["BTC", "NVDA", "DOGE"],
        allowlist=["BTC", "NVDA"],
        tradable_symbols=["BTC"],
    )

    assert manifest["universe"] == ["BTC"]
    excluded = {x["symbol"]: x["reason"] for x in manifest["excluded"]}
    assert excluded["NVDA"] == "NOT_TRADABLE"
    assert excluded["DOGE"] == "NOT_IN_ALLOWLIST"
    assert manifest["universe_hash"]

    gate = engine.build_weekly_gate(
        universe_manifest=manifest,
        candidate_params={"trailing_atr_mult": 1.1},
        cell_reports={},
        report_hash="report-hash",
    )
    assert gate["approved"] is False
    assert "INSUFFICIENT_SAMPLES" in gate["reason_codes"]
    assert gate["schema_version"] == "strategy_optimizer_gate.v1"


def test_apply_weekly_search_bounds_constrains_optimizer_space():
    import capital_manager_engine as cme

    engine = cme.CapitalManagerEngine()
    champion = {
        "trailing_atr_mult": 1.0,
        "trailing_start_ratio": 0.8,
        "btc_windvane_confirm_days": 3,
        "max_base_holding_hours": 29.9,
    }

    class FakeOptimizer:
        params_space = {
            "trailing_atr_mult": (1.0, 2.5),
            "trailing_start_ratio": (0.3, 0.8),
            "btc_windvane_confirm_days": (1.0, 5.0),
            "max_base_holding_hours": (24.0, 96.0),
            "forbidden_unknown": (0.0, 1.0),
        }

    optimizer = FakeOptimizer()
    space = engine.apply_weekly_search_bounds(optimizer, champion_params=champion)

    # 与优化器原有下界 1.0 相交，因此下界为 1.0 而不是治理包络的 0.75。
    assert optimizer.params_space["trailing_atr_mult"] == (1.0, 1.25)
    assert optimizer.params_space["trailing_start_ratio"] == (0.6, 0.8)
    assert optimizer.params_space["btc_windvane_confirm_days"] == (3, 3)
    assert optimizer.params_space["max_base_holding_hours"] == (
        24.0,
        pytest.approx(37.375),
    )
    assert "forbidden_unknown" not in optimizer.params_space
    assert space is optimizer.params_space


def test_run_weekly_publishes_versioned_release_when_gate_passes(tmp_path, monkeypatch):
    import capital_manager_engine as cme
    import strategy_optimizer_governance as gov

    monkeypatch.setattr(cme, "ARTIFACTS_DIR", tmp_path / "artifacts")
    engine = cme.CapitalManagerEngine()
    champion = {
        "trailing_atr_mult": 1.0,
        "trailing_start_ratio": 0.8,
        "elder_ray_floor": 0.9,
        "elder_ray_ceil": 1.5,
        "btc_windvane_confirm_days": 3,
        "max_base_holding_hours": 29.9,
        "max_post_addon_hours": 37.7,
        "golden_window_hours": 11.1,
        "regime_cooldown_bars": 12,
        "leverage": 5.0,
        "max_addons": 3,
    }
    manifest = gov.resolve_optimizer_universe(
        requested_symbols=["BTC"],
        allowlist=["BTC"],
        tradable_symbols=["BTC"],
        code_hashes={"x": "y"},
    )
    monkeypatch.setattr(engine, "build_optimizer_universe", lambda coins=None: manifest)
    monkeypatch.setattr(engine, "_optimizer_champion_params", lambda: champion)

    cells = gov.build_optimization_cells(
        ["BTC"],
        lambda symbol: "crypto",
        risk_types=("high",),
        strategy_ids=("martin_grid_v1",),
        profiles=("normalized", "base22_equal", "base22_pyramid"),
    )
    cell_reports = {
        cell["cell_key"]: {
            "completed_cycles": 30,
            "regime_count": 2,
            "improvement_pct": 3.0,
            "walk_forward": {
                "passed": True,
                "folds": 4,
                "purge_bars": 24,
                "embargo_bars": 6,
            },
            "dsr": 0.97,
            "pbo": 0.2,
            "plateau": {"passed": True, "neighbor_positive_ratio": 0.8},
            "stress": {"passed": True},
            "profile_results": {
                "normalized": {},
                "base22_equal": {},
                "base22_pyramid": {},
            },
        }
        for cell in cells
    }

    store = gov.ParameterReleaseStore(
        root_dir=tmp_path / "release",
        legacy_active_file=tmp_path / "active_params.json",
    )
    result = engine.run_weekly(
        candidate_params={"trailing_atr_mult": 1.1},
        cell_reports=cell_reports,
        optimization_runner=lambda coins: {"best_params": {}, "best_score": 1.0},
        risk_types=("high",),
        release_store=store,
        publish_enabled=True,
    )

    assert result["gate_decision"]["approved"] is True
    assert result["published"] is True
    assert result["release"]["version"]
    active = store.load_active_envelope()
    assert active["params"]["trailing_atr_mult"] == 1.1
    assert (tmp_path / "active_params.json").exists()
    assert (tmp_path / "artifacts" / "latest_weekly_optimizer_report.json").exists()


def _approved_cells(gov, symbols=("BTC",), risk_types=("high",)):
    cells = gov.build_optimization_cells(
        list(symbols),
        lambda _symbol: "crypto",
        risk_types=risk_types,
        strategy_ids=("martin_grid_v1",),
        profiles=("normalized", "base22_equal", "base22_pyramid"),
    )
    return {
        cell["cell_key"]: {
            "completed_cycles": 30,
            "regime_count": 2,
            "improvement_pct": 3.0,
            "walk_forward": {
                "passed": True,
                "folds": 4,
                "purge_bars": 24,
                "embargo_bars": 6,
            },
            "dsr": 0.97,
            "pbo": 0.2,
            "plateau": {"passed": True, "neighbor_positive_ratio": 0.8},
            "stress": {"passed": True},
            "profile_results": {
                "normalized": {},
                "base22_equal": {},
                "base22_pyramid": {},
            },
        }
        for cell in cells
    }


def test_run_weekly_defaults_to_report_only_even_when_gate_passes(tmp_path, monkeypatch):
    import capital_manager_engine as cme
    import strategy_optimizer_governance as gov

    monkeypatch.setattr(cme, "ARTIFACTS_DIR", tmp_path / "artifacts")
    engine = cme.CapitalManagerEngine()
    manifest = gov.resolve_optimizer_universe(
        requested_symbols=["BTC"],
        allowlist=["BTC"],
        tradable_symbols=["BTC"],
        code_hashes={"x": "y"},
    )
    monkeypatch.setattr(engine, "build_optimizer_universe", lambda coins=None: manifest)
    monkeypatch.setattr(engine, "_optimizer_champion_params", lambda: {})

    class ForbiddenStore:
        def publish(self, **_kwargs):
            raise AssertionError("report-only 模式不得发布参数")

    result = engine.run_weekly(
        candidate_params={"trailing_atr_mult": 1.1},
        cell_reports=_approved_cells(gov),
        optimization_runner=lambda coins: {"best_params": {}, "best_score": 1.0},
        risk_types=("high",),
        release_store=ForbiddenStore(),
    )

    assert result["gate_decision"]["approved"] is True
    assert result["publish_enabled"] is False
    assert result["published"] is False
    assert result["publish_skipped_reason"] == "PUBLISH_DISABLED_REPORT_ONLY"
    assert result["activation_policy"] == "report_only_until_explicit_authorization"
    assert not (tmp_path / "active_params.json").exists()


def test_publish_authorization_requires_cli_flag_and_env():
    import capital_manager_engine as cme

    allowed, reason = cme.resolve_publish_authorization(
        cli_publish=True,
        env={"V15_OPTIMIZER_PUBLISH_AUTHORIZED": "true"},
    )
    assert allowed is True
    assert reason == "AUTHORIZED"

    allowed, reason = cme.resolve_publish_authorization(cli_publish=True, env={})
    assert allowed is False
    assert reason == "PUBLISH_AUTHORIZATION_ENV_MISSING"

    allowed, reason = cme.resolve_publish_authorization(
        cli_publish=False,
        env={"V15_OPTIMIZER_PUBLISH_AUTHORIZED": "true"},
    )
    assert allowed is False
    assert reason == "PUBLISH_FLAG_MISSING"


def test_weekly_optimizer_lock_is_mutually_exclusive(tmp_path):
    import capital_manager_engine as cme

    lock_path = tmp_path / "weekly.lock"
    with cme.weekly_optimizer_lock(lock_path) as first:
        assert first is True
        with cme.weekly_optimizer_lock(lock_path) as second:
            assert second is False


def test_check_weekly_rebuild_skips_when_current_iso_week_report_exists(tmp_path):
    import v15_trader as trader

    report = tmp_path / "latest_weekly_optimizer_report.json"
    report.write_text(
        '{"report_date":"2027-01-04T00:10:00+00:00"}',
        encoding="utf-8",
    )
    monday = datetime(2027, 1, 4, 1, 0, tzinfo=timezone.utc)
    state = {"last_capital_rebuild": "2026-12-28T00:10:00+00:00"}

    assert not trader.check_weekly_rebuild(state, now=monday, report_path=report)

    old_report = tmp_path / "old.json"
    old_report.write_text(
        '{"report_date":"2026-12-28T00:10:00+00:00"}',
        encoding="utf-8",
    )
    assert trader.check_weekly_rebuild(state, now=monday, report_path=old_report)


def test_run_weekly_invokes_cell_runner_when_reports_absent(monkeypatch):
    import capital_manager_engine as cme

    engine = cme.CapitalManagerEngine()
    manifest = {
        "allowed": True,
        "universe": ["BTC"],
        "universe_hash": "hash",
    }
    monkeypatch.setattr(engine, "build_optimizer_universe", lambda coins=None: manifest)
    monkeypatch.setattr(engine, "_optimizer_champion_params", lambda: {})

    calls = {}

    def cell_runner(universe, candidate, *, profiles):
        calls["args"] = (list(universe), dict(candidate), tuple(profiles))
        return [], {}

    result = engine.run_weekly(
        optimization_runner=lambda coins: {"best_params": {"trailing_atr_mult": 1.1}},
        cell_runner=cell_runner,
        now=datetime(2027, 1, 4, tzinfo=timezone.utc),
    )

    assert calls["args"][0] == ["BTC"]
    assert calls["args"][1]["trailing_atr_mult"] == 1.1
    assert result["matrix_summary"] == {"run_count": 0, "error_runs": 0}
    assert result["gate_decision"]["approved"] is False
    assert "INSUFFICIENT_SAMPLES" in result["gate_decision"]["reason_codes"]


def test_legacy_ungated_optimizer_publish_is_blocked_by_default(monkeypatch):
    import bayesian_optimizer as bo

    monkeypatch.delenv("V15_ENABLE_LEGACY_UNGATED_PUBLISH", raising=False)
    result = bo.run_optimization_with_rollback(coins=[])
    assert result["published"] is False
    assert "LEGACY_UNGATED_PUBLISH_DISABLED" in result["reason_codes"]
    assert "weekly" in result["recommended_command"]


def test_trader_weekly_command_and_schedule(tmp_path):
    import v15_trader as trader

    cmd = trader._build_capital_rebuild_cmd(["BTC", "NVDA"], mode="weekly")
    assert "weekly" in cmd
    assert "monthly" not in cmd

    missing_report = tmp_path / "no-weekly-report.json"
    monday = datetime(2027, 1, 4, 0, 30, tzinfo=timezone.utc)
    previous = datetime(2026, 12, 28, 0, 30, tzinfo=timezone.utc)
    assert trader.check_weekly_rebuild(
        {"last_capital_rebuild": previous.isoformat()},
        now=monday,
        report_path=missing_report,
    )
    assert not trader.check_weekly_rebuild(
        {"last_capital_rebuild": monday.isoformat()},
        now=monday,
        report_path=missing_report,
    )


def test_trigger_capital_rebuild_allows_long_weekly_timeout(monkeypatch):
    import v15_trader as trader

    captured = {}

    class FakeResult:
        returncode = 0
        stdout = ""
        stderr = ""

    class ImmediateThread:
        def __init__(self, target=None, **_kwargs):
            self._target = target

        def start(self):
            self._target()

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["timeout"] = kwargs.get("timeout")
        return FakeResult()

    monkeypatch.setattr(trader.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(trader.subprocess, "run", fake_run)
    monkeypatch.setattr(trader, "save_state", lambda _state: None)
    monkeypatch.setattr(trader, "_capital_rebuild_running", False)

    trader.trigger_capital_rebuild({}, reason="test")

    assert captured["timeout"] >= 28800
    assert "weekly" in captured["cmd"]
    assert trader._capital_rebuild_running is False
