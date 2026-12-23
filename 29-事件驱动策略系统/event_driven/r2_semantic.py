"""r2_semantic — R2 金融语义方向环（逐资产 LR + 逐资产死区，SPEC §7.3）。

口径（与 SPEC §7.3 逐条对应，**跑数前写死**）：

1. **逐资产逐行**：样本单位 = ``(event_id, asset_class)`` 行，标签取该行自身
   ``forward_return_24h``；同一事件在 8 个资产上标签互不相同（同号率仅 9.85%），
   故模型按资产拆开，不做「事件级单锚」也不做「资产哑变量 + 文本主效应」。
2. **死区**：``y = +1/0/−1`` 按 ``±θ_a`` 切，``θ_a = p25(abs(ret))`` **逐资产、只在当窗
   train 段估计**；``y=0`` 不进训练、不进主指标分母，弃权率如实上报。
3. **模型**：9 个逐资产 ``LogisticRegression(C=1.0, class_weight="balanced",
   solver="liblinear", max_iter=1000)``，**共享同一个** 字符级 TF-IDF 词表
   （``char_wb`` / 2–3 gram / ``min_df=3`` / ``sublinear_tf`` / L2），词表只在 train 段拟合。
   某资产 train 非弃权行 < ``MIN_ASSET_TRAIN_ROWS`` → 该资产不做文本模型，改用
   「train 段该资产多数方向的常数概率」并标 ``degraded``（常数基频永不劣于基频基线，
   也绝不假装学过语义）。
4. **方向输出**：``sem_dir = +1 if p_up > 0.5 else −1``（恒给票，不设弃权）；
   ``sem_conf = abs(2·p_up − 1) ∈ [0,1]``。弃权留给 R3 用 ``sem_conf`` 控制，
   R2 自己不引入第二个阈值参数。
5. **泄漏防护**：4 窗评估复用 ``three_ring._window_slices``（前缀 55/70/85/100%）+
   ``m1_model.event_level_split``（70/15/15、embargo 5d、事件级 cutoff）；OOF 用标题分组
   的事件级 purged K-fold。θ、词表、系数只在 train 折拟合，test/holdout 只被预测。

本模块**不写任何 gate=true**、不产方向以外的东西：产物供 R3 的 ``--dir-source sem``
消费，或按 §7.3.6 的 G1–G7 判 R2 是否过门。
"""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence

from .m1_model import EMBARGO_DAYS, event_level_split
from .three_ring import _auc, _window_fractions, _window_slices

__all__ = [
    "BASELINE_ALWAYS_UP",
    "BASELINE_MATRIX",
    "BASELINE_MULTI_MAJORITY",
    "DEAD_ZONE_Q",
    "GATE_ABSTAIN_MAX",
    "GATE_ABS_ACC",
    "GATE_AUC_MIN",
    "GATE_GAIN_PP",
    "GATE_LEG_MIN",
    "GATE_WINDOW_RATIO",
    "MIN_ASSET_TRAIN_ROWS",
    "asset_of",
    "build_label_rows",
    "dead_zone_thresholds",
    "describe_thresholds",
    "direction_of",
    "directional_metrics",
    "fit_asset_models",
    "forward_of",
    "interception_compare",
    "majority_model",
    "oof_directions",
    "oof_metrics",
    "percentile",
    "predict_p_up",
    "run_windows",
    "stratify_by_r1",
    "top_features",
    "verdict",
]

LABEL_HORIZON = "24h"
LABEL_KEYS: tuple[str, ...] = ("forward_return_24h", "forward_return")

DEAD_ZONE_Q = 0.25
MIN_ASSET_TRAIN_ROWS = 200

# 预注册基线（SPEC §7.3.1，全样本实测值；逐窗比较时用当窗 train 重算的 B0d）
BASELINE_ALWAYS_UP = 0.5119
BASELINE_MATRIX = 0.4984
BASELINE_MULTI_MAJORITY = 0.5390

# 预注册门槛（SPEC §7.3.6）
GATE_GAIN_PP = 2.0
GATE_ABS_ACC = 0.5590  # = 0.5390 + 2pp
GATE_WINDOW_RATIO = 0.75
GATE_AUC_MIN = 0.55
GATE_ABSTAIN_MAX = 0.30
GATE_LEG_MIN = 0.50

# 文本向量化口径（SPEC §7.3.3）：不改即不重新预注册
VECTORIZER_KWARGS: dict[str, Any] = {
    "analyzer": "char_wb",
    "ngram_range": (2, 3),
    "min_df": 3,
    "sublinear_tf": True,
    "norm": "l2",
}
LOGREG_KWARGS: dict[str, Any] = {
    "C": 1.0,
    "class_weight": "balanced",
    "solver": "liblinear",
    "max_iter": 1000,
}

# 注入点（测试用，避免依赖真实 sklearn 拟合速度）
VectorizerFactory = Callable[[], Any]
ModelFactory = Callable[[], Any]


# ── 基础取值 ──────────────────────────────────────────────────────────────


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def forward_of(row: Mapping[str, Any], horizon: str = LABEL_HORIZON) -> float | None:
    """取前瞻收益；缺字段返回 ``None``（**不臆造 0.0**）。"""
    keys = LABEL_KEYS if horizon == LABEL_HORIZON else (f"forward_return_{horizon}",)
    for key in keys:
        if row.get(key) is not None:
            return _to_float(row.get(key))
    return None


def asset_of(row: Mapping[str, Any]) -> str:
    """资产桶：优先 ``asset_class``，回退 ``bucket``（与 ``aux_supports`` 同构）。"""
    return str(row.get("asset_class") or row.get("bucket") or "")


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def percentile(values: Iterable[float], q: float) -> float | None:
    """线性插值分位（确定性、不引 numpy）；空输入返回 ``None``。"""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * float(q)
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


# ── 标签与死区 ────────────────────────────────────────────────────────────


def dead_zone_thresholds(
    rows: Iterable[Mapping[str, Any]], *, q: float = DEAD_ZONE_Q
) -> dict[str, float]:
    """逐资产 ``θ_a = p25(abs(ret))``；只在传入的（train）行上估计。"""
    buckets: dict[str, list[float]] = {}
    for row in rows:
        value = forward_of(row)
        asset = asset_of(row)
        if value is None or not asset:
            continue
        buckets.setdefault(asset, []).append(abs(value))
    thresholds: dict[str, float] = {}
    for asset, values in buckets.items():
        theta = percentile(values, q)
        if theta is not None:
            thresholds[asset] = float(theta)
    return thresholds


