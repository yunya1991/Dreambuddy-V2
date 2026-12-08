"""T6 RED：配对 event-cluster bootstrap 比较（challenger / analog / matrix）。

断言：
- 重采样单位是 event_id 簇，同一事件跨 bucket/horizon 的行同进同出（不退化为 iid）。
- 配对差值符号：挑战者 Brier/CRPS 更低时，(基线 - 挑战者) 差值均值为正。
- seed=42 可复现；输出含逐组与总体 95% CI 字段。
"""

from __future__ import annotations

import json

from event_driven.model_comparison import (
    bootstrap_cluster_indices,
    paired_cluster_bootstrap,
)


def _row(event_id, bucket, brier_base, brier_chal, label="up"):
    return {
        "event_id": event_id,
        "bucket": bucket,
        "actual_label": label,
        "base_brier": brier_base,
        "chal_brier": brier_chal,
    }


def test_cluster_bootstrap_keeps_event_together():
    # 同一 event_id 跨 2 个 bucket
    rows = [
        _row("e1", "us_index", 0.3, 0.1),
        _row("e1", "gold", 0.3, 0.1),
        _row("e2", "us_index", 0.3, 0.1),
        _row("e2", "gold", 0.3, 0.1),
    ]
    replicates = bootstrap_cluster_indices(rows, b=200, seed=42)
    assert len(replicates) == 200
    for rep in replicates:
        selected = set(rep)
        # e1 的两个 bucket 要么都在要么都不在；e2 同理
        assert (0 in selected) == (1 in selected)
        assert (2 in selected) == (3 in selected)


def test_paired_diff_sign_when_challenger_better():
    # 挑战者 Brier 系统性更低 → (base - chal) 均值应为正
    rows = [_row(f"e{i}", "us_index", 0.4, 0.2) for i in range(30)]

    def metric(subset):
        if not subset:
            return 0.0
        return sum(r["base_brier"] - r["chal_brier"] for r in subset) / len(subset)

    result = paired_cluster_bootstrap(rows, metric, b=500, seed=42)
    assert result["mean"] > 0
    assert result["ci_low"] > 0  # 稳定优势 → CI 下界 > 0


def test_bootstrap_reproducible_with_seed():
    rows = [_row(f"e{i}", "us_index", 0.3, 0.2) for i in range(20)]

    def metric(subset):
        return sum(r["base_brier"] for r in subset) / len(subset) if subset else 0.0

    a = paired_cluster_bootstrap(rows, metric, b=200, seed=42)
    b = paired_cluster_bootstrap(rows, metric, b=200, seed=42)
    assert a["replicates"] == b["replicates"]
    assert a["ci_low"] == b["ci_low"] and a["ci_high"] == b["ci_high"]


def test_compare_outputs_group_and_overall_ci(tmp_path, monkeypatch):
    # 构造最小 challenger + analog jsonl，调 compare 验证输出结构
    import event_driven.model_comparison as mc

    chal = tmp_path / "challenger.jsonl"
    analog = tmp_path / "analog.jsonl"
    chal_rows = [
        {
            "case_id": f"c{i}",
            "event_id": f"e{i}",
            "event_type": "nfp",
            "bucket": "us_index",
            "release_at": f"2021-01-{i+1:02d}T00:00:00+00:00",
            "actual_label": ["up", "down"][i % 2],
            "direction_prob": {"up": 0.6, "down": 0.3, "neutral": 0.1},
            "quantiles": {
                "20d": {"p10": -0.02, "p25": -0.01, "p50": 0.0, "p75": 0.01, "p90": 0.02}
            },
            "matrix_direction_prob": {"up": 0.5, "down": 0.3, "neutral": 0.2},
            "actuals": {"20d": 0.005 * i},
            "n_training": 100,
            "degraded": [],
        }
        for i in range(1, 25)
    ]
    analog_rows = [
        {
            "case_id": f"c{i}",
            "event_type": "nfp",
            "bucket": "us_index",
            "release_at": f"2021-01-{i+1:02d}T00:00:00+00:00",
            "actual_label": ["up", "down"][i % 2],
            "direction_prob": {"up": 0.5, "down": 0.3, "neutral": 0.2},
            "interval_forecast": {
                "quantiles": {
                    "20d": {"p10": -0.03, "p25": -0.015, "p50": 0.0, "p75": 0.015, "p90": 0.03}
                }
            },
            "actuals": {"car_20d": 0.005 * i},
            "degraded": [],
        }
        for i in range(1, 25)
    ]
    chal.write_text("\n".join(json.dumps(r) for r in chal_rows) + "\n", encoding="utf-8")
    analog.write_text("\n".join(json.dumps(r) for r in analog_rows) + "\n", encoding="utf-8")

    result = mc.compare(chal, analog, b=100, seed=42, min_clusters=2, write_path=None)
    assert "overall" in result and "per_group" in result
    overall = result["overall"]
    for metric in ("brier_vs_analog", "brier_vs_matrix", "crps_vs_analog", "coverage_vs_analog"):
        assert metric in overall
        assert {"mean", "ci_low", "ci_high", "n"} <= overall[metric].keys()
        # 回归：配对差值必须真正计算出来（n>0），不能被 except 吞成 None→n=0/mean=0
        assert overall[metric]["n"] > 0, f"{metric} 配对样本为空 → _join/_brier schema 错配"
    assert result["per_group"]


