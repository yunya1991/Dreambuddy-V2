"""§7 融合评分：场景/方向 Brier+log loss、区间 CRPS/coverage、三系统配对 bootstrap。

覆盖契约：
- 场景预测 (above/in_line/below) 与资产方向 (up/down/neutral) 均按严格适当评分规则评分；
- 融合必须分别与 analog-only、实时场景-only 对照，差值为正表示融合更优；
- 按 event 簇配对 bootstrap（同事件跨 bucket 不视为独立）；
- 事件落地前快照与成熟结果按 forecast_id 对齐；缺失输入返回 None 而不是合成。
"""

from __future__ import annotations

import math

from event_driven import fusion_scoring as fs

# ---------- 原始评分规则：严格适当，数值可复算 ----------


def test_scenario_brier_perfect_confidence_is_zero():
    assert fs.scenario_brier({"above": 1.0, "in_line": 0.0, "below": 0.0}, "above") == 0.0


def test_scenario_brier_confident_wrong_is_two():
    # 3 分类：把全部质量压到错误类 → (0-1)^2 + (1-0)^2 + 0 = 2.0
    assert fs.scenario_brier({"in_line": 1.0}, "above") == 2.0


def test_scenario_brier_uniform_actual_above_is_two_thirds():
    uniform = {"above": 1 / 3, "in_line": 1 / 3, "below": 1 / 3}
    # (2/3)^2 + (1/3)^2 + (1/3)^2 = 6/9
    assert math.isclose(fs.scenario_brier(uniform, "above"), 2 / 3, rel_tol=1e-9)


def test_scenario_missing_inputs_return_none():
    assert fs.scenario_brier(None, "above") is None
    assert fs.scenario_brier({"above": 1.0}, None) is None
    assert fs.scenario_brier({"above": 1.0}, "unknown") is None
    assert fs.scenario_log_loss(None, "above") is None
    assert fs.scenario_log_loss({"above": 1.0}, "unknown") is None


def test_log_loss_perfect_is_near_zero_and_wrong_is_large():
    perfect = fs.scenario_log_loss({"above": 1.0}, "above")
    assert perfect is not None and 0.0 < perfect < 1e-9  # -log(1-eps) ≈ eps
    wrong = fs.scenario_log_loss({"above": 0.0}, "above")
    assert wrong is not None and wrong > 25.0  # -log(eps) ≈ 27.6


def test_direction_brier_and_log_loss_reuse_labels():
    assert fs.direction_brier({"up": 1.0}, "up") == 0.0
    assert fs.direction_brier({"down": 1.0}, "up") == 2.0
    ll = fs.direction_log_loss({"up": 1.0}, "up")
    assert ll is not None and ll < 1e-9


# ---------- 区间评分：复用 challenger_quantile 原语 ----------


def test_interval_coverage_inside_is_one_outside_is_zero():
    q = {"p10": -0.02, "p50": 0.0, "p90": 0.02}
    assert fs.interval_coverage(0.01, q) == 1.0
    assert fs.interval_coverage(0.05, q) == 0.0
    assert fs.interval_coverage(0.01, {"p50": 0.0}) is None  # 缺 p10/p90


def test_interval_crps_is_finite_non_negative_and_none_when_missing():
    q = {"p10": -0.02, "p50": 0.0, "p90": 0.02}
    crps = fs.interval_crps(0.01, q)
    assert crps is not None and crps >= 0.0
    assert fs.interval_crps(None, q) is None
    assert fs.interval_crps(0.01, None) is None


# ---------- forecast_id 对齐：快照 × 成熟结果 ----------


def _pred(**kw):
    return kw


def test_align_by_forecast_id_joins_three_systems_and_outcome():
    fusion_rows = [
        {"forecast_id": "f1", "scenario_prob": {"above": 1.0}},
        {
            "forecast_id": "f_only_fusion",
            "scenario_prob": {"above": 1.0},
        },  # 缺 analog/scenario → 丢弃
    ]
    analog_rows = [
        {"forecast_id": "f1", "direction_prob": {"up": 0.6, "down": 0.4}},
        {"forecast_id": "f_no_outcome", "direction_prob": {"up": 1.0}},  # 无成熟结果 → 丢弃
    ]
    scenario_rows = [{"forecast_id": "f1", "scenario_prob": {"above": 0.9, "in_line": 0.1}}]
    outcomes = {
        "f1": {"actual_scenario": "above", "actual_label": "up", "actual_returns": {"20d": 0.01}},
        "f_no_outcome": {
            "actual_scenario": "above"
        },  # 缺 actual_label/returns 也保留（按可用指标评分）
    }
    aligned = fs.align_by_forecast_id(fusion_rows, analog_rows, scenario_rows, outcomes)
    assert [r["forecast_id"] for r in aligned] == ["f1"]
    row = aligned[0]
    assert row["actual_scenario"] == "above"
    assert row["fusion"]["scenario_prob"] == {"above": 1.0}
    assert row["analog"]["direction_prob"] == {"up": 0.6, "down": 0.4}
    assert row["scenario"]["scenario_prob"] == {"above": 0.9, "in_line": 0.1}


def test_align_accepts_case_id_fallback_when_forecast_id_absent():
    fusion_rows = [{"case_id": "c1", "scenario_prob": {"above": 1.0}}]
    analog_rows = [{"case_id": "c1", "direction_prob": {"up": 1.0}}]
    scenario_rows = [{"case_id": "c1", "scenario_prob": {"above": 1.0}}]
    outcomes = {"c1": {"actual_scenario": "above", "actual_label": "up"}}
    aligned = fs.align_by_forecast_id(fusion_rows, analog_rows, scenario_rows, outcomes)
    assert len(aligned) == 1
    assert aligned[0]["forecast_id"] == "c1"