def build_label_rows(
    rows: Iterable[Mapping[str, Any]], thresholds: Mapping[str, float]
) -> list[dict[str, Any]]:
    """给每行打 ``y ∈ {−1,0,+1}``；缺阈值或缺收益的行 ``y=0`` 且 ``reason`` 标出。

    返回行结构：``{event_id, bucket, ts, title, ret, y, reason}``。``y=0`` 的两种来源必须
    区分：``dead_zone``（|ret| ≤ θ_a，属设计弃权）与 ``missing_threshold``（该资产在 train
    段没有阈值，属降级）——后者禁止被当成「中性样本」混入统计。
    """
    labeled: list[dict[str, Any]] = []
    for row in rows:
        asset = asset_of(row)
        value = forward_of(row)
        theta = thresholds.get(asset)
        reason = ""
        if value is None:
            y, reason = 0, "missing_return"
        elif theta is None:
            y, reason = 0, "missing_threshold"
        elif value > theta:
            y = 1
        elif value < -theta:
            y = -1
        else:
            y, reason = 0, "dead_zone"
        labeled.append(
            {
                "event_id": str(row.get("event_id") or ""),
                "bucket": asset,
                "ts": str(row.get("ts") or ""),
                "title": str(row.get("title") or ""),
                "ret": value,
                "y": y,
                "reason": reason,
            }
        )
    return labeled


# ── 模型 ──────────────────────────────────────────────────────────────────


def _default_vectorizer() -> Any:
    from sklearn.feature_extraction.text import TfidfVectorizer

    return TfidfVectorizer(**VECTORIZER_KWARGS)


def _default_model() -> Any:
    from sklearn.linear_model import LogisticRegression

    return LogisticRegression(**LOGREG_KWARGS)