def test_brier_matches_multiclass_brier_contract():
    """回归：_brier 必须以 (probabilities, label) 调用 multiclass_brier，顺序错则异常被吞成 None。"""
    from event_driven.forecast_calibration import multiclass_brier
    from event_driven.model_comparison import _brier

    prob = {"up": 0.6, "down": 0.3, "neutral": 0.1}
    got = _brier("up", prob)
    assert got is not None
    assert abs(got - multiclass_brier(prob, "up")) < 1e-12
    assert _brier(None, prob) is None
    assert _brier("up", None) is None


def _hetero_rows(group_ups):
    """group_ups: {group: [up_prob,...]} → challenger 行（label 恒为 up）。"""
    rows = []
    for group, probs in group_ups.items():
        et, bk = group.split("/")
        for p in probs:
            rows.append(
                {
                    "event_type": et,
                    "bucket": bk,
                    "actual_label": "up",
                    "direction_prob": {"up": p, "down": (1 - p) / 2, "neutral": (1 - p) / 2},
                    "degraded": [],
                }
            )
    return rows


def test_group_heterogeneity_start_when_group_means_diverge():
    from event_driven.model_comparison import group_heterogeneity

    rows = _hetero_rows(
        {
            "a/x": [0.95, 0.96, 0.97, 0.98, 0.99, 0.96],
            "b/x": [0.34, 0.35, 0.36, 0.34, 0.35, 0.36],
            "c/x": [0.50, 0.51, 0.52, 0.50, 0.51, 0.52],
        }
    )
    r = group_heterogeneity(rows)
    assert r["decision"] == "start"
    assert r["icc"] >= 0.10
    assert r["anova_p"] is not None and r["anova_p"] < 0.05


def test_group_heterogeneity_no_start_when_homogeneous():
    from event_driven.model_comparison import group_heterogeneity

    same = [0.60, 0.61, 0.59, 0.60, 0.62, 0.58]
    rows = _hetero_rows({"a/x": same, "b/x": list(same), "c/x": list(same)})
    r = group_heterogeneity(rows)
    assert r["decision"] == "no_start"
    assert r["icc"] < 0.10


def test_challenger_summary_coverage_computed_not_degraded():
    """回归：_challenger_to_calib 必须对齐 summarize_prediction_group 的 record 契约
    （actuals 键为 '20d' 无 car_ 前缀、区间预测在 forecasts 键下），否则 coverage 对所有组
    退化为 n=0 / point=None，造成准入门假阴性。此测试锁定该契约不被回退。"""
    from event_driven.model_comparison import _challenger_to_calib, challenger_group_summaries

    rows = [
        {
            "case_id": f"c{i}",
            "event_id": f"e{i}",
            "event_type": "nfp",
            "bucket": "us_index",
            "release_at": f"2021-01-{i + 1:02d}T00:00:00+00:00",
            "actual_label": ["up", "down"][i % 2],
            "predicted_label": ["up", "down"][i % 2],
            "direction_prob": {"up": 0.6, "down": 0.3, "neutral": 0.1},
            "matrix_direction_prob": {"up": 0.5, "down": 0.3, "neutral": 0.2},
            "quantiles": {
                "20d": {"p10": -0.02, "p25": -0.01, "p50": 0.0, "p75": 0.01, "p90": 0.02}
            },
            "actuals": {"20d": 0.005 * i},
            "n_training": 100,
            "degraded": [],
        }
        for i in range(30)
    ]
    # 适配器键契约：forecasts（非 interval_forecast）、actuals 无 car_ 前缀
    adapted = _challenger_to_calib(rows[0])
    assert "forecasts" in adapted and "interval_forecast" not in adapted
    assert "20d" in adapted["actuals"] and "car_20d" not in adapted["actuals"]

    out = challenger_group_summaries(rows, shadow_events=228, bootstrap_b=100)
    summ = out["nfp/us_index"]["summary"]
    cov = ((summ.get("intervals") or {}).get("20d") or {}).get("coverage_80") or {}
    assert cov.get("n", 0) > 0, "coverage rows 为空 → 适配器 schema 错配"
    assert cov.get("point") is not None, "coverage point 未计算 → 适配器 schema 错配"
