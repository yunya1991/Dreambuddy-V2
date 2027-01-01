"""策略参数寻优器治理门禁：白名单 universe、分格样本、边界、发布与回滚。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import strategy_optimizer_governance as sog  # noqa: E402

CHAMPION = {
    "trailing_atr_mult": 1.0,
    "trailing_start_ratio": 0.8,
    "elder_ray_floor": 0.9,
    "elder_ray_ceil": 1.5,
    "btc_windvane_confirm_days": 3,
    "max_base_holding_hours": 29.9,
    "max_post_addon_hours": 37.7,
    "golden_window_hours": 11.1,
    "regime_cooldown_bars": 12,
    # 安全/预算字段存在于完整参数中，但优化器禁止修改。
    "base_position_pct": 0.22,
    "leverage": 5.0,
    "max_addons": 3,
    "max_concurrent_positions": 5,
}

RISK_TYPES = ("low", "middle", "high", "extreme")
STRATEGY_IDS = ("martin_grid_v1",)
PROFILES = ("normalized", "base22_equal", "base22_pyramid")


def _resolver(symbol):
    return "us_stock" if symbol in {"NVDA", "PANW", "SPY"} else "crypto"


def _manifest(coins=("BTC", "ETH", "UNI", "NVDA")):
    return sog.resolve_optimizer_universe(
        requested_symbols=list(coins),
        allowlist=["BTC", "ETH", "UNI", "NVDA"],
        tradable_symbols=["BTC", "ETH", "UNI", "NVDA"],
        code_hashes={"bayesian_optimizer.py": "code-hash"},
        data_hashes={"BTC": "data-hash"},
    )


def _passing_cell_report():
    return {
        "completed_cycles": 30,
        "regime_count": 2,
        "improvement_pct": 3.5,
        "walk_forward": {
            "passed": True,
            "folds": 4,
            "purge_bars": 24,
            "embargo_bars": 6,
        },
        "dsr": 0.97,
        "pbo": 0.18,
        "plateau": {
            "passed": True,
            "neighbor_positive_ratio": 0.8,
            "neighbor_count": 8,
        },
        "stress": {
            "passed": True,
            "worst_loss_pct_equity": 0.18,
        },
        "profile_results": {
            profile: {"improvement_pct": 3.0 + i * 0.1} for i, profile in enumerate(PROFILES)
        },
    }


def _all_cell_reports(cells):
    return {cell["cell_key"]: _passing_cell_report() for cell in cells}


def test_universe_must_come_from_allowlist_and_records_exclusions_and_hash():
    manifest = sog.resolve_optimizer_universe(
        requested_symbols=["BTC", "ETH", "DOGE", "NVDA"],
        allowlist=["btc", "eth", "nvda"],
        tradable_symbols=["BTC", "NVDA"],
    )

    assert manifest["allowed"] is True
    assert manifest["universe"] == ["BTC", "NVDA"]
    reasons = {item["symbol"]: item["reason"] for item in manifest["excluded"]}
    assert reasons["ETH"] == "NOT_TRADABLE"
    assert reasons["DOGE"] == "NOT_IN_ALLOWLIST"
    assert len(manifest["universe_hash"]) == 64
    assert manifest["allowlist_hash"] != manifest["universe_hash"]

    changed_data = sog.resolve_optimizer_universe(
        requested_symbols=["BTC", "NVDA"],
        allowlist=["BTC", "NVDA"],
        tradable_symbols=["BTC", "NVDA"],
        data_hashes={"BTC": "new"},
    )
    assert changed_data["universe_hash"] != manifest["universe_hash"]


def test_empty_allowlist_fails_closed():
    manifest = sog.resolve_optimizer_universe(
        requested_symbols=["BTC"],
        allowlist=[],
    )
    assert manifest["allowed"] is False
    assert manifest["universe"] == []
    assert "ALLOWLIST_REQUIRED" in manifest["reason_codes"]


def test_cells_group_by_risk_strategy_asset_class_and_require_profiles():
    cells = sog.build_optimization_cells(
        ["BTC", "UNI", "NVDA"],
        asset_resolver=_resolver,
        risk_types=RISK_TYPES,
        strategy_ids=STRATEGY_IDS,
        profiles=PROFILES,
    )

    # 2 个资产类别 × 4 个风险格 × 1 个 strategy_id。
    assert len(cells) == 8
    crypto = next(c for c in cells if c["asset_class"] == "crypto" and c["risk_type"] == "high")
    assert crypto["symbols"] == ["BTC", "UNI"]
    assert crypto["required_profiles"] == list(PROFILES)
    assert crypto["cell_key"] == "high|martin_grid_v1|crypto"


def test_insufficient_cycles_or_regimes_retain_champion():
    cells = sog.build_optimization_cells(
        ["BTC", "NVDA"], _resolver, ("high",), STRATEGY_IDS, PROFILES
    )
    reports = {
        cells[0]["cell_key"]: {
            "completed_cycles": 12,
            "regime_count": 1,
        },
        cells[1]["cell_key"]: {
            "completed_cycles": 31,
            "regime_count": 2,
        },
    }

    coverage = sog.evaluate_sample_coverage(cells, reports, min_cycles=30, min_regimes=2)
    assert coverage["eligible_cell_keys"] == [cells[1]["cell_key"]]
    insufficient = coverage["insufficient_cells"][0]
    assert "INSUFFICIENT_CYCLES" in insufficient["reason_codes"]
    assert "INSUFFICIENT_REGIMES" in insufficient["reason_codes"]


def test_forbidden_budget_layer_leverage_and_position_params_cannot_change():
    result = sog.validate_candidate_params(
        {"trailing_atr_mult": 1.2, "leverage": 10.0},
        champion=CHAMPION,
    )
    assert result["valid"] is False
    assert any(code.startswith("FORBIDDEN_PARAM:leverage") for code in result["errors"])

    layer_result = sog.validate_candidate_params(
        {"base_position_pct": 0.30},
        champion=CHAMPION,
    )
    assert layer_result["valid"] is False
    assert "FORBIDDEN_PARAM:base_position_pct" in layer_result["errors"]


def test_parameter_bounds_and_weekly_change_limit_are_enforced():
    out_of_bounds = sog.validate_candidate_params(
        {"trailing_atr_mult": 9.9},
        champion=CHAMPION,
        max_weekly_relative_change=0.25,
    )
    assert out_of_bounds["valid"] is False
    assert "OUT_OF_BOUNDS:trailing_atr_mult" in out_of_bounds["errors"]

    too_fast = sog.validate_candidate_params(
        {"trailing_atr_mult": 2.0},
        champion=CHAMPION,
        max_weekly_relative_change=0.25,
    )
    assert too_fast["valid"] is False
    assert "WEEKLY_CHANGE_LIMIT:trailing_atr_mult" in too_fast["errors"]

    valid = sog.validate_candidate_params(
        {"trailing_atr_mult": 1.1},
        champion=CHAMPION,
        max_weekly_relative_change=0.25,
    )
    assert valid["valid"] is True
    assert valid["merged_params"]["trailing_atr_mult"] == 1.1


def test_weekly_search_bounds_follow_champion_envelope_and_global_bounds():
    bounds = sog.build_weekly_search_bounds(CHAMPION, max_relative_change=0.25)

    assert bounds["trailing_atr_mult"] == (0.75, 1.25)
    # champion 0.8 × 1.25 = 1.0，恰好被 PARAM_BOUNDS 上界接住。
    assert bounds["trailing_start_ratio"] == (pytest.approx(0.6), 1.0)
    # 29.9 × 0.75 = 22.425，低于全局下限 12 不触发；上界 37.375。
    assert bounds["max_base_holding_hours"] == (
        pytest.approx(22.425),
        pytest.approx(37.375),
    )


def test_weekly_search_bounds_snap_integer_params_to_feasible_integer_values():
    bounds = sog.build_weekly_search_bounds(CHAMPION, max_relative_change=0.25)

    # 3 × [0.75,1.25] = [2.25,3.75]，整数格内只有 3；不能给优化器 2.25~3.75
    # 后再靠 round，否则 round(3.75)=4 会超过单周变化门禁。
    assert bounds["btc_windvane_confirm_days"] == (3, 3)
    assert bounds["regime_cooldown_bars"] == (9, 15)


def test_weekly_search_bounds_intersect_existing_optimizer_space():
    bounds = sog.build_weekly_search_bounds(
        CHAMPION,
        existing_space={
            "max_base_holding_hours": (24.0, 96.0),
            "unknown_optimizer_key": (0.0, 1.0),
        },
        max_relative_change=0.25,
    )

    assert bounds["max_base_holding_hours"] == (24.0, pytest.approx(37.375))
    assert "unknown_optimizer_key" not in bounds


def test_weekly_search_bounds_fall_back_to_global_bounds_without_champion_value():
    bounds = sog.build_weekly_search_bounds({}, max_relative_change=0.25)
    spec = sog.PARAM_BOUNDS["golden_window_hours"]
    assert bounds["golden_window_hours"] == (spec["min"], spec["max"])


def test_promotion_gate_passes_with_complete_evidence_and_builds_champion_diff():
    manifest = _manifest()
    cells = sog.build_optimization_cells(
        manifest["universe"], _resolver, RISK_TYPES, STRATEGY_IDS, PROFILES
    )
    reports = _all_cell_reports(cells)

    decision = sog.evaluate_promotion_gate(
        candidate_params={"trailing_atr_mult": 1.1},
        champion_params=CHAMPION,
        universe_manifest=manifest,
        cells=cells,
        cell_reports=reports,
        report_hash="report-hash",
        min_improve_pct=2.0,
        min_dsr=0.95,
        max_pbo=0.50,
    )

    assert decision["approved"] is True
    assert decision["schema_version"] == "strategy_optimizer_gate.v1"
    assert decision["champion_diff"]["changed"]["trailing_atr_mult"] == {
        "old": 1.0,
        "new": 1.1,
    }
    assert decision["gate_hash"]


@pytest.mark.parametrize(
    "mutation,code",
    [
        ("insufficient_samples", "INSUFFICIENT_SAMPLES"),
        ("missing_dsr", "DSR_MISSING"),
        ("low_dsr", "DSR_BELOW_THRESHOLD"),
        ("high_pbo", "PBO_ABOVE_THRESHOLD"),
        ("walk_forward_failed", "WALK_FORWARD_FAILED"),
        ("stress_failed", "STRESS_TEST_FAILED"),
        ("plateau_failed", "PARAMETER_PLATEAU_FAILED"),
        ("low_improvement", "IMPROVEMENT_BELOW_THRESHOLD"),
    ],
)
def test_promotion_gate_fails_closed_on_missing_or_bad_evidence(mutation, code):
    manifest = _manifest()
    cells = sog.build_optimization_cells(
        manifest["universe"], _resolver, ("high",), STRATEGY_IDS, PROFILES
    )
    reports = _all_cell_reports(cells)
    key = cells[0]["cell_key"]

    if mutation == "insufficient_samples":
        reports[key] = {"completed_cycles": 5, "regime_count": 1}
    elif mutation == "missing_dsr":
        reports[key].pop("dsr")
    elif mutation == "low_dsr":
        reports[key]["dsr"] = 0.5
    elif mutation == "high_pbo":
        reports[key]["pbo"] = 0.9
    elif mutation == "walk_forward_failed":
        reports[key]["walk_forward"]["passed"] = False
    elif mutation == "stress_failed":
        reports[key]["stress"]["passed"] = False
    elif mutation == "plateau_failed":
        reports[key]["plateau"]["passed"] = False
    elif mutation == "low_improvement":
        reports[key]["improvement_pct"] = 0.5

    decision = sog.evaluate_promotion_gate(
        candidate_params={"trailing_atr_mult": 1.1},
        champion_params=CHAMPION,
        universe_manifest=manifest,
        cells=cells,
        cell_reports=reports,
        report_hash="report-hash",
    )

    assert decision["approved"] is False
    assert code in decision["reason_codes"]


def test_versioned_publish_atomic_backup_and_rollback(tmp_path):
    legacy = tmp_path / "bayesian_opt" / "active_params.json"
    store = sog.ParameterReleaseStore(
        root_dir=tmp_path / "strategy_params",
        legacy_active_file=legacy,
    )
    manifest = _manifest()
    cells = sog.build_optimization_cells(
        manifest["universe"], _resolver, ("high",), STRATEGY_IDS, PROFILES
    )
    reports = _all_cell_reports(cells)
    candidate = {"trailing_atr_mult": 1.1}
    gate = sog.evaluate_promotion_gate(
        candidate_params=candidate,
        champion_params=CHAMPION,
        universe_manifest=manifest,
        cells=cells,
        cell_reports=reports,
        report_hash="report-hash-1",
    )
    assert gate["approved"] is True

    release1 = store.publish(
        candidate_params=candidate,
        gate_decision=gate,
        universe_manifest=manifest,
        report={"schema": "strategy_optimization_report.v2"},
        source_report_path=tmp_path / "report1.json",
        published_at="2027-01-04T00:30:00+00:00",
    )

    assert Path(release1["version_file"]).exists()
    active = store.load_active_envelope()
    assert active["schema_version"] == "strategy_params.v1"
    assert active["params"]["trailing_atr_mult"] == 1.1
    assert active["activation_mode"] == "restart_required_v1"
    assert legacy.exists()

    candidate2 = {"trailing_atr_mult": 1.2}
    gate2 = sog.evaluate_promotion_gate(
        candidate_params=candidate2,
        champion_params={**CHAMPION, **candidate},
        universe_manifest=manifest,
        cells=cells,
        cell_reports=reports,
        report_hash="report-hash-2",
    )
    release2 = store.publish(
        candidate_params=candidate2,
        gate_decision=gate2,
        universe_manifest=manifest,
        report={"schema": "strategy_optimization_report.v2"},
        source_report_path=tmp_path / "report2.json",
        published_at="2027-01-11T00:30:00+00:00",
    )

    rolled = store.rollback(reason="test rollback", version=release1["version"])
    assert rolled["active_version"] == release1["version"]
    assert store.load_active_envelope()["params"]["trailing_atr_mult"] == 1.1
    audit = (store.root_dir / "audit_log.jsonl").read_text(encoding="utf-8")
    assert "publish" in audit and "rollback" in audit
    assert release2["version"] != release1["version"]


def test_publish_rejects_tampered_candidate_not_matching_gate(tmp_path):
    store = sog.ParameterReleaseStore(root_dir=tmp_path / "params")
    manifest = _manifest()
    cells = sog.build_optimization_cells(
        manifest["universe"], _resolver, ("high",), STRATEGY_IDS, PROFILES
    )
    gate = sog.evaluate_promotion_gate(
        candidate_params={"trailing_atr_mult": 1.1},
        champion_params=CHAMPION,
        universe_manifest=manifest,
        cells=cells,
        cell_reports=_all_cell_reports(cells),
        report_hash="h",
    )

    with pytest.raises(sog.ReleaseError, match="CANDIDATE_HASH_MISMATCH"):
        store.publish(
            candidate_params={"trailing_atr_mult": 1.9},
            gate_decision=gate,
            universe_manifest=manifest,
            report={},
        )


def test_weekly_schedule_uses_utc_monday_and_iso_week():
    monday = datetime(2027, 1, 4, 0, 30, tzinfo=timezone.utc)
    previous_monday = datetime(2026, 12, 28, 0, 30, tzinfo=timezone.utc)
    same_monday = datetime(2027, 1, 4, 1, 0, tzinfo=timezone.utc)

    assert sog.should_trigger_weekly(monday, None, weekday=0) is True
    assert sog.should_trigger_weekly(monday, previous_monday, weekday=0) is True
    assert sog.should_trigger_weekly(monday, same_monday, weekday=0) is False

    wednesday = datetime(2027, 1, 6, 0, 30, tzinfo=timezone.utc)
    assert sog.should_trigger_weekly(wednesday, None, weekday=0) is False
    assert sog.should_trigger_weekly(wednesday, None, weekday=0, force=True) is True


def test_bootstrap_ci_and_dsr_are_bounded_and_directional():
    low, high = sog.bootstrap_mean_ci([0.01] * 100, iterations=300, seed=7)
    assert low > 0
    assert high >= low

    dsr = sog.deflated_sharpe_ratio(
        sharpe=2.0,
        n_observations=300,
        n_trials=20,
        trial_sharpe_std=0.5,
    )
    assert 0.0 <= dsr <= 1.0
    assert dsr > 0.9
