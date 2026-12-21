"""转折时点链单测：事件提取 / 三口径分歧 / 定档门槛 / 滚动回测无前视（PLAN-63 V5）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent / "scripts")
)  # noqa: guard-sys-path — 同域 scripts 内导入

import cycle_predict as cp
import cycle_predict_backtest as bt


def _seg(phase: str, start: str, end: str | None, months: int, confirmed: bool) -> dict:
    return {
        "phase": phase,
        "from_month": start,
        "to_month": end,
        "months": months,
        "confirmed": confirmed,
        "closed": end is not None,
    }


def _realtime(path: list[dict], elapsed: int = 10, since: str = "2024-05") -> dict:
    return {
        "as_of_month": "2026-12",
        "generated_at": "2026-12-21T00:00:00+00:00",
        "layers": {
            "kitchin": {
                "phase": "active_restock",
                "phase_since": since,
                "elapsed_months": elapsed,
                "phase_path": path,
                "turn_window": {"composed": {"w50": 55}},
                "sensitivity": {"span": 50},
            }
        },
    }


PATH = [
    _seg("active_restock", "2000-01", "2001-02", 14, True),
    _seg("passive_restock", "2001-03", "2001-04", 2, False),  # 噪音段
    _seg("passive_destock", "2001-05", "2002-04", 12, True),
    _seg("active_restock", "2002-05", "2003-06", 14, True),
    _seg("active_destock", "2003-07", None, 3, False),  # 噪音段（未确认）
]


def test_turns_use_confirmed_starts_and_keep_noise_months_in_gaps() -> None:
    turns = cp.kitchin_turns(_realtime(PATH))
    assert turns["segments_total"] == 5
    assert turns["segments_confirmed"] == 3
    # 事件 = confirmed 起点 2000-01 / 2001-05 / 2002-05 → 间隔 16 / 12
    assert turns["durations"] == [16, 12]
    assert max(turns["durations"]) == 16
    assert turns["last_turn_index"] == cp.month_index("2002-05")


def test_current_open_segment_is_not_an_event() -> None:
    turns = cp.kitchin_turns(_realtime(PATH))
    # 末段未确认且未结束 → 不进事件池
    assert len(turns["starts"]) == 3


def test_three_way_disagreement_includes_sensitivity_span() -> None:
    layer = _realtime(PATH, elapsed=10)["layers"]["kitchin"]
    got = cp.three_way_disagreement(layer, {"p50": 24}, 10)
    assert got["variants"] == {"km": 24, "circular_residual": 45, "sensitivity_span": 50}
    assert got["disagreement_months"] == 26


@pytest.mark.parametrize(
    "metrics,expected",
    [
        (None, "experimental"),
        (
            {"n_episodes": 3, "coverage_50": 0.5, "coverage_90": 0.9, "brier_skill": 0.1},
            "insufficient",
        ),
        (
            {"n_episodes": 6, "coverage_50": 0.45, "coverage_90": 0.72, "brier_skill": -0.2},
            "insufficient",
        ),
        (
            {"n_episodes": 6, "coverage_50": 0.45, "coverage_90": 0.75, "brier_skill": 0.02},
            "experimental",
        ),
        (
            {"n_episodes": 9, "coverage_50": 0.45, "coverage_90": 0.90, "brier_skill": 0.10},
            "validated",
        ),
    ],
)
def test_tier_thresholds(metrics, expected) -> None:
    assert cp.tier_of_metrics(metrics) == expected


def test_downgrade_never_below_experimental() -> None:
    assert cp.downgrade_tier("validated", ["disagreement_high"])[0] == "experimental"
    assert cp.downgrade_tier("experimental", ["disagreement_high"])[0] == "experimental"
    assert cp.downgrade_tier("insufficient", ["disagreement_high"])[0] == "insufficient"
    assert cp.downgrade_tier("experimental", [])[1] == []


def test_rolling_backtest_has_no_lookahead() -> None:
    path = [
        _seg("active_restock", "1995-01", "1996-02", 14, True),
        _seg("passive_restock", "1996-03", "1997-04", 14, True),
        _seg("active_restock", "1997-05", "1998-06", 14, True),
        _seg("passive_restock", "1998-07", "1999-08", 14, True),
        _seg("active_restock", "1999-09", "2000-10", 14, True),
        _seg("passive_restock", "2000-11", "2002-02", 16, True),
        _seg("active_restock", "2002-03", None, 5, False),
    ]
    records = bt.rolling_records(_realtime(path), start="2002-10", end="2002-12")
    assert records, "必须产出逐月记录"
    # 2002-03 段要 2002-09 后确认，但 2002-10 起锚点仍是 2000-11（前一段已确认）
    for rec in records:
        assert rec["anchor_month"] <= rec["month"]
    assert records[0]["anchor_month"] == "2000-11"
    assert records[0]["elapsed_months"] == 23
    assert records[0]["status"] in {"scored", "censored", "skipped_beyond_support"}


def test_rolling_backtest_scores_known_episode() -> None:
    path = [
        _seg("active_restock", "1995-01", "1996-02", 14, True),
        _seg("passive_restock", "1996-03", "1997-04", 14, True),
        _seg("active_restock", "1997-05", "1998-06", 14, True),
        _seg("passive_restock", "1998-07", "1999-08", 14, True),
        _seg("active_restock", "1999-09", "2000-10", 14, True),
        _seg("passive_restock", "2000-11", "2002-02", 16, True),
        _seg("active_restock", "2002-03", "2003-04", 14, True),
        _seg("passive_restock", "2003-05", "2004-04", 12, True),
        _seg("active_restock", "2004-05", None, 5, False),
    ]
    records = bt.rolling_records(_realtime(path), start="2002-10", end="2002-11")
    scored = [r for r in records if r["status"] == "scored"]
    assert scored, "有后续 confirmed 事件时必须可评分"
    for rec in scored:
        assert rec["actual_months"] >= 0
        assert rec["pred"]["p05"] <= rec["pred"]["p50"] <= rec["pred"]["p95"]
    assert scored[0]["actual_months"] == 7  # 真值：2002-10 → 2003-05 起点 7 月
    agg = bt.aggregate(records)
    assert agg["n_month_obs"] == len(scored)
    assert agg["n_episodes"] == 1
    assert agg["coverage_50"] in (0.0, 1.0)