def _asset_majority(labeled: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """逐资产多数方向（只看 ``y ≠ 0`` 的行）；平票取 +1（与全局多数同向）。"""
    tally: dict[str, list[int]] = {}
    for row in labeled:
        y = int(row["y"])
        if y == 0:
            continue
        bucket = tally.setdefault(str(row["bucket"]), [0, 0])
        bucket[0 if y > 0 else 1] += 1
    return {
        asset: (1 if counts[0] >= counts[1] else -1)
        for asset, counts in tally.items()
        if any(counts)
    }


def majority_model(labeled: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """B0d 基线：逐资产多数方向（常数），返回 ``{asset: p_up∈{0,1}}`` 结构。

    该基线**不学文本**，只用基频；R2 必须跨过它才算学到语义（SPEC §7.3.6）。
    """
    priors = _asset_majority(labeled)
    return {
        "kind": "majority",
        "p_up": {asset: 1.0 if sign > 0 else 0.0 for asset, sign in priors.items()},
    }


def fit_asset_models(
    train_rows: Iterable[Mapping[str, Any]],
    *,
    vectorizer_factory: VectorizerFactory | None = None,
    model_factory: ModelFactory | None = None,
    min_asset_rows: int = MIN_ASSET_TRAIN_ROWS,
    q: float = DEAD_ZONE_Q,
) -> dict[str, Any]:
    """在 train 行上拟合「共享词表 + 逐资产 LR」，返回可直接 ``predict_p_up`` 的结构。

    返回 ``{"vectorizer", "models": {asset: LR}, "priors": {asset: p_up}, "thresholds",
    "n_train_rows", "degraded": [...]}``。``degraded`` 里每个 ``asset:fallback_prior``
    都表示该资产**没有**训练出文本模型（样本不足或单类），预测一律走常数基频。
    """
    rows = list(train_rows)
    thresholds = dead_zone_thresholds(rows, q=q)
    labeled = build_label_rows(rows, thresholds)
    usable = [row for row in labeled if row["y"] != 0 and row["title"]]
    degraded: list[str] = []
    if not usable:
        raise ValueError("no_labeled_rows")

    vectorizer = (vectorizer_factory or _default_vectorizer)()
    matrix = vectorizer.fit_transform([row["title"] for row in usable])

    by_asset: dict[str, list[int]] = {}
    for index, row in enumerate(usable):
        by_asset.setdefault(str(row["bucket"]), []).append(index)

    models: dict[str, Any] = {}
    for asset, indices in sorted(by_asset.items()):
        labels = [1 if usable[index]["y"] > 0 else 0 for index in indices]
        if len(indices) < int(min_asset_rows):
            degraded.append(f"{asset}:fallback_prior:few_rows:{len(indices)}")
            continue
        if len(set(labels)) < 2:
            degraded.append(f"{asset}:fallback_prior:single_class")
            continue
        model = (model_factory or _default_model)()
        model.fit(matrix[indices], labels)
        models[asset] = model

    priors: dict[str, float] = {}
    tally: dict[str, list[int]] = {}
    for row in usable:
        bucket = tally.setdefault(str(row["bucket"]), [0, 0])
        bucket[0 if row["y"] > 0 else 1] += 1
    for asset, counts in tally.items():
        priors[asset] = counts[0] / (counts[0] + counts[1])

    return {
        "vectorizer": vectorizer,
        "models": models,
        "priors": priors,
        "thresholds": thresholds,
        "n_train_rows": len(usable),
        "n_assets": len(by_asset),
        "degraded": degraded,
    }


def predict_p_up(fitted: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> list[float]:
    """用已拟合结构对给定行出 ``p_up``；没有文本模型的资产走常数基频。"""
    vectorizer = fitted["vectorizer"]
    models = fitted["models"]
    priors = fitted.get("priors") or {}
    titles = [str(row.get("title") or "") for row in rows]
    matrix = vectorizer.transform(titles) if any(titles) else None
    probabilities: list[float] = []
    for index, row in enumerate(rows):
        asset = asset_of(row)
        model = models.get(asset)
        if model is None or matrix is None:
            probabilities.append(float(priors.get(asset, 0.5)))
            continue
        value = float(model.predict_proba(matrix[index])[0][1])
        probabilities.append(value)
    return probabilities


def direction_of(p_up: float) -> tuple[int, float]:
    """``(sem_dir, sem_conf)``：恒给票；``sem_conf = abs(2p−1)``。"""
    direction = 1 if float(p_up) > 0.5 else -1
    return direction, abs(2.0 * float(p_up) - 1.0)


# ── 指标 ──────────────────────────────────────────────────────────────────


def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 6) if total else None


def directional_metrics(
    p_up: Sequence[float],
    labeled: Sequence[Mapping[str, Any]],
    *,
    predicted_sign: Sequence[int] | None = None,
) -> dict[str, Any]:
    """在**非弃权行**（``y ≠ 0``）上算方向准确率 / AUC / 双腿 / 覆盖率。

    ``predicted_sign`` 为 ``None`` 时按 ``p_up > 0.5 → +1``；矩阵/多数基线可显式传入。
    """
    total = len(labeled)
    keep = [index for index, row in enumerate(labeled) if int(row["y"]) != 0]
    if not keep:
        return {
            "n": 0,
            "n_all": total,
            "coverage": _rate(len(keep), total),
            "accuracy": None,
            "auc": None,
            "long_hit": None,
            "short_hit": None,
            "n_long": 0,
            "n_short": 0,
        }
    signs = (
        list(predicted_sign)
        if predicted_sign is not None
        else [1 if float(value) > 0.5 else -1 for value in p_up]
    )
    hits = sum(1 for index in keep if signs[index] * int(labeled[index]["y"]) > 0)
    long_idx = [index for index in keep if signs[index] > 0]
    short_idx = [index for index in keep if signs[index] < 0]
    long_hit = _rate(sum(1 for index in long_idx if int(labeled[index]["y"]) > 0), len(long_idx))
    short_hit = _rate(sum(1 for index in short_idx if int(labeled[index]["y"]) < 0), len(short_idx))
    # 基线只传 sign（不给概率）→ AUC 记 None，绝不用 sign 冒充概率算 AUC
    auc = None
    if p_up:
        probabilities = [float(p_up[index]) for index in keep]
        labels = [1 if int(labeled[index]["y"]) > 0 else 0 for index in keep]
        auc = _auc(probabilities, labels)
    return {
        "n": len(keep),
        "n_all": total,
        "coverage": _rate(len(keep), total),
        "accuracy": _rate(hits, len(keep)),
        "auc": auc,
        "long_hit": long_hit,
        "short_hit": short_hit,
        "n_long": len(long_idx),
        "n_short": len(short_idx),
    }


def top_features(fitted: Mapping[str, Any], *, top_k: int = 10) -> list[str]:
    """该窗各资产模型按 ``|coef|`` 取并集 top-k 的特征名（G7 时间混淆检查用）。"""
    vectorizer = fitted.get("vectorizer")
    names = list(getattr(vectorizer, "get_feature_names_out", lambda: [])())
    scores: dict[str, float] = {}
    for model in (fitted.get("models") or {}).values():
        coefficients = getattr(model, "coef_", None)
        if coefficients is None:
            continue
        row = coefficients[0] if len(coefficients.shape) > 1 else coefficients
        for index, weight in enumerate(row):
            if index >= len(names):
                continue
            attribute = names[index]
            scores[attribute] = max(scores.get(attribute, 0.0), abs(float(weight)))
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return [name for name, _ in ranked[: int(top_k)]]


def describe_thresholds(
    thresholds: Mapping[str, float], *, close_cost: float = 0.001
) -> dict[str, dict[str, float | None]]:
    """逐资产 θ 与单边成本 ``close_cost`` 的倍数（SPEC §7.3.2 第 3 条要求上报）。"""
    return {
        asset: {
            "theta": round(float(theta), 8),
            "cost_multiple": round(float(theta) / close_cost, 4) if close_cost else None,
        }
        for asset, theta in thresholds.items()
    }


def _matrix_signs(rows: Sequence[Mapping[str, Any]]) -> list[int]:
    signs: list[int] = []
    for row in rows:
        score = _to_float(row.get("matrix_score")) or 0.0
        signs.append(1 if score > 0 else (-1 if score < 0 else 0))
    return signs


# ── 4 窗评估 ──────────────────────────────────────────────────────────────


def run_windows(
    rows: Iterable[Mapping[str, Any]],
    *,
    windows: int = 4,
    embargo_days: int = EMBARGO_DAYS,
    min_asset_rows: int = MIN_ASSET_TRAIN_ROWS,
    vectorizer_factory: VectorizerFactory | None = None,
    model_factory: ModelFactory | None = None,
) -> dict[str, Any]:
    """4 窗前缀扩张评估：train 拟合 → test 一次性裁决（SPEC §7.3.4/§7.3.6）。

    每窗独立估计 ``θ_a``（train 段）、独立拟合词表与 9 个资产模型；test 只被预测。
    同时算三条基线（B0d 逐资产多数 / B0a 恒猜上涨 / B0b 矩阵符号）在同一批 test 行上的
    准确率，供 G1/G2 比较。
    """
    rows_in = [row for row in rows or [] if isinstance(row, Mapping)]
    if not rows_in:
        raise ValueError("empty_samples")

    slices = _window_slices(rows_in, _window_fractions(int(windows)))
    by_window: list[dict[str, Any]] = []
    degraded: list[str] = []

    for window in slices:
        split = event_level_split(window["rows"], embargo_days=int(embargo_days))
        train_rows = list(split["train"])
        test_rows = list(split["test"])
        entry: dict[str, Any] = {
            "window": int(window["window"]),
            "fraction": window["fraction"],
            "cutoff_ts": window["cutoff"].isoformat(),
            "events": int(window["events"]),
            "rows": len(window["rows"]),
            "n_train": len(train_rows),
            "n_test": len(test_rows),
            "trained": False,
            "reason": "",
            "thresholds": {},
            "model": {},
            "baselines": {},
            "degraded": [],
        }
        if not train_rows or not test_rows:
            entry["reason"] = "empty_split"
            degraded.append(f"w{window['window']}:empty_split")
            by_window.append(entry)
            continue
        try:
            fitted = fit_asset_models(
                train_rows,
                vectorizer_factory=vectorizer_factory,
                model_factory=model_factory,
                min_asset_rows=int(min_asset_rows),
            )
        except ValueError as error:
            entry["reason"] = str(error)
            degraded.append(f"w{window['window']}:{error}")
            by_window.append(entry)
            continue

        thresholds = fitted["thresholds"]
        labeled_train = build_label_rows(train_rows, thresholds)
        labeled_test = build_label_rows(test_rows, thresholds)
        p_test = predict_p_up(fitted, test_rows)
        # 仅诊断：valid 段指标用来量「选阈值段 vs 未参与选择段」的落差（§7.6），不作门槛
        valid_rows = list(split["valid"])
        p_valid = predict_p_up(fitted, valid_rows) if valid_rows else []
        labeled_valid = build_label_rows(valid_rows, thresholds) if valid_rows else []

        majority = majority_model(labeled_train)
        majority_signs = [
            (
                1
                if majority["p_up"].get(asset_of(row), 0.5) > 0.5
                else (-1 if majority["p_up"].get(asset_of(row), 0.5) < 0.5 else 0)
            )
            for row in test_rows
        ]
        always_up = [1] * len(test_rows)
        matrix_signs = _matrix_signs(test_rows)
        # matrix 的 0 票用「多数方向」补齐，否则 0 会被算成必错（对基线不公平）
        matrix_filled = [
            sign if sign != 0 else majority_signs[index] for index, sign in enumerate(matrix_signs)
        ]

        entry["trained"] = True
        entry["thresholds"] = {asset: round(value, 8) for asset, value in thresholds.items()}
        entry["thresholds_detail"] = describe_thresholds(thresholds)
        entry["top_features"] = top_features(fitted)
        entry["model"] = {
            "n_train_rows": fitted["n_train_rows"],
            "n_assets_fitted": len(fitted["models"]),
            "degraded": list(fitted["degraded"]),
            "metrics": directional_metrics(p_test, labeled_test),
            "metrics_valid_diagnostic": directional_metrics(p_valid, labeled_valid),
        }
        entry["baselines"] = {
            "b0d_multi_majority": directional_metrics(
                [], labeled_test, predicted_sign=majority_signs
            ),
            "b0a_always_up": directional_metrics([], labeled_test, predicted_sign=always_up),
            "b0b_matrix": directional_metrics([], labeled_test, predicted_sign=matrix_filled),
        }
        entry["degraded"].extend(fitted["degraded"])
        degraded.extend(f"w{window['window']}:{item}" for item in fitted["degraded"])
        by_window.append(entry)

    return {"by_window": by_window, "degraded": degraded}


# ── OOF（给 R3） ──────────────────────────────────────────────────────────


def _title_key(title: str) -> str:
    return str(title or "").strip()


def _event_groups(rows: Sequence[Mapping[str, Any]]) -> list[tuple[str, str, datetime | None]]:
    """事件分组：``(event_id, title_key, 事件最早 ts)``；同标题不同事件归到同一组键。

    分组是为了让**同一标题**必落同一折（标题是事件指纹，跨折会造成同文泄漏），
    同时避免同一标题的多资产行被拆开。
    """
    seen: dict[str, tuple[str, datetime | None]] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        if not event_id:
            continue
        title = _title_key(str(row.get("title") or ""))
        moment = _parse_ts(row.get("ts"))
        current = seen.get(event_id)
        if current is None or (moment is not None and (current[1] is None or moment < current[1])):
            seen[event_id] = (title or event_id, moment)
    return [(event_id, title, moment) for event_id, (title, moment) in seen.items()]


def oof_directions(
    rows: Iterable[Mapping[str, Any]],
    *,
    n_folds: int = 4,
    embargo_days: int = EMBARGO_DAYS,
    min_asset_rows: int = MIN_ASSET_TRAIN_ROWS,
    vectorizer_factory: VectorizerFactory | None = None,
    model_factory: ModelFactory | None = None,
) -> dict[str, Any]:
    """事件级 purged K-fold（按标题分组），为**每行**产 ``sem_dir_oof`` / ``sem_conf_oof``。

    与 ``three_ring.r1_oof`` 同协议：按事件时间排序 → 等分 K 折 → 每折用「其余折 −
    embargo 隔离带」训练 → 只预测本折 holdout。每行概率都来自没见过该事件的模型。
    返回 ``{"rows": [...], "folds": [...], "dropped": n, "degraded": [...]}``。
    """
    rows_in = [row for row in rows or [] if isinstance(row, Mapping)]
    if not rows_in:
        raise ValueError("empty_samples")
    k = int(n_folds)
    if k < 2:
        raise ValueError(f"invalid_n_folds:{k}<2")

    groups = _event_groups(rows_in)
    group_of_event = {event_id: title for event_id, title, _ in groups}
    # 以「标题组」为单位排序：同标题的事件必在同折
    first_ts: dict[str, datetime] = {}
    fallback = datetime.min.replace(tzinfo=timezone.utc)
    for _, title, moment in groups:
        stamp = moment or fallback
        if title not in first_ts or stamp < first_ts[title]:
            first_ts[title] = stamp
    ordered_titles = sorted(first_ts, key=lambda key: (first_ts[key], key))
    total = len(ordered_titles)
    if total < k * 2:
        raise ValueError(f"insufficient_title_groups:{total}<{k * 2}")

    base, remainder = divmod(total, k)
    bounds = [0]
    for index in range(k):
        bounds.append(bounds[-1] + base + (1 if index < remainder else 0))

    rows_by_title: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows_in:
        title = group_of_event.get(str(row.get("event_id") or ""), "")
        if not title:
            continue
        rows_by_title.setdefault(title, []).append(row)

    degraded: list[str] = []
    folds: list[dict[str, Any]] = []
    out_rows: list[dict[str, Any]] = []
    label_rows: list[dict[str, Any]] = []
    dropped = 0
    gap = timedelta(days=max(0, int(embargo_days)))

    for index in range(k):
        holdout_titles = ordered_titles[bounds[index] : bounds[index + 1]]
        if not holdout_titles:
            degraded.append(f"fold{index}:empty_holdout")
            continue
        holdout_set = set(holdout_titles)
        holdout_times = [first_ts[title] for title in holdout_titles]
        first_ts_holdout, last_ts_holdout = min(holdout_times), max(holdout_times)
        train_titles = [
            title
            for title in ordered_titles
            if title not in holdout_set
            and (
                (first_ts_holdout - first_ts[title]) >= gap
                or (first_ts[title] - last_ts_holdout) >= gap
            )
        ]
        train_rows = [row for title in train_titles for row in rows_by_title.get(title, [])]
        holdout_rows = [row for title in holdout_titles for row in rows_by_title.get(title, [])]
        fold: dict[str, Any] = {
            "fold": index,
            "n_holdout_titles": len(holdout_titles),
            "n_train_titles": len(train_titles),
            "n_holdout_rows": len(holdout_rows),
            "n_train_rows": len(train_rows),
            "trained": False,
            "reason": "",
        }
        if not train_rows:
            fold["reason"] = "empty_train"
            degraded.append(f"fold{index}:empty_train")
            dropped += len(holdout_rows)
            folds.append(fold)
            continue
        try:
            fitted = fit_asset_models(
                train_rows,
                vectorizer_factory=vectorizer_factory,
                model_factory=model_factory,
                min_asset_rows=int(min_asset_rows),
            )
        except ValueError as error:
            fold["reason"] = str(error)
            degraded.append(f"fold{index}:{error}")
            dropped += len(holdout_rows)
            folds.append(fold)
            continue
        probabilities = predict_p_up(fitted, holdout_rows)
        labeled_holdout = build_label_rows(holdout_rows, fitted["thresholds"])
        label_rows.extend(labeled_holdout)
        for row, p_up in zip(holdout_rows, probabilities, strict=False):
            direction, confidence = direction_of(p_up)
            out_rows.append(
                {
                    "event_id": str(row.get("event_id") or ""),
                    "bucket": asset_of(row),
                    "as_of": str(row.get("ts") or ""),
                    "sem_dir_oof": int(direction),
                    "sem_conf_oof": round(float(confidence), 6),
                    "p_up_oof": round(float(p_up), 6),
                    "source": "r2_b2",
                    "fold": int(index),
                }
            )
        fold["trained"] = True
        fold["thresholds"] = {
            asset: round(value, 8) for asset, value in fitted["thresholds"].items()
        }
        fold["thresholds_detail"] = describe_thresholds(fitted["thresholds"])
        fold["top_features"] = top_features(fitted)
        fold["model_degraded"] = list(fitted["degraded"])
        degraded.extend(f"fold{index}:{item}" for item in fitted["degraded"])
        folds.append(fold)

    return {
        "rows": out_rows,
        "labels": label_rows,
        "folds": folds,
        "dropped": dropped,
        "degraded": degraded,
        "n_folds": k,
        "embargo_days": int(embargo_days),
    }


def oof_metrics(
    oof_rows: Sequence[Mapping[str, Any]],
    labeled_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """把 OOF 方向行接回标签，算合并 OOF 的准确率 / AUC / 双腿（非弃权行）。

    键 = ``(event_id, bucket)``；没有 OOF 的行（训练失败的折）计入 ``dropped``。
    """
    index = {(str(row["event_id"]), str(row["bucket"])): row for row in labeled_rows}
    probabilities: list[float] = []
    signs: list[int] = []
    labeled: list[Mapping[str, Any]] = []
    dropped = 0
    for row in oof_rows:
        key = (str(row.get("event_id") or ""), str(row.get("bucket") or ""))
        target = index.get(key)
        if target is None:
            dropped += 1
            continue
        probabilities.append(float(row.get("p_up_oof") or 0.5))
        signs.append(int(row.get("sem_dir_oof") or 0))
        labeled.append(target)
    metrics = directional_metrics(probabilities, labeled, predicted_sign=signs)
    metrics["dropped_no_label"] = dropped
    return metrics


def _binomial_p(hits: int, total: int, p0: float) -> float | None:
    """单侧二项检验 p 值（H0: 命中率 = p0，H1: 更高）；用 scipy 精确解。"""
    if total <= 0:
        return None
    from scipy.stats import binomtest

    return float(binomtest(int(hits), int(total), p0, alternative="greater").pvalue)


def _majority_within(signs_source: Sequence[tuple[str, int]]) -> dict[str, int]:
    """子集内逐资产多数方向（``(asset, y)`` 列表）；平票取 +1。"""
    tally: dict[str, list[int]] = {}
    for asset, y in signs_source:
        counts = tally.setdefault(asset, [0, 0])
        counts[0 if y > 0 else 1] += 1
    return {asset: (1 if counts[0] >= counts[1] else -1) for asset, counts in tally.items()}


def _subset_metrics(
    entries: Sequence[tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any] | None]],
) -> dict[str, Any]:
    """一组 ``(oof_row, label_row, raw_row)`` 上的四件事：R2 / 子集多数 / 矩阵 / 显著性。"""
    total = len(entries)
    if not total:
        return {
            "n": 0,
            "accuracy": None,
            "auc": None,
            "long_hit": None,
            "short_hit": None,
            "b0d_within": None,
            "matrix_within": None,
            "p_vs_half": None,
            "p_vs_b0d": None,
        }
    majority = _majority_within(
        [(str(label["bucket"]), int(label["y"])) for _, label, _ in entries]
    )
    r2_hits = r2_long = r2_long_hit = r2_short = r2_short_hit = 0
    b0d_hits = matrix_hits = 0
    probabilities: list[float] = []
    labels: list[int] = []
    for oof_row, label, raw in entries:
        y = int(label["y"])
        asset = str(label["bucket"])
        sign = int(oof_row.get("sem_dir_oof") or 0)
        if sign == 0:
            continue
        hit = sign * y > 0
        r2_hits += 1 if hit else 0
        if sign > 0:
            r2_long += 1
            r2_long_hit += 1 if hit else 0
        else:
            r2_short += 1
            r2_short_hit += 1 if hit else 0
        majority_sign = majority.get(asset, 1)
        b0d_hits += 1 if majority_sign * y > 0 else 0
        score = _to_float((raw or {}).get("matrix_score")) or 0.0
        matrix_sign = 1 if score > 0 else (-1 if score < 0 else majority_sign)
        matrix_hits += 1 if matrix_sign * y > 0 else 0
        probabilities.append(float(oof_row.get("p_up_oof") or 0.5))
        labels.append(1 if y > 0 else 0)
    counted = len(probabilities)
    if not counted:
        return {
            "n": 0,
            "accuracy": None,
            "auc": None,
            "long_hit": None,
            "short_hit": None,
            "b0d_within": None,
            "matrix_within": None,
            "p_vs_half": None,
            "p_vs_b0d": None,
        }
    accuracy = r2_hits / counted
    b0d = b0d_hits / counted
    return {
        "n": counted,
        "accuracy": round(accuracy, 6),
        "auc": _auc(probabilities, labels),
        "long_hit": _rate(r2_long_hit, r2_long),
        "short_hit": _rate(r2_short_hit, r2_short),
        "n_long": r2_long,
        "n_short": r2_short,
        "b0d_within": round(b0d, 6),
        "matrix_within": round(matrix_hits / counted, 6),
        "p_vs_half": _binomial_p(r2_hits, counted, 0.5),
        "p_vs_b0d": _binomial_p(r2_hits, counted, b0d),
    }


def stratify_by_r1(
    oof_rows: Sequence[Mapping[str, Any]],
    labels: Sequence[Mapping[str, Any]],
    raw_rows: Sequence[Mapping[str, Any]],
    *,
    p_mag_by_event: Mapping[str, float],
    tau_hi: float,
    coverage_high: float | None = None,
) -> dict[str, Any]:
    """M4：按 R1 门控（``p_mag_oof ≥ tau_hi``）分层，回答「R2 在 R1 基础上是否更显著」。

    只用 R2 的 OOF 方向与非弃权行；`vol_high`/`rest` 两组的 ``b0d_within`` 用**该子集内**
    的逐资产多数方向（参照基线，略乐观，已在 SPEC §7.3.6 M4 标注）。**不参与 verdict**。
    """
    label_index = {(str(row["event_id"]), str(row["bucket"])): row for row in labels}
    raw_index = {(str(row.get("event_id") or ""), asset_of(row)): row for row in raw_rows}
    groups: dict[
        str, list[tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any] | None]]
    ] = {
        "vol_high": [],
        "rest": [],
        "missing_p_mag": [],
    }
    for row in oof_rows:
        key = (str(row.get("event_id") or ""), str(row.get("bucket") or ""))
        target = label_index.get(key)
        if target is None or int(target["y"]) == 0:
            continue
        p_mag = p_mag_by_event.get(key[0])
        if p_mag is None:
            groups["missing_p_mag"].append((row, target, raw_index.get(key)))
            continue
        bucket = "vol_high" if float(p_mag) >= float(tau_hi) else "rest"
        groups[bucket].append((row, target, raw_index.get(key)))

    # 覆盖对齐分层：R1 的 tau_hi 是在 walk-forward 概率上选的，OOF（K-fold）概率分布不同，
    # 直接套 tau_hi 会落到尾部（实测只覆盖 2%）。故按 R1 自己的 test 覆盖率取 OOF 分位阈值，
    # 保证「高波动子集」规模与 R1 生产口径一致（这是校正概率源不匹配，不是挑阈值）。
    qmatch: dict[str, Any] = {"skipped": True}
    if coverage_high is not None and groups["rest"]:
        eligible = list(groups["vol_high"]) + list(groups["rest"])
        probabilities = [float(p_mag_by_event[str(row["event_id"])]) for row, _, _ in eligible]
        tau_q = percentile(probabilities, 1.0 - float(coverage_high))
        if tau_q is not None:
            matched = [
                entry
                for entry, probability in zip(eligible, probabilities, strict=False)
                if probability >= tau_q
            ]
            others = [
                entry
                for entry, probability in zip(eligible, probabilities, strict=False)
                if probability < tau_q
            ]
            high_matched = _subset_metrics(matched)
            rest_matched = _subset_metrics(others)
            delta_matched = (
                round(
                    (float(high_matched["accuracy"]) - float(rest_matched["accuracy"])) * 100.0, 4
                )
                if high_matched["accuracy"] is not None and rest_matched["accuracy"] is not None
                else None
            )
            gain_matched = (
                round(
                    (float(high_matched["accuracy"]) - float(high_matched["b0d_within"])) * 100.0, 4
                )
                if high_matched["accuracy"] is not None and high_matched["b0d_within"] is not None
                else None
            )
            qmatch = {
                "skipped": False,
                "coverage_target": round(float(coverage_high), 6),
                "tau_q": round(float(tau_q), 6),
                "coverage_actual": round(len(matched) / len(eligible), 6) if eligible else None,
                "vol_high": high_matched,
                "rest": rest_matched,
                "delta_high_minus_rest_pp": delta_matched,
                "gain_high_vs_b0d_pp": gain_matched,
                "answers": {
                    "q1_direction_decidable_in_vol_high": bool(
                        high_matched["p_vs_half"] is not None
                        and float(high_matched["p_vs_half"]) < 0.05
                    ),
                    "q2_high_better_than_rest": bool(
                        delta_matched is not None and delta_matched > 0
                    ),
                    "q3_high_beats_b0d": bool(gain_matched is not None and gain_matched > 0),
                },
            }

    high = _subset_metrics(groups["vol_high"])
    rest = _subset_metrics(groups["rest"])
    delta = (
        round((float(high["accuracy"]) - float(rest["accuracy"])) * 100.0, 4)
        if high["accuracy"] is not None and rest["accuracy"] is not None
        else None
    )
    gain_vs_b0d = (
        round((float(high["accuracy"]) - float(high["b0d_within"])) * 100.0, 4)
        if high["accuracy"] is not None and high["b0d_within"] is not None
        else None
    )
    return {
        "tau_hi": round(float(tau_hi), 6),
        "source": "r1_gate.global.tau_hi × p_mag_oof（事件级 OOF）",
        "vol_high": high,
        "rest": rest,
        "missing_p_mag_rows": len(groups["missing_p_mag"]),
        "delta_high_minus_rest_pp": delta,
        "vol_high_qmatch": qmatch,
        "gain_high_vs_b0d_pp": gain_vs_b0d,
        "answers": {
            "q1_direction_decidable_in_vol_high": bool(
                high["p_vs_half"] is not None and float(high["p_vs_half"]) < 0.05
            ),
            "q2_high_better_than_rest": bool(delta is not None and delta > 0),
            "q3_high_beats_b0d": bool(gain_vs_b0d is not None and gain_vs_b0d > 0),
        },
    }


