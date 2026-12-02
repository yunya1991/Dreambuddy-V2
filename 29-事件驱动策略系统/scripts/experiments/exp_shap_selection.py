#!/usr/bin/env python3
"""离线实验：LightGBM 原生 SHAP（pred_contrib）驱动的 M1 特征筛选。

用法：
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_shap_selection.py

口径：
    * 数据 ``ml_data/event_samples_365d_ev_micro.jsonl``；
    * 特征 / 切分 / 训练全部走 ``event_driven.m1_model``：
      ``build_feature_rows`` + ``event_level_split`` + ``train_m1``（基线直接调用）；
    * **不依赖 shap 包**：LightGBM ``booster.predict(X, pred_contrib=True)`` 每特征
      一列贡献 + 末列 bias，在 test 集上取 ``mean|SHAP|`` 排名；
    * 裁剪组按 ``mean|SHAP|`` 升序去掉最低 5 / 10 维，用与 ``train_m1`` 相同的
      参数重训并比较 Brier(raw/cal)、improvement、hit_rate、edge_vs_base、shadow；
    * 输出 ``ml_data/experiments/shap_selection.json``；不写模型产物、不联网。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把 29- 根目录加入 sys.path 才能导入 event_driven
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.m1_model import (  # noqa: PLC0415
    CATEGORICAL_FEATURES,
    EMBARGO_DAYS,
    FEATURE_NAMES,
    HIT_RATE_MIN,
    SHADOW_BRIER_GAIN,
    _balanced_weights,  # 与生产同口径的类别权重
    _best_threshold,  # 与生产同口径的阈值选择
    _brier,
    build_feature_rows,
    event_level_split,
    train_m1,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "shap_selection.json"

CROSS_FEATURES = tuple(name for name in FEATURE_NAMES if name.startswith("ev_x_"))
MICRO_FEATURES = tuple(name for name in FEATURE_NAMES if name.startswith("mv_"))
DROP_SIZES = (5, 10)
CORR_THRESHOLD = 0.8
CONSISTENCY_TOL = 1e-9

# 与 train_m1 内联参数保持一致（其 params 未导出，此处镜像；一致性检查会兜底）。
PARAMS = {
    "objective": "binary",
    "learning_rate": 0.1,
    "num_leaves": 7,
    "min_data_in_leaf": 10,
    "feature_fraction": 0.9,
    "verbose": -1,
    "seed": 42,
    "num_threads": 2,
}
NUM_BOOST_ROUND = 30


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def labeled_rows(rows: list[dict]) -> list[dict]:
    """与 train_m1 相同的标签过滤：forward_return_24h 优先，回退 forward_return。"""
    keys = ("forward_return_24h", "forward_return")
    return [
        row
        for row in rows
        if isinstance(row, dict) and any(row.get(key) is not None for key in keys)
    ]


def _forward(row: dict) -> float:
    for key in ("forward_return_24h", "forward_return"):
        value = row.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                return 0.0
    return 0.0


def _labels(rows: list[dict]) -> list[int]:
    return [1 if _forward(row) > 0 else 0 for row in rows]


def _matrix(rows: list[dict], vocab: dict, names: tuple[str, ...]) -> list[list[float]]:
    built = build_feature_rows(rows, vocab)
    return [[row[name] for name in names] for row in built]


def _metrics(
    *,
    booster,
    split: dict,
    vocab: dict,
    names: tuple[str, ...],
    calibrator,
) -> dict:
    import numpy as np

    x_valid = np.asarray(_matrix(split["valid"], vocab, names), dtype=float)
    x_test = np.asarray(_matrix(split["test"], vocab, names), dtype=float)
    y_valid = np.asarray(_labels(split["valid"]), dtype=int)
    y_test = np.asarray(_labels(split["test"]), dtype=int)

    raw_valid = [float(v) for v in booster.predict(x_valid)]
    raw_test = [float(v) for v in booster.predict(x_test)]
    calibrated_valid = [float(max(0.0, min(1.0, v))) for v in calibrator.predict(raw_valid)]
    calibrated = [float(max(0.0, min(1.0, v))) for v in calibrator.predict(raw_test)]
    threshold = _best_threshold(calibrated_valid, y_valid)

    m0 = [(float(row.get("matrix_score") or 0.0) + 1.0) / 2.0 for row in split["test"]]
    brier_m0 = _brier(m0, y_test)
    brier_raw = _brier(raw_test, y_test)
    brier_cal = _brier(calibrated, y_test)
    improvement = float((brier_m0 - brier_cal) / brier_m0 if brier_m0 > 0 else 0.0)

    base_rate = float(sum(y_test) / len(y_test)) if len(y_test) else 0.0
    brier_base = base_rate * (1.0 - base_rate)
    edge_vs_base = float((brier_base - brier_cal) / brier_base if brier_base > 0 else 0.0)
    hit_rate = (
        float(
            sum(
                1
                for probability, label in zip(calibrated, y_test, strict=False)
                if (probability >= threshold) == (label == 1)
            )
            / len(y_test)
        )
        if len(y_test)
        else 0.0
    )
    shadow_allowed = bool(
        improvement >= SHADOW_BRIER_GAIN and brier_cal < brier_base and hit_rate > HIT_RATE_MIN
    )
    return {
        "n_test": len(y_test),
        "brier_m0": round(brier_m0, 6),
        "brier_m1_raw": round(brier_raw, 6),
        "brier_m1_cal": round(brier_cal, 6),
        "brier_base": round(brier_base, 6),
        "improvement": round(improvement, 6),
        "edge_vs_base": round(edge_vs_base, 6),
        "hit_rate": round(hit_rate, 6),
        "decision_threshold": threshold,
        "shadow_allowed": shadow_allowed,
    }


def fit_and_evaluate(split: dict, vocab: dict, names: tuple[str, ...]) -> dict:
    """镜像 train_m1 训练流程，返回 booster / 校准器 / 指标（不落盘）。"""
    import lightgbm as lgb
    import numpy as np
    from sklearn.isotonic import IsotonicRegression

    x_train = np.asarray(_matrix(split["train"], vocab, names), dtype=float)
    y_train = np.asarray(_labels(split["train"]), dtype=int)
    if not len(x_train) or not len(split["valid"]) or not len(split["test"]):
        raise RuntimeError("empty_split")

    categorical_index = [names.index(name) for name in CATEGORICAL_FEATURES if name in names]
    weights_train, _ = _balanced_weights(y_train)
    booster = lgb.train(
        dict(PARAMS),
        lgb.Dataset(
            x_train,
            label=y_train,
            weight=np.asarray(weights_train, dtype=float),
            categorical_feature=categorical_index,
        ),
        num_boost_round=NUM_BOOST_ROUND,
    )
    x_valid = np.asarray(_matrix(split["valid"], vocab, names), dtype=float)
    y_valid = np.asarray(_labels(split["valid"]), dtype=int)
    calibrator = IsotonicRegression(out_of_bounds="clip")
    calibrator.fit([float(v) for v in booster.predict(x_valid)], y_valid)
    metrics = _metrics(
        booster=booster, split=split, vocab=vocab, names=names, calibrator=calibrator
    )
    return {"booster": booster, "calibrator": calibrator, "metrics": metrics}


def shap_mean_abs(booster, split: dict, vocab: dict, names: tuple[str, ...]) -> list[float]:
    """test 集 mean|SHAP|；pred_contrib 末列为 bias，剔除。"""
    import numpy as np

    x_test = np.asarray(_matrix(split["test"], vocab, names), dtype=float)
    contrib = np.asarray(booster.predict(x_test, pred_contrib=True), dtype=float)
    values = np.abs(contrib[:, : len(names)]).mean(axis=0)
    return [round(float(v), 10) for v in values]


def data_diagnostics(rows: list[dict], vocab: dict) -> dict:
    """样本列体检：零方差列无法产生 SHAP 贡献，也不可计算相关系数。"""
    import numpy as np

    features = build_feature_rows(rows, vocab)
    constant = [
        name
        for name in FEATURE_NAMES
        if len(features) == 0
        or float(np.asarray([item[name] for item in features], dtype=float).std()) <= 1e-12
    ]
    cross_nonzero = {}
    for name in CROSS_FEATURES:
        values = [float(item[name]) for item in features]
        nonzero = sum(1 for value in values if abs(value) > 1e-12)
        cross_nonzero[name] = round(nonzero / len(values), 4) if values else 0.0
    return {
        "constant_features": constant,
        "constant_cross_features": [name for name in constant if name in CROSS_FEATURES],
        "constant_micro_features": [name for name in constant if name in MICRO_FEATURES],
        "cross_feature_nonzero_ratio": cross_nonzero,
        "note": (
            "零方差列在本样本中恒为常数（多为上游未回填），其 SHAP 贡献与相关系数"
            "必然为 0/无法定义；相关结论只对其余列有效。"
        ),
    }


def _group_of(name: str) -> str:
    if name in CROSS_FEATURES:
        return "cross_asset"
    if name in MICRO_FEATURES:
        return "micro"
    return "base_or_evidence"


def correlation_pairs(rows: list[dict], vocab: dict) -> list[dict]:
    """跨资产 7 维 × 微结构 13 维的 |r|>阈值 高相关对（全样本口径）。"""
    import numpy as np

    features = build_feature_rows(rows, vocab)

    def column(name: str):
        values = np.asarray([item[name] for item in features], dtype=float)
        if values.size == 0 or float(values.std()) <= 1e-12:
            return None
        return values

    pairs: list[dict] = []
    for left in CROSS_FEATURES:
        a = column(left)
        if a is None:
            continue
        for right in MICRO_FEATURES:
            b = column(right)
            if b is None:
                continue
            r = float(np.corrcoef(a, b)[0, 1])
            if abs(r) > CORR_THRESHOLD:
                pairs.append(
                    {
                        "cross_feature": left,
                        "micro_feature": right,
                        "r": round(r, 4),
                        "abs_r": round(abs(r), 4),
                    }
                )
    pairs.sort(key=lambda item: -item["abs_r"])
    return pairs


def _blocked(reason: str, out: Path) -> int:
    payload = {"blocked": True, "reason": reason}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False))
    return 1


def main(argv: list[str] | None = None) -> int:
    samples = Path(argv[0]) if argv else DEFAULT_SAMPLES
    out = Path(argv[1]) if argv and len(argv) > 1 else DEFAULT_OUT

    if not samples.is_file():
        return _blocked(f"samples_missing:{samples}", out)

    try:
        import lightgbm as lgb  # noqa: F401
        import numpy as np  # noqa: F401
        import sklearn  # noqa: F401
    except ImportError as exc:
        return _blocked(f"dependency_unavailable:{exc}", out)

    rows = labeled_rows(load_rows(samples))
    if not rows:
        return _blocked("empty_samples", out)

    baseline = train_m1(rows, model_dir=None)
    if not baseline.get("trained"):
        return _blocked(f"train_m1_not_trained:{baseline.get('reason')}", out)

    split = event_level_split(rows, embargo_days=EMBARGO_DAYS)
    vocab = baseline.get("vocab") or {}

    # 基线（生产 train_m1 的真实 booster）在 test 集上的 mean|SHAP|
    mean_abs = shap_mean_abs(baseline["booster"], split, vocab, FEATURE_NAMES)
    total_shap = sum(mean_abs) or 1.0
    ranking = sorted(
        (
            {
                "feature": name,
                "group": _group_of(name),
                "mean_abs_shap": value,
                "share": round(value / total_shap, 6),
            }
            for name, value in zip(FEATURE_NAMES, mean_abs, strict=True)
        ),
        key=lambda item: -item["mean_abs_shap"],
    )
    rank_index = {item["feature"]: index + 1 for index, item in enumerate(ranking)}

    group_share = {}
    for group in ("cross_asset", "micro", "base_or_evidence"):
        members = [item for item in ranking if item["group"] == group]
        group_share[group] = {
            "n_features": len(members),
            "sum_mean_abs_shap": round(sum(item["mean_abs_shap"] for item in members), 10),
            "share": round(sum(item["share"] for item in members), 6),
            "ranked": [
                {
                    "feature": item["feature"],
                    "mean_abs_shap": item["mean_abs_shap"],
                    "share": item["share"],
                }
                for item in members
            ],
        }

    # 一致性校验：镜像流程重训全 40 维，指标须与 train_m1 manifest 对齐
    full = fit_and_evaluate(split, vocab, FEATURE_NAMES)
    baseline_metrics = (baseline.get("manifest") or {}).get("metrics") or {}
    consistency = {}
    max_diff = 0.0
    for key in (
        "brier_m0",
        "brier_m1_raw",
        "brier_m1_cal",
        "brier_base",
        "improvement",
        "edge_vs_base",
        "hit_rate",
    ):
        expected = baseline_metrics.get(key)
        actual = full["metrics"].get(key)
        if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
            diff = abs(float(expected) - float(actual))
            max_diff = max(max_diff, diff)
            consistency[key] = round(diff, 12)
    consistency["max_abs_diff"] = round(max_diff, 12)
    consistency["matched"] = max_diff <= CONSISTENCY_TOL

    before = {
        "feature_count": len(FEATURE_NAMES),
        "metrics": full["metrics"],
        "manifest_metrics": baseline_metrics,
    }

    after = {}
    for size in DROP_SIZES:
        dropped = [item["feature"] for item in ranking[-size:]]
        keep = [name for name in FEATURE_NAMES if name not in set(dropped)]
        result = fit_and_evaluate(split, vocab, tuple(keep))
        metrics = result["metrics"]
        after[f"drop_{size}"] = {
            "dropped": [
                {
                    "feature": name,
                    "mean_abs_shap": next(
                        item["mean_abs_shap"] for item in ranking if item["feature"] == name
                    ),
                    "rank": rank_index[name],
                }
                for name in dropped
            ],
            "kept_feature_count": len(keep),
            "metrics": metrics,
            "delta": {
                key: round(float(metrics[key]) - float(full["metrics"][key]), 6)
                for key in (
                    "brier_m1_raw",
                    "brier_m1_cal",
                    "improvement",
                    "edge_vs_base",
                    "hit_rate",
                )
            },
        }

    pairs = correlation_pairs(rows, vocab)

    payload = {
        "dataset": "xasset" if "_xasset" in samples.stem else "base",
        "samples": str(samples),
        "rows": len(rows),
        "split": {
            "n_train": len(split["train"]),
            "n_valid": len(split["valid"]),
            "n_test": len(split["test"]),
            "embargo_days": EMBARGO_DAYS,
        },
        "method": "lightgbm_pred_contrib_mean_abs_shap_on_test",
        "feature_count": len(FEATURE_NAMES),
        "top15": ranking[:15],
        "group_contribution": group_share,
        "correlation": {
            "threshold": CORR_THRESHOLD,
            "n_pairs": len(pairs),
            "pairs": pairs,
        },
        "consistency_check": consistency,
        "data_diagnostics": data_diagnostics(rows, vocab),
        "before": before,
        "after": after,
        "recommendation": _recommend(before["metrics"], after),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "top5": [item["feature"] for item in ranking[:5]],
                "group_share": {k: v["share"] for k, v in group_share.items()},
                "consistency_max_abs_diff": consistency["max_abs_diff"],
                "before": before["metrics"],
                "after": {k: v["metrics"] for k, v in after.items()},
                "recommendation": payload["recommendation"],
                "out": str(out),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _recommend(before_metrics: dict, after: dict) -> dict:
    """轻量判定：裁剪组若能在 Brier/edge/hit 上不劣于基线则算「可删」。"""
    verdicts = {}
    for key, block in after.items():
        metrics = block["metrics"]
        brier_ok = metrics["brier_m1_cal"] <= before_metrics["brier_m1_cal"] + 1e-6
        edge_ok = metrics["edge_vs_base"] >= before_metrics["edge_vs_base"] - 1e-6
        hit_ok = metrics["hit_rate"] >= before_metrics["hit_rate"] - 1e-6
        verdicts[key] = {
            "no_worse_brier": brier_ok,
            "no_worse_edge": edge_ok,
            "no_worse_hit": hit_ok,
            "suggest_drop": bool(brier_ok and edge_ok and hit_ok),
        }
    return verdicts


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
