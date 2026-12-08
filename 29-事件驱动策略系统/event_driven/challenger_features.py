"""challenger_features — 挑战者模型的严格 as-of 特征矩阵构建（零未来函数）。

设计：
- 训练行只取自 ``embargoed_history``（release_at < target 且过结果窗+embargo）；
- 额外守卫：若 ``meta.features_as_of`` 晚于该行 release_at，判定为未来泄漏特征并剔除；
- 标签来自各行自身 outcome.label / car_hd，绝不从目标事件回填；
- 数值列用训练侧中位数填补（无泄漏，因全部为过去样本）；event_type/bucket one-hot + 交互；
- 词表（vocab）由全量案例库预计算一次，保证 walk-forward 各步列对齐。
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

import pandas as pd

from event_driven.forecast_calibration import EVAL_PLAN, LABELS, embargoed_history

__all__ = [
    "NUMERIC_FEATURES",
    "CATEGORICAL_COLS",
    "build_vocab",
    "feature_columns",
    "vectorize_case",
    "build_feature_matrix",
    "prediction_frame",
]

# 顶层数值特征 + features 字典内数值特征
NUMERIC_FEATURES: tuple[str, ...] = (
    "surprise_z",
    "pm_implied_bps",
    "ma200_dev_pct",
    "ma200_dev_pct_rank",
    "ret_20d",
    "ret_60d",
    "vol_20d",
    "vol_20d_pct_rank",
    "drawdown_252",
    "yield_curve_10y2y",
    "real_yield_10y",
    "vix",
    "nfci",
    "valuation_pct",
)
CATEGORICAL_COLS: tuple[str, ...] = ("event_type", "bucket")
_HORIZONS = (1, 5, 20, 60)


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _feature_value(case: Mapping[str, Any], name: str) -> Any:
    if name in case and case.get(name) is not None:
        return case.get(name)
    return (case.get("features") or {}).get(name)


def build_vocab(cases: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    """从全量案例库提取稳定的分类词表（仅类别名，不含统计量，无泄漏）。"""
    vocab: dict[str, set[str]] = {col: set() for col in CATEGORICAL_COLS}
    for case in cases:
        for col in CATEGORICAL_COLS:
            value = case.get(col)
            if value is not None and str(value):
                vocab[col].add(str(value))
    return {col: sorted(values) for col, values in vocab.items()}


def feature_columns(vocab: Mapping[str, Sequence[str]]) -> list[str]:
    cols = list(NUMERIC_FEATURES)
    for col in CATEGORICAL_COLS:
        for value in vocab.get(col, []):
            cols.append(f"{col}={value}")
    # event_type × bucket 交互
    for et in vocab.get("event_type", []):
        for bk in vocab.get("bucket", []):
            cols.append(f"event_type={et}__bucket={bk}")
    return cols


def vectorize_case(case: Mapping[str, Any], vocab: Mapping[str, Sequence[str]]) -> dict[str, float]:
    row: dict[str, float] = {}
    for name in NUMERIC_FEATURES:
        row[name] = _numeric(_feature_value(case, name))
    et = str(case.get("event_type") or "")
    bk = str(case.get("bucket") or "")
    for col in CATEGORICAL_COLS:
        for value in vocab.get(col, []):
            row[f"{col}={value}"] = 1.0 if str(case.get(col)) == value else 0.0
    for value_et in vocab.get("event_type", []):
        for value_bk in vocab.get("bucket", []):
            row[f"event_type={value_et}__bucket={value_bk}"] = (
                1.0 if (et == value_et and bk == value_bk) else 0.0
            )
    return row


def _features_as_of_leak(case: Mapping[str, Any], release: datetime) -> bool:
    fa = _parse_dt((case.get("meta") or {}).get("features_as_of"))
    return fa is not None and fa > release


def build_feature_matrix(
    cases: Iterable[Mapping[str, Any]],
    target_release: datetime,
    *,
    eval_plan: Mapping[str, Any] = EVAL_PLAN,
) -> dict[str, Any]:
    """构建目标事件时点可用的严格 as-of 训练矩阵（跨组池化）。

    返回 dict：X (DataFrame), y_dir (Series), y_returns (DataFrame), meta (list),
    medians (Series), vocab (dict), columns (list)。
    """
    if target_release.tzinfo is None:
        target_release = target_release.replace(tzinfo=timezone.utc)
    horizon = int(eval_plan.get("outcome_horizon_trading_days") or 60)
    embargo = int(eval_plan.get("embargo_trading_days") or 60)
    vocab = build_vocab(cases)
    columns = feature_columns(vocab)
    # 只取过 embargo 的历史（release_at < target 且 outcome 已实现）
    eligible = embargoed_history(
        list(cases), target_release, horizon_trading_days=horizon, embargo_trading_days=embargo
    )
    rows: list[dict[str, float]] = []
    y_dir: list[str] = []
    y_returns: list[dict[str, float | None]] = []
    meta: list[dict[str, Any]] = []
    for case in sorted(eligible, key=lambda c: str(c.get("release_at") or "")):
        release = _parse_dt(case.get("release_at"))
        if release is None or release >= target_release:
            continue
        if _features_as_of_leak(case, release):
            continue  # 未来泄漏特征行剔除
        label = str((case.get("outcome") or {}).get("label") or "")
        if label not in LABELS:
            continue
        rows.append(vectorize_case(case, vocab))
        y_dir.append(label)
        outcome = case.get("outcome") or {}
        y_returns.append({f"car_{h}d": _numeric(outcome.get(f"car_{h}d")) for h in _HORIZONS})
        meta.append(
            {
                "case_id": case.get("case_id"),
                "event_type": case.get("event_type"),
                "bucket": case.get("bucket"),
                "release_at": str(case.get("release_at")),
            }
        )
    X = pd.DataFrame(rows, columns=columns).apply(pd.to_numeric, errors="coerce")
    medians = X.median(axis=0, skipna=True)
    # 训练侧中位数填补（无泄漏）；全缺失列填 0
    X = X.fillna(medians).fillna(0.0)
    return {
        "X": X.reset_index(drop=True),
        "y_dir": pd.Series(y_dir, name="label").reset_index(drop=True),
        "y_returns": pd.DataFrame(y_returns).reset_index(drop=True),
        "meta": meta,
        "medians": medians.fillna(0.0),
        "vocab": vocab,
        "columns": columns,
    }


def prediction_frame(
    case: Mapping[str, Any],
    vocab: Mapping[str, Sequence[str]],
    columns: Sequence[str],
    medians: pd.Series,
) -> pd.DataFrame:
    """用训练侧词表/列序/中位数把单个目标案例向量化为预测行（不看其标签）。"""
    row = vectorize_case(case, vocab)
    X = pd.DataFrame([row], columns=list(columns)).apply(pd.to_numeric, errors="coerce")
    return X.fillna(pd.Series(medians)).fillna(0.0)