def verdict(
    by_window: Sequence[Mapping[str, Any]],
    oof: Mapping[str, Any] | None = None,
    *,
    baseline: float = BASELINE_MULTI_MAJORITY,
    gain_pp: float = GATE_GAIN_PP,
    abs_acc: float = GATE_ABS_ACC,
    window_ratio: float = GATE_WINDOW_RATIO,
    auc_min: float = GATE_AUC_MIN,
    abstain_max: float = GATE_ABSTAIN_MAX,
    leg_min: float = GATE_LEG_MIN,
) -> dict[str, Any]:
    """§7.3.6 的 G1–G7 判定：只产 ``pass/fail`` 标记与证据，不改任何 gate 字段。"""
    trained = [window for window in by_window if window.get("trained")]
    flags: dict[str, Any] = {}
    accs = [
        float(window["model"]["metrics"]["accuracy"])
        for window in trained
        if window["model"]["metrics"]["accuracy"] is not None
    ]
    base_accs = [
        float(window["baselines"]["b0d_multi_majority"]["accuracy"])
        for window in trained
        if window["baselines"]["b0d_multi_majority"]["accuracy"] is not None
    ]
    coverages = [
        float(window["model"]["metrics"]["coverage"])
        for window in trained
        if window["model"]["metrics"]["coverage"] is not None
    ]
    mean_acc = sum(accs) / len(accs) if accs else None
    mean_base = sum(base_accs) / len(base_accs) if base_accs else None
    gains = [(acc - base) * 100.0 for acc, base in zip(accs, base_accs, strict=False)]
    n_windows = len(trained)
    need = math.ceil(window_ratio * n_windows) if n_windows else 0

    flags["g1_mean_gain"] = {
        "threshold_pp": round(gain_pp, 4),
        "value_pp": (
            round((mean_acc - mean_base) * 100.0, 4)
            if mean_acc is not None and mean_base is not None
            else None
        ),
        "mean_acc": mean_acc,
        "mean_baseline": mean_base,
        "pass": bool(
            mean_acc is not None
            and mean_base is not None
            and (mean_acc - mean_base) * 100.0 >= gain_pp
        ),
    }
    flags["g1_abs_acc"] = {
        "threshold": abs_acc,
        "value": mean_acc,
        "pass": bool(mean_acc is not None and mean_acc >= abs_acc),
    }
    flags["g2_window_count"] = {
        "need": need,
        "hit": sum(1 for gain in gains if gain > 0),
        "gains_pp": [round(gain, 4) for gain in gains],
        "pass": bool(n_windows and sum(1 for gain in gains if gain > 0) >= need),
    }
    if oof is not None:
        accuracy = oof.get("accuracy")
        total = int(oof.get("n") or 0)
        hits = int(round(float(accuracy) * total)) if accuracy is not None and total else 0
        p_value = _binomial_p(hits, total, baseline) if total else None
        flags["g3_binomial"] = {
            "h0": baseline,
            "hits": hits,
            "n": total,
            "p_value": p_value,
            "pass": bool(p_value is not None and p_value < 0.05),
        }
        flags["g4_auc"] = {
            "threshold": auc_min,
            "value": oof.get("auc"),
            "pass": bool(oof.get("auc") is not None and float(oof["auc"]) >= auc_min),
        }
        flags["g5_legs"] = {
            "long_hit": oof.get("long_hit"),
            "short_hit": oof.get("short_hit"),
            "pass": bool(
                oof.get("long_hit") is not None
                and oof.get("short_hit") is not None
                and float(oof["long_hit"]) >= leg_min
                and float(oof["short_hit"]) >= leg_min
            ),
        }
    flags["g6_abstain"] = {
        "threshold": abstain_max,
        "value": (1.0 - sum(coverages) / len(coverages)) if coverages else None,
        "pass": bool(coverages and (1.0 - sum(coverages) / len(coverages)) <= abstain_max),
    }
    # G7 是诊断标记（§7.3.6 原文：只在 G2 不成立时才否决），不单独参与 pass 判定
    occurrences: dict[str, int] = {}
    for window in trained:
        for name in set(window.get("top_features") or []):
            occurrences[name] = occurrences.get(name, 0) + 1
    suspects = sorted(name for name, count in occurrences.items() if count == 1)
    flags["g7_time_confound"] = {
        "n_top_features": len(occurrences),
        "single_window_features": suspects,
        "suspect": bool(suspects),
        "note": "仅在 1 窗进 top-10 的特征；G2 不成立时据此判为时间代理",
        "pass": True,
    }
    passed = all(
        bool(item.get("pass")) for name, item in flags.items() if name != "g7_time_confound"
    )
    if flags["g7_time_confound"]["suspect"] and not flags["g2_window_count"]["pass"]:
        passed = False
    return {
        "verdict": "pass" if passed else "fail",
        "baseline": baseline,
        "n_windows": n_windows,
        "flags": flags,
        "reasons": [
            name
            for name, item in flags.items()
            if not item.get("pass") or (name == "g7_time_confound" and item.get("suspect"))
        ],
    }