# ---------- score_row：单条对齐行展开为三系统扁平指标 ----------


def _full_row(fid="e1", scenario_actual="above"):
    return {
        "forecast_id": fid,
        "event_id": fid,
        "event_type": "fomc",
        "bucket": "us_index",
        "release_at": "2026-12-09T19:00:00+00:00",
        "actual_scenario": scenario_actual,
        "actual_label": "up",
        "actual_returns": {"20d": 0.01},
        "fusion": {
            "scenario_prob": {"above": 1.0, "in_line": 0.0, "below": 0.0},
            "direction_prob": {"up": 1.0, "down": 0.0, "neutral": 0.0},
            "quantiles": {"20d": {"p10": -0.02, "p50": 0.0, "p90": 0.02}},
        },
        "analog": {
            "scenario_prob": {"in_line": 1.0},  # 错误 → brier 2.0
            "direction_prob": {"down": 1.0},  # 错误 → brier 2.0
            "quantiles": {"20d": {"p10": -0.01, "p50": 0.0, "p90": 0.01}},
        },
        "scenario": {
            "scenario_prob": {"above": 0.5, "in_line": 0.5},  # 部分正确
            "direction_prob": None,  # 场景-only 不产方向 → None
            "quantiles": None,
        },
    }


def test_score_row_flattens_three_systems_with_correct_values():
    scored = fs.score_row(_full_row())
    # fusion 完美
    assert scored["fusion_scenario_brier"] == 0.0
    assert scored["fusion_direction_brier"] == 0.0
    assert scored["fusion_coverage"] == 1.0  # actual 0.01 ∈ [-0.02, 0.02]
    # analog 全错
    assert scored["analog_scenario_brier"] == 2.0
    assert scored["analog_direction_brier"] == 2.0
    # scenario-only 缺方向/区间 → None（不合成）
    assert scored["scenario_direction_brier"] is None
    assert scored["scenario_crps"] is None
    assert scored["scenario_coverage"] is None
    assert scored["group"] == ("fomc", "us_index")


# ---------- compare：三系统配对 event-cluster bootstrap ----------


def _rows_fusion_beats_both(n_events=40):
    rows = []
    for i in range(n_events):
        rows.append(
            {
                "forecast_id": f"e{i}",
                "event_id": f"e{i}",
                "event_type": "fomc",
                "bucket": "us_index",
                "actual_scenario": "above",
                "actual_label": "up",
                "actual_returns": {"20d": 0.01},
                "fusion": {
                    "scenario_prob": {"above": 1.0},
                    "direction_prob": {"up": 1.0},
                    "quantiles": None,
                },
                "analog": {
                    "scenario_prob": {"in_line": 1.0},
                    "direction_prob": {"down": 1.0},
                    "quantiles": None,
                },
                "scenario": {
                    "scenario_prob": {"above": 0.5, "in_line": 0.5},
                    "direction_prob": None,
                    "quantiles": None,
                },
            }
        )
    return rows


def test_compare_reports_three_way_and_fusion_beats_both_on_scenario_brier():
    result = fs.compare(_rows_fusion_beats_both(), b=200, seed=42)
    assert "fusion_vs_analog" in result["overall"]
    assert "fusion_vs_scenario" in result["overall"]
    block_a = result["overall"]["fusion_vs_analog"]["scenario_brier"]
    block_s = result["overall"]["fusion_vs_scenario"]["scenario_brier"]
    # fusion 完美 (0) vs analog 全错 (2) → 差 2；vs scenario (0.5) → 差 0.5
    assert math.isclose(block_a["mean"], 2.0, rel_tol=1e-6)
    assert block_a["ci_low"] > 0  # 融合显著更优
    assert math.isclose(block_s["mean"], 0.5, rel_tol=1e-6)
    assert block_s["ci_low"] > 0
    assert block_a["positive_means_fusion_better"] is True


def test_compare_bootstrap_is_paired_by_event_cluster_not_iid():
    # 同一 event_id 的两行永远作为一个簇一起重采样：单簇时均值恒定、CI 退化为点。
    rows = []
    for k in range(5):  # 5 行共享一个 event_id → 1 个簇
        rows.append(
            {
                "forecast_id": f"e1-{k}",
                "event_id": "evt-only",
                "event_type": "cpi",
                "bucket": "fx",
                "actual_scenario": "above",
                "actual_label": None,
                "actual_returns": None,
                "fusion": {
                    "scenario_prob": {"above": 1.0},
                    "direction_prob": None,
                    "quantiles": None,
                },
                "analog": {
                    "scenario_prob": {"in_line": 1.0},
                    "direction_prob": None,
                    "quantiles": None,
                },
                "scenario": {
                    "scenario_prob": {"above": 1.0},
                    "direction_prob": None,
                    "quantiles": None,
                },
            }
        )
    result = fs.compare(rows, b=100, seed=1)
    block = result["overall"]["fusion_vs_analog"]["scenario_brier"]
    assert math.isclose(block["ci_low"], block["mean"], rel_tol=1e-9)
    assert math.isclose(block["ci_high"], block["mean"], rel_tol=1e-9)
    assert result["meta"]["n_clusters"] == 1


def test_compare_skips_pairs_missing_a_metric():
    # scenario-only 没有方向概率 → direction_brier 对 fusion_vs_scenario 无有效对 (n=0)
    rows = _rows_fusion_beats_both(n_events=10)
    result = fs.compare(rows, b=100, seed=42)
    block = result["overall"]["fusion_vs_scenario"]["direction_brier"]
    assert block["n"] == 0
    assert block["mean"] == 0.0
