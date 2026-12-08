"""T3 RED：池化 Elastic-net 多分类 Logistic 方向头。

断言：
- 输出 {up,down,neutral} 概率和为 1、非负。
- 单一模型实例（非 per-group）；跨组预测共用同一 estimator。
- 选参与评估不重叠：用 TimeSeriesSplit，best_params_ 已设定；目标行不在训练集也能预测。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from event_driven.challenger_direction import PooledElasticNetDirection
from event_driven.challenger_features import build_feature_matrix, prediction_frame
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import TimeSeriesSplit

UTC = timezone.utc


def _synthetic_pool(n_per_group=12):
    """2 event_type × 2 bucket = 4 组，标签与 ret_20d 相关，全部早于 target。"""
    target = datetime(2021, 1, 1, tzinfo=UTC)
    rng = np.random.default_rng(42)
    cases = []
    i = 0
    for et in ("nfp", "cpi"):
        for bk in ("us_index", "gold"):
            for j in range(n_per_group):
                release = target - timedelta(days=400 + i * 5)
                ret = float(rng.normal(0, 0.03))
                label = "up" if ret > 0.005 else ("down" if ret < -0.005 else "neutral")
                cases.append(
                    {
                        "case_id": f"{et}-{bk}-{j}",
                        "event_type": et,
                        "bucket": bk,
                        "release_at": release.isoformat(),
                        "surprise_z": float(rng.normal(0, 1)),
                        "pm_implied_bps": float(rng.normal(0, 3)),
                        "features": {
                            "ma200_dev_pct": float(rng.normal(0, 0.05)),
                            "vol_20d_pct_rank": float(rng.uniform(0, 1)),
                            "ret_20d": ret,
                            "vix": float(rng.uniform(12, 30)),
                        },
                        "outcome": {
                            "label": label,
                            "car_1d": ret / 3,
                            "car_5d": ret / 2,
                            "car_20d": ret,
                            "car_60d": ret * 2,
                        },
                        "meta": {
                            "as_of": "2026-12-07T00:00:00+00:00",
                            "features_as_of": release.date().isoformat(),
                        },
                    }
                )
                i += 1
    return cases, target


def test_predict_proba_sums_to_one():
    cases, target = _synthetic_pool()
    mat = build_feature_matrix(cases, target)
    model = PooledElasticNetDirection(random_state=42).select_and_fit(mat["X"], mat["y_dir"])
    # 目标行：取一个训练案例伪装成目标（仅验证概率口径，标签不参与）
    X_pred = prediction_frame(cases[0], mat["vocab"], mat["columns"], mat["medians"])
    prob = model.predict_proba_dict(X_pred)
    assert set(prob) == {"up", "down", "neutral"}
    assert sum(prob.values()) == pytest.approx(1.0, abs=1e-6)
    assert all(v >= 0 for v in prob.values())


def test_single_pooled_estimator_not_per_group():
    cases, target = _synthetic_pool()
    mat = build_feature_matrix(cases, target)
    model = PooledElasticNetDirection(random_state=42).select_and_fit(mat["X"], mat["y_dir"])
    # 单一 Pipeline + LogisticRegression，不是按 bucket 分组的 dict
    assert model.model_ is not None
    clf = model.model_.named_steps["clf"]
    assert isinstance(clf, LogisticRegression)
    assert not isinstance(model.model_, dict)
    # 两组样本走同一个模型预测
    for c in cases[:4]:
        xp = prediction_frame(c, mat["vocab"], mat["columns"], mat["medians"])
        assert sum(model.predict_proba_dict(xp).values()) == pytest.approx(1.0, abs=1e-6)


def test_selection_uses_timeseries_split_and_best_params_set():
    cases, target = _synthetic_pool()
    mat = build_feature_matrix(cases, target)
    model = PooledElasticNetDirection(random_state=42).select_and_fit(mat["X"], mat["y_dir"])
    assert model.best_params_ is not None
    assert "clf__C" in model.best_params_ and "clf__l1_ratio" in model.best_params_
    assert isinstance(model.selector_.cv, TimeSeriesSplit)
    # 选参折的测试索引不出现在训练折（TimeSeriesSplit 保证有序不重叠）
    splits = list(model.selector_.cv.split(mat["X"]))
    for tr, te in splits:
        assert len(set(tr) & set(te)) == 0
        assert tr.max() < te.min()  # 时间有序：训练全在测试之前


def test_held_out_target_predictable_without_leakage():
    cases, target = _synthetic_pool()
    # 留出最后一个案例作为目标，不进训练
    held = cases[-1]
    train_cases = cases[:-1]
    mat = build_feature_matrix(train_cases, target)
    model = PooledElasticNetDirection(random_state=42).select_and_fit(mat["X"], mat["y_dir"])
    held_ids = {m["case_id"] for m in mat["meta"]}
    assert held["case_id"] not in held_ids  # 目标不在训练集
    X_pred = prediction_frame(held, mat["vocab"], mat["columns"], mat["medians"])
    prob = model.predict_proba_dict(X_pred)
    assert sum(prob.values()) == pytest.approx(1.0, abs=1e-6)