# ── 拦截效果（SPEC §7.5：R1 定「要拦」，R2 定「拦哪一侧」） ────────────────


def _random_sign(event_id: str, bucket: str) -> int:
    """确定性随机方向（md5，跨进程稳定），作为「随机拦截」对照 C。"""
    digest = hashlib.md5(f"{event_id}|{bucket}".encode()).hexdigest()
    return 1 if int(digest[:8], 16) % 2 == 0 else -1


def _signed_stats(pairs: Sequence[tuple[str, float]], close_cost: float) -> dict[str, Any]:
    """``(event_id, signed)`` → 行级/事件级均值与 t 检验（事件级才是有效样本）。"""
    from scipy.stats import ttest_1samp

    total = len(pairs)
    if not total:
        return {"n_rows": 0, "n_events": 0, "mean_bps": None, "t": None, "p": None}
    signed = [value for _, value in pairs]
    by_event: dict[str, list[float]] = {}
    for event_id, value in pairs:
        by_event.setdefault(event_id, []).append(value)
    event_means = [sum(values) / len(values) for values in by_event.values()]
    net = [value - close_cost for value in event_means]
    gross_bps = sum(event_means) / len(event_means) * 10000.0
    net_bps = sum(net) / len(net) * 10000.0
    t_gross = p_gross = None
    t_net = p_net = None
    if len(event_means) >= 3:
        gross_test = ttest_1samp(event_means, 0.0)
        net_test = ttest_1samp(net, 0.0)
        t_gross, p_gross = float(gross_test.statistic), float(gross_test.pvalue)
        t_net, p_net = float(net_test.statistic), float(net_test.pvalue)
    row_mean_bps = sum(signed) / total * 10000.0
    row_t = None
    if total >= 3:
        row_t = float(ttest_1samp(signed, 0.0).statistic)
    return {
        "n_rows": total,
        "n_events": len(event_means),
        "mean_bps": round(gross_bps, 4),
        "net_bps": round(net_bps, 4),
        "t": None if t_gross is None else round(t_gross, 4),
        "p": None if p_gross is None else round(p_gross, 6),
        "t_net": None if t_net is None else round(t_net, 4),
        "p_net": None if p_net is None else round(p_net, 6),
        "hit_rate": round(sum(1 for value in signed if value > 0) / total, 6),
        "row_mean_bps": round(row_mean_bps, 4),
        "row_t": None if row_t is None else round(row_t, 4),
        "mean_abs_ret_bps": round(sum(abs(value) for value in signed) / total * 10000.0, 4),
    }


