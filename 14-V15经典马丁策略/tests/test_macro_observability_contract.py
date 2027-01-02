"""宏观类别层龙头观测契约测试。"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import asset_budget_policy as abp  # noqa: E402
from martin_risk_evaluator import (  # noqa: E402
    RiskEvaluatorConfig,
    evaluate_risk_params,
)


def _daily_candles(n: int = 180) -> list[dict]:
    rows = []
    base = 100.0
    for i in range(n):
        close = base + (i % 17) * 0.8
        rows.append(
            {
                "ts": 1_700_000_000_000 + i * 86_400_000,
                "o": close - 0.4,
                "h": close + 1.2,
                "l": close - 1.1,
                "c": close,
                "v": 1000.0,
            }
        )
    return rows


def test_evaluator_emits_observation_ttl_and_valid_until():
    as_of = 1_700_000_000_000
    result = evaluate_risk_params(
        "BTC",
        daily_candles=_daily_candles(),
        weekly_candles=[],
        as_of_ms=as_of,
        config=RiskEvaluatorConfig(min_daily_bars=60, observation_ttl_sec=7200),
    )

    assert result["observation_ttl_sec"] == 7200
    assert result["valid_until_ms"] == as_of + 7_200_000
    assert result["as_of_ms"] == as_of


def test_aggregate_keeps_per_leader_observability():
    as_of = 1_700_000_000_000
    leader_results = {
        "XAU": {
            "risk_band": "low",
            "budget_tier": "risk_on",
            "reason_codes": ["WEEKLY_ANCHOR", "RATIO_LOW"],
            "as_of_ms": as_of,
            "valid_until_ms": as_of + 7_200_000,
            "range_source": "swap",
            "anchor_candle_source": "swap_weekly",
            "anchor_status": "qualified",
            "range_position_120d": 0.14,
            "range_high_120d_ts": 1_690_000_000_000,
            "range_low_120d_ts": 1_695_000_000_000,
            "anchor_high_ts": 1_690_000_000_000,
            "anchor_low_ts": 1_695_000_000_000,
        },
        "XCU": {
            "risk_band": "middle",
            "budget_tier": "neutral",
            "reason_codes": ["RATIO_MIDDLE"],
            "as_of_ms": as_of,
            "valid_until_ms": as_of + 7_200_000,
            "range_source": "swap",
            "anchor_candle_source": "swap_weekly",
            "anchor_status": "qualified",
            "range_position_120d": 0.46,
            "range_high_120d_ts": 1_690_100_000_000,
            "range_low_120d_ts": 1_695_100_000_000,
            "anchor_high_ts": 1_690_100_000_000,
            "anchor_low_ts": 1_695_100_000_000,
        },
    }

    agg = abp.aggregate_leader_risks(leader_results)

    assert agg["budget_tier"] == "neutral"
    obs = agg["leader_observations"]
    assert set(obs) == {"XAU", "XCU"}
    assert obs["XAU"]["observed_budget_tier"] == "risk_on"
    assert obs["XAU"]["reason_codes"] == ["WEEKLY_ANCHOR", "RATIO_LOW"]
    assert obs["XAU"]["data_source"] == "swap"
    assert obs["XAU"]["valid_until_ms"] == as_of + 7_200_000
    assert obs["XCU"]["range_position_120d"] == 0.46


def _snapshot_state(*, evaluated_at_ms: int, stale: bool = False) -> dict:
    return {
        "last_poll": "2023-11-15T00:10:00+00:00" if stale else "2023-11-14T22:10:00+00:00",
        "positions": {},
        "class_policy_snapshot": {
            "schema": abp.CLASS_POLICY_SNAPSHOT_SCHEMA,
            "evaluated_at_ms": evaluated_at_ms,
            "classes": {
                "crypto": {
                    "budget_tier": "risk_on",
                    "observed_budget_tier": "risk_on",
                    "leader": "BTC",
                    "leader_status": "ok",
                    "leader_observations": {
                        "BTC": {
                            "risk_band": "low",
                            "observed_budget_tier": "risk_on",
                            "budget_tier": "risk_on",
                            "reason_codes": ["RATIO_LOW"],
                            "as_of_ms": evaluated_at_ms,
                            "valid_until_ms": evaluated_at_ms + 7_200_000,
                            "data_source": "okx_index",
                            "anchor_status": "qualified",
                            "anchor_candle_source": "index_weekly",
                            "range_position_120d": 0.21,
                        }
                    },
                }
            },
            "group_quotas": {"crypto": 3, "tradfi": 2},
            "group_hard_caps": {"crypto": 4, "tradfi": 3},
            "budget_weights": {"crypto": 3.0, "us_stock": 2.0, "commodity": 1.0},
        },
    }


def test_account_view_exposes_leader_observations_when_fresh():
    evaluated = 1_700_000_000_000
    view = abp.build_account_policy_view(
        state=_snapshot_state(evaluated_at_ms=evaluated),
        state_available=True,
        equity_usd=1000.0,
        exchange_positions_count=0,
        live_ok=True,
        state_updated_at="2023-11-14T22:10:00+00:00",
        current_time=1_700_000_600.0,
    )

    crypto_line = next(x for x in view["class_budget_lines"] if x["asset_class"] == "crypto")
    obs = crypto_line["leader_observations"]["BTC"]
    assert obs["data_source"] == "okx_index"
    assert obs["reason_codes"] == ["RATIO_LOW"]
    assert crypto_line["leader_observations_stale"] is False


def test_account_view_keeps_stale_observations_for_audit():
    evaluated = 1_700_000_000_000
    view = abp.build_account_policy_view(
        state=_snapshot_state(evaluated_at_ms=evaluated, stale=True),
        state_available=True,
        equity_usd=1000.0,
        exchange_positions_count=0,
        live_ok=True,
        state_updated_at="2023-11-15T00:10:00+00:00",
        current_time=1_700_010_000.0,
    )

    crypto_line = next(x for x in view["class_budget_lines"] if x["asset_class"] == "crypto")
    assert view["snapshot_stale"] is True
    assert crypto_line["leader_status"] == "static_fallback"
    assert crypto_line["leader_observations_stale"] is True
    assert crypto_line["leader_observations"]["BTC"]["as_of_ms"] == evaluated
