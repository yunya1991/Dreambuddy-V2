"""cycle_forecast.attach_predictions 单测：SPEC-63 §4.2 日期组装的四条分支。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent / "scripts")
)  # noqa: guard-sys-path — 同域 scripts 内导入

import cycle_forecast as cf

FAKE = {
    "schema": "cycle_predict.v1",
    "validation": {
        "evaluated_at": "2026-12-21T00:00:00+00:00",
        "metrics": {
            "kitchin": {
                "coverage_50": 0.46,
                "coverage_90": 0.71,
                "brier_skill": -0.59,
                "mae_months": 12.3,
                "n_episodes": 6,
                "n_month_obs": 112,
            }
        },
    },
    "predictions": {
        "kitchin": {
            "phase_since": "2024-05",
            "elapsed_months": 30,
            "turn": {
                "next_phase": "passive_restock",
                "tier": "experimental",
                "tier_reason": "episode_count_caps_at_experimental",
                "residual_months": {"p05": 10, "p25": 16, "p50": 22, "p75": 34, "p95": 55},
                "disagreement": {"variants": {"km": 22}, "disagreement_months": 0},
            },
            "probability": {
                "quarter_offset": [{"q": 0, "p_turn": 0.03, "cum_p_turn": 0.03}],
                "p_turn_in_12m": 0.31,
            },
        }
    },
}


def _win(start: str, end: str, cycle: str = "kitchin") -> dict:
    return {"id": f"W-{cycle.upper()}-DUR", "cycle": cycle, "from": start, "to": end}


def test_normal_assembly() -> None:
    # 残差是「自 as_of 起的剩余月数」，日历 = phase_since + elapsed(30) + 残差
    out = cf.attach_predictions([_win("2025-01", "2032-12")], FAKE, "2026-12")[0]
    assert out["point_est"] == "2028-09"
    assert out["ci50"] == ["2028-03", "2029-09"]
    assert out["ci90"] == ["2027-09", "2031-06"]
    assert out["prediction_tier"] == "experimental"
    assert out["p_turn_in_12m"] == 0.31
    assert out["quarter_table"][0]["quarter"] == "2027-Q1"  # anchor + elapsed(30) + 3 月
    assert out["prediction_tier_reason"] == "episode_count_caps_at_experimental"
    assert out["prediction_metrics"]["coverage_50"] == 0.46
    assert out["prediction_metrics"]["n_episodes"] == 6


def test_point_before_as_of_is_pending() -> None:
    out = cf.attach_predictions([_win("2025-01", "2032-12")], FAKE, "2030-12")[0]
    assert out["prediction_status"] == "pending_confirmation"


def test_out_of_window_clamped_and_downgraded() -> None:
    out = cf.attach_predictions([_win("2025-01", "2025-12")], FAKE, "2026-12")[0]
    assert out["point_est"] == "2025-12"
    assert out["prediction_status"] == "consistency_violation"
    assert out["prediction_tier"] == "insufficient"


def test_missing_predict_file_keeps_v11_behaviour() -> None:
    window = _win("2028-03", "2031-01")
    out = cf.attach_predictions([dict(window)], None, "2026-12")[0]
    assert out == window


def test_beyond_support_marks_unavailable() -> None:
    degraded = {
        "schema": "cycle_predict.v1",
        "predictions": {
            "kitchin": {
                "phase_since": "2024-05",
                "turn": {"tier": "insufficient", "residual_months": None},
            }
        },
    }
    out = cf.attach_predictions([_win("2028-03", "2031-01")], degraded, "2026-12")[0]
    assert out["prediction_tier"] == "insufficient"
    assert out["prediction_status"] == "unavailable"
    assert "point_est" not in out