def _interception_block(entries: Sequence[Mapping[str, Any]], close_cost: float) -> dict[str, Any]:
    """同一作用域内 A/B/C/D 四策略与 I1–I3。"""
    strategies: dict[str, Any] = {}
    for name in ("r2", "random", "matrix", "always_long"):
        pairs = [
            (
                str(entry["event_id"]),
                float(entry["dir"] if name == "r2" else entry[name]) * float(entry["ret"]),
            )
            for entry in entries
        ]
        blocked = [(event_id, -value) for event_id, value in pairs]
        strategies[name] = {
            "passed": _signed_stats(pairs, close_cost),
            "blocked": _signed_stats(blocked, close_cost),
        }
    r2_passed = strategies["r2"]["passed"]
    r2_blocked = strategies["r2"]["blocked"]
    random_passed = strategies["random"]["passed"]
    answers = {
        "i1_net_positive_significant": bool(
            r2_passed.get("net_bps") is not None
            and float(r2_passed["net_bps"]) > 0
            and r2_passed.get("p_net") is not None
            and float(r2_passed["p_net"]) < 0.05
        ),
        "i2_blocked_side_negative": bool(
            r2_blocked.get("mean_bps") is not None and float(r2_blocked["mean_bps"]) < 0
        ),
        "i3_beats_random": bool(
            r2_passed.get("mean_bps") is not None
            and random_passed.get("mean_bps") is not None
            and float(r2_passed["mean_bps"]) >= float(random_passed["mean_bps"])
        ),
    }
    answers["value_over_plain_r1"] = bool(
        answers["i1_net_positive_significant"] and answers["i2_blocked_side_negative"]
    )
    return {"n_rows": len(entries), "strategies": strategies, "answers": answers}


