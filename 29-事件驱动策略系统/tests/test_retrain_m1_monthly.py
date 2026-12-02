"""test_retrain_m1_monthly.py — 月度重训脚本纯函数契约。

口径（M1 训练闭环）：
    * baseline 变体 = 去掉微观特征（缺字段按中性值），micro 变体 = 全量特征；
    * 变体选择预注册：test Brier 更低者胜，并列优先 baseline（更简单）；
    * 都不达标/未训练 → 不覆盖线上模型，只落 manifest 报告；
    * 样本过旧 → 拒绝重训（reason=samples_stale），避免用陈旧数据悄悄换模型。
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _mod():
    path = Path(__file__).resolve().parents[1] / "scripts" / "retrain_m1_monthly.py"
    spec = importlib.util.spec_from_file_location("retrain_m1_monthly", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows():
    return [
        {"event_id": "E1", "ts": "2026-11-01T00:00:00+00:00", "micro_features": {"mv_rsi14": 0.5}},
        {"event_id": "E2", "ts": "2026-11-02T00:00:00+00:00"},
    ]


def test_strip_micro_features_is_pure_copy():
    mod = _mod()
    rows = _rows()
    stripped = mod.strip_micro_features(rows)
    assert "micro_features" not in stripped[0]
    assert "micro_features" in rows[0], "不得修改入参"
    assert stripped[1] == rows[1]


def _result(trained: bool, brier_cal: float | None, *, shadow: bool = False):
    # 选择只看 valid；test 只用于门禁，故意把 test 设成更“好看”的值防止误用。
    valid = {} if brier_cal is None else {"brier_m1_cal": brier_cal}
    test = {} if brier_cal is None else {"brier_m1_cal": brier_cal - 0.05}
    return {
        "trained": trained,
        "manifest": {
            "metrics": test,
            "metrics_valid": valid,
            "gate": {"shadow_allowed": shadow},
        },
    }


def test_select_variant_uses_valid_not_test_metrics():
    mod = _mod()
    # baseline valid 更优但 test 更差；micro 反之 → 必须按 valid 选 baseline
    baseline = {
        "trained": True,
        "manifest": {
            "metrics": {"brier_m1_cal": 0.30},
            "metrics_valid": {"brier_m1_cal": 0.25},
            "gate": {"shadow_allowed": False},
        },
    }
    micro = {
        "trained": True,
        "manifest": {
            "metrics": {"brier_m1_cal": 0.24},
            "metrics_valid": {"brier_m1_cal": 0.26},
            "gate": {"shadow_allowed": False},
        },
    }
    assert mod.select_variant({"baseline": baseline, "micro": micro}) == "baseline"


def test_select_variant_uses_valid_brier_when_none_passes_gate():
    mod = _mod()
    # 都不达标 → 仍按 valid Brier 选更低者（不再强制 baseline）
    assert (
        mod.select_variant({"baseline": _result(True, 0.27), "micro": _result(True, 0.26)})
        == "micro"
    )
    assert (
        mod.select_variant({"baseline": _result(True, 0.30), "micro": _result(True, 0.27)})
        == "micro"
    )
    assert (
        mod.select_variant({"baseline": _result(True, 0.26), "micro": _result(True, 0.27)})
        == "baseline"
    )
    # baseline 未训练 → 回退到 micro
    assert (
        mod.select_variant({"baseline": _result(False, None), "micro": _result(True, 0.31)})
        == "micro"
    )
    assert (
        mod.select_variant({"baseline": _result(False, None), "micro": _result(False, None)})
        is None
    )


def test_select_variant_prefers_gate_passing_variant_over_lower_brier():
    mod = _mod()
    # micro Brier 更低但未达标；baseline 达标 → 必须选 baseline
    assert (
        mod.select_variant(
            {
                "baseline": _result(True, 0.26, shadow=True),
                "micro": _result(True, 0.24, shadow=False),
            }
        )
        == "baseline"
    )
    # 两者都达标 → 取 Brier 更低者
    assert (
        mod.select_variant(
            {
                "baseline": _result(True, 0.26, shadow=True),
                "micro": _result(True, 0.24, shadow=True),
            }
        )
        == "micro"
    )


def test_sample_age_days_uses_latest_event_ts():
    mod = _mod()
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = [
        {"ts": (now - timedelta(days=10)).isoformat()},
        {"ts": (now - timedelta(days=3)).isoformat()},
    ]
    assert mod.sample_age_days(rows, now=now) == 3
    assert mod.is_stale(rows, max_age_days=45, now=now) is False
    assert mod.is_stale(rows, max_age_days=2, now=now) is True
    assert mod.sample_age_days([], now=now) is None


def test_should_retrain_weekly_check_with_incremental_trigger():
    mod = _mod()
    # 首次/强制
    assert mod.should_retrain(new_events=0, days_since_trained=None)[0] is True
    assert mod.should_retrain(new_events=0, days_since_trained=3, force=True)[0] is True
    # 新事件够多 → 触发
    assert mod.should_retrain(
        new_events=100, days_since_trained=3, min_new_events=100, max_interval_days=35
    ) == (True, "new_events:100>=100")
    # 事件不够但距上次够久 → 触发
    assert mod.should_retrain(
        new_events=10, days_since_trained=35, min_new_events=100, max_interval_days=35
    ) == (True, "max_interval:35>=35")
    # 都不满足 → 本周不训
    assert mod.should_retrain(
        new_events=10, days_since_trained=3, min_new_events=100, max_interval_days=35
    ) == (False, "incremental_trigger_not_met")


def test_labeled_event_stats_counts_unique_events_with_label():
    mod = _mod()
    rows = [
        {"event_id": "E1", "ts": "2026-11-01T00:00:00+00:00", "forward_return_24h": 0.01},
        {"event_id": "E1", "ts": "2026-11-01T00:00:00+00:00", "forward_return_24h": 0.02},
        {"event_id": "E2", "ts": "2026-11-05T00:00:00+00:00", "forward_return_24h": None},
        {"event_id": "E3", "ts": "2026-11-03T00:00:00+00:00", "forward_return_24h": -0.01},
    ]
    n_events, latest = mod.labeled_event_stats(rows, horizon="24h")
    assert n_events == 2
    assert latest.isoformat() == "2026-11-03T00:00:00+00:00"


def test_valid_brier_gate_passes_on_strong_valid_metrics():
    """路径 A：valid 集方向正确即通过 G2（过滤后 valid 命中 67.5%）。"""
    mod = _mod()
    gate = mod._valid_brier_gate(
        {
            "brier_m0": 0.40024,
            "brier_m1_cal": 0.197953,
            "brier_base": 0.24514,
            "hit_rate": 0.675481,
        }
    )
    assert gate["passed"] is True
    assert gate["checks"]["brier_cal_lt_base"] is True
    assert gate["checks"]["hit_rate_gt_min"] is True
    assert gate["checks"]["improvement_ge_min"] is True


def test_valid_brier_gate_rejects_when_valid_hit_below_min():
    """未过滤基线 valid 命中 52.4% < 55% → 不通过。"""
    mod = _mod()
    gate = mod._valid_brier_gate(
        {
            "brier_m0": 0.40024,
            "brier_m1_cal": 0.240604,
            "brier_base": 0.24514,
            "hit_rate": 0.523995,
        }
    )
    assert gate["passed"] is False
    assert gate["checks"]["hit_rate_gt_min"] is False