def interception_compare(
    oof_rows: Sequence[Mapping[str, Any]],
    labels: Sequence[Mapping[str, Any]],
    raw_rows: Sequence[Mapping[str, Any]],
    *,
    p_mag_by_event: Mapping[str, float],
    tau_hi: float,
    coverage_high: float | None = None,
    close_cost: float = 0.001,
) -> dict[str, Any]:
    """SPEC §7.5：R1 定「要拦」，R2 定「拦哪一侧」，对比是否优于「单纯 R1 全拦（收益恒 0）」。

    ``A`` 不单独计算——它就是 0，故只报它的机会成本（``mean_abs_ret_bps``）；
    ``B`` 的放行侧净收益若显著为正、且被拦侧显著为负，才算 R2 的拦截有价值。
    """
    label_index = {(str(row["event_id"]), str(row["bucket"])): row for row in labels}
    raw_index = {(str(row.get("event_id") or ""), asset_of(row)): row for row in raw_rows}
    majority: dict[str, list[int]] = {}
    for target in labels:
        if int(target.get("y") or 0) == 0:
            continue
        counts = majority.setdefault(str(target["bucket"]), [0, 0])
        counts[0 if int(target["y"]) > 0 else 1] += 1
    majority_sign = {
        asset: (1 if counts[0] >= counts[1] else -1) for asset, counts in majority.items()
    }

    entries: list[dict[str, Any]] = []
    for row in oof_rows:
        key = (str(row.get("event_id") or ""), str(row.get("bucket") or ""))
        target = label_index.get(key)
        if target is None or target.get("ret") is None:
            continue
        p_mag = p_mag_by_event.get(key[0])
        if p_mag is None:
            continue
        raw = raw_index.get(key) or {}
        score = _to_float(raw.get("matrix_score")) or 0.0
        entries.append(
            {
                "event_id": key[0],
                "bucket": key[1],
                "ret": float(target["ret"]),
                "p_mag": float(p_mag),
                "dir": int(row.get("sem_dir_oof") or 0) or 1,
                "random": _random_sign(key[0], key[1]),
                "matrix": (1 if score > 0 else (-1 if score < 0 else majority_sign.get(key[1], 1))),
                "always_long": 1,
            }
        )

    strata: dict[str, Any] = {}
    high = [entry for entry in entries if entry["p_mag"] >= float(tau_hi)]
    strata["tau_hi"] = {
        "coverage": round(len(high) / len(entries), 6) if entries else None,
        **_interception_block(high, close_cost),
    }
    if coverage_high is not None and entries:
        probabilities = [entry["p_mag"] for entry in entries]
        tau_q = percentile(probabilities, 1.0 - float(coverage_high))
        if tau_q is not None:
            matched = [entry for entry in entries if entry["p_mag"] >= tau_q]
            strata["qmatch"] = {
                "tau_q": round(float(tau_q), 6),
                "coverage": round(len(matched) / len(entries), 6),
                **_interception_block(matched, close_cost),
            }
    return {
        "close_cost": close_cost,
        "source": "R2 OOF 方向 × R1 门控分层；事件级聚合后 t 检验（SPEC §7.5.2）",
        "strata": strata,
        "answers": {name: block["answers"] for name, block in strata.items() if "answers" in block},
    }
