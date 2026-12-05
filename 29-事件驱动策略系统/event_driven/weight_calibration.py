"""weight_calibration — 固定权重降为先验 + 滚动校准 + 收缩（SPEC-29 P1-9）。

背景（RESEARCH-传统金融事件驱动与周期波动 §6.1 缺口 6 / §7 第 8 项）：
    ``direction_fusion`` 的 0.4/0.4/0.2 与 ``stat_baseline`` 的 0.5/0.3/0.2 都是
    经验初值。预测组合文献（Bates–Granger、Timmermann）建议用滚动最优权重并收缩，
    避免小样本过拟合。

做法：
    1. 用历史样本（``event_samples``：matrix_score / stat.score / forward_return）
       在训练窗内网格搜索融合权重，最小化 Brier；
    2. 向先验做凸组合收缩 ``w=(1-λ)·ŵ+λ·w_prior``（λ 默认 0.15）；
    3. 样本外（时间后 20%）比较先验与收缩后权重的 Brier，改善 ≥5% 才接受；
    4. 样本不足 / 无预测力 → 原样返回先验（FAIL-OPEN）。

硬边界：
    * 只改权重，不改方向矩阵与门禁语义；
    * 不造数据：样本缺失直接走先验并标注原因；
    * 产物为 JSON 先验文件，调用方按需加载。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

__all__ = [
    "ACCEPT_GAIN",
    "MIN_SAMPLES",
    "PRIOR_STAT_WEIGHTS",
    "PRIOR_WEIGHTS",
    "SHRINK_LAMBDA",
    "WEIGHT_BOUNDS",
    "brier",
    "calibrate_weights",
    "default_weights_path",
    "fit_stat_weights",
    "fit_two_way",
    "load_weights",
    "save_weights",
    "shrink",
    "shrink_stat",
]

PRIOR_WEIGHTS: dict[str, float] = {"matrix": 0.40, "stat": 0.40, "llm": 0.20}
PRIOR_STAT_WEIGHTS: dict[str, float] = {"car": 0.5, "pct_forward": 0.3, "zscore": 0.2}

WEIGHT_BOUNDS: dict[str, tuple[float, float]] = {
    "matrix": (0.20, 0.60),
    "stat": (0.20, 0.60),
    "llm": (0.00, 0.30),
}
STAT_WEIGHT_BOUNDS: dict[str, tuple[float, float]] = {
    "car": (0.0, 0.80),
    "pct_forward": (0.0, 0.80),
    "zscore": (0.0, 0.80),
}

SHRINK_LAMBDA = 0.15
MIN_SAMPLES = 200
ACCEPT_GAIN = 0.05
HOLDOUT_RATIO = 0.20
GRID_STEP = 0.02
STAT_GRID_STEP = 0.10


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def default_weights_path() -> Path:
    return Path(__file__).resolve().parents[1] / "runtime" / "weight_prior.json"


def _normalize(weights: Mapping[str, float]) -> dict[str, float]:
    total = sum(float(v) for v in weights.values())
    if total <= 0:
        return dict(PRIOR_WEIGHTS)
    return {key: round(float(value) / total, 6) for key, value in weights.items()}


def _sample_score(weights: Mapping[str, float], sample: Mapping[str, Any]) -> float:
    matrix = _to_float(sample.get("matrix_score")) or 0.0
    stat_block = sample.get("stat")
    stat = 0.0
    if isinstance(stat_block, Mapping) and stat_block.get("usable", True):
        stat = _to_float(stat_block.get("score")) or 0.0
    llm = _to_float(sample.get("llm"))
    wm = float(weights.get("matrix", 0.0))
    ws = float(weights.get("stat", 0.0))
    if llm is None:
        total = wm + ws
        return (wm * matrix + ws * stat) / total if total > 0 else 0.0
    wl = float(weights.get("llm", 0.0))
    return wm * matrix + ws * stat + wl * llm


def brier(weights: Mapping[str, float], samples: Iterable[Mapping[str, Any]]) -> float:
    """Brier 分数（越小越好）；无有效样本返回 0.0。"""
    total = 0.0
    count = 0
    for sample in samples:
        forward = _to_float(sample.get("forward_return"))
        if forward is None:
            continue
        score = _clamp(_sample_score(weights, sample), -1.0, 1.0)
        probability = (score + 1.0) / 2.0
        outcome = 1.0 if forward > 0 else 0.0
        total += (probability - outcome) ** 2
        count += 1
    return total / count if count else 0.0


def shrink(
    weights: Mapping[str, float],
    prior: Mapping[str, float] | None = None,
    lam: float = SHRINK_LAMBDA,
) -> dict[str, float]:
    """向先验凸组合收缩并按边界裁剪、归一化。"""
    base = dict(prior or PRIOR_WEIGHTS)
    ratio = _clamp(float(lam), 0.0, 1.0)
    blended = {
        key: (1.0 - ratio) * float(weights.get(key, base[key])) + ratio * float(base[key])
        for key in base
    }
    clamped = {
        key: _clamp(value, *WEIGHT_BOUNDS.get(key, (0.0, 1.0))) for key, value in blended.items()
    }
    return _normalize(clamped)


def shrink_stat(
    weights: Mapping[str, float],
    prior: Mapping[str, float] | None = None,
    lam: float = SHRINK_LAMBDA,
) -> dict[str, float]:
    """stat_baseline 内部三项权重同样先验收缩。"""
    base = dict(prior or PRIOR_STAT_WEIGHTS)
    ratio = _clamp(float(lam), 0.0, 1.0)
    blended = {
        key: (1.0 - ratio) * float(weights.get(key, base[key])) + ratio * float(base[key])
        for key in base
    }
    clamped = {
        key: _clamp(value, *STAT_WEIGHT_BOUNDS.get(key, (0.0, 1.0)))
        for key, value in blended.items()
    }
    return _normalize(clamped)


def fit_two_way(
    samples: Iterable[Mapping[str, Any]],
    *,
    llm_prior: float = PRIOR_WEIGHTS["llm"],
    step: float = GRID_STEP,
) -> dict[str, float]:
    """在矩阵/统计两路上网格搜索 Brier 最优权重（llm 取先验不变）。"""
    rows = [sample for sample in samples if _to_float(sample.get("forward_return")) is not None]
    low, high = WEIGHT_BOUNDS["matrix"]
    best = dict(PRIOR_WEIGHTS)
    best_brier = float("inf")
    matrix_weight = low
    while matrix_weight <= high + 1e-9:
        stat_weight = round(1.0 - llm_prior - matrix_weight, 6)
        if WEIGHT_BOUNDS["stat"][0] <= stat_weight <= WEIGHT_BOUNDS["stat"][1]:
            candidate = {
                "matrix": round(matrix_weight, 6),
                "stat": stat_weight,
                "llm": llm_prior,
            }
            value = brier(candidate, rows)
            if value < best_brier:
                best_brier = value
                best = candidate
        matrix_weight = round(matrix_weight + step, 6)
    return best


def fit_stat_weights(
    samples: Iterable[Mapping[str, Any]],
    *,
    prior: Mapping[str, float] | None = None,
    step: float = STAT_GRID_STEP,
) -> dict[str, float]:
    """按组件样本 ``stat_components`` 拟合基线内部三项权重。

    ``stat_components`` 为已归一化的因子贡献（各 ∈ [-1,1]）：
        car = tanh(car_t/2)·sign(hist_car)
        pct_forward = (pct_5d−0.5)×2
        zscore = −zscore_20d/2
    """
    base = dict(prior or PRIOR_STAT_WEIGHTS)
    rows = [
        sample
        for sample in samples
        if isinstance(sample.get("stat_components"), Mapping)
        and sample.get("stat_components")
        and _to_float(sample.get("forward_return")) is not None
    ]
    if not rows:
        return base

    best = base
    best_brier = float("inf")
    car_low, car_high = STAT_WEIGHT_BOUNDS["car"]
    pct_low, pct_high = STAT_WEIGHT_BOUNDS["pct_forward"]
    z_low, z_high = STAT_WEIGHT_BOUNDS["zscore"]

    car_weight = car_low
    while car_weight <= car_high + 1e-9:
        pct_weight = pct_low
        while pct_weight <= pct_high + 1e-9:
            z_weight = round(1.0 - car_weight - pct_weight, 6)
            if z_low <= z_weight <= z_high:
                candidate = {
                    "car": round(car_weight, 6),
                    "pct_forward": round(pct_weight, 6),
                    "zscore": z_weight,
                }
                total = 0.0
                for sample in rows:
                    parts = sample["stat_components"]
                    score = (
                        candidate["car"] * float(parts.get("car") or 0.0)
                        + candidate["pct_forward"] * float(parts.get("pct_forward") or 0.0)
                        + candidate["zscore"] * float(parts.get("zscore") or 0.0)
                    )
                    probability = (_clamp(score, -1.0, 1.0) + 1.0) / 2.0
                    outcome = 1.0 if float(sample["forward_return"]) > 0 else 0.0
                    total += (probability - outcome) ** 2
                value = total / len(rows)
                if value < best_brier:
                    best_brier = value
                    best = candidate
            pct_weight = round(pct_weight + step, 6)
        car_weight = round(car_weight + step, 6)
    return best


def calibrate_weights(
    samples: Iterable[Mapping[str, Any]],
    *,
    prior: Mapping[str, float] | None = None,
    stat_prior: Mapping[str, float] | None = None,
    lam: float = SHRINK_LAMBDA,
    min_samples: int = MIN_SAMPLES,
    holdout_ratio: float = HOLDOUT_RATIO,
) -> dict[str, Any]:
    """滚动校准入口：返回可落盘的权重先验结果（不写文件）。"""
    base_prior = dict(prior or PRIOR_WEIGHTS)
    base_stat_prior = dict(stat_prior or PRIOR_STAT_WEIGHTS)
    rows = [sample for sample in samples if _to_float(sample.get("forward_return")) is not None]
    rows.sort(key=lambda sample: str(sample.get("ts") or ""))
    count = len(rows)
    now = datetime.now(timezone.utc).isoformat()

    stat_rows = [
        sample
        for sample in rows
        if isinstance(sample.get("stat_components"), Mapping) and sample.get("stat_components")
    ]
    if len(stat_rows) >= min_samples:
        stat_weights = shrink_stat(
            fit_stat_weights(stat_rows, prior=base_stat_prior), base_stat_prior, lam
        )
        stat_note = "stat_weights_calibrated"
    else:
        stat_weights = base_stat_prior
        stat_note = "stat_weights_prior:insufficient_component_samples"

    if count < min_samples:
        return {
            "version": 1,
            "as_of": now,
            "n_samples": count,
            "prior": base_prior,
            "weights": base_prior,
            "stat_prior": base_stat_prior,
            "stat_weights": stat_weights,
            "stat_note": stat_note,
            "shrink_lambda": lam,
            "brier_prior": round(brier(base_prior, rows), 6),
            "brier_calibrated": None,
            "brier_gain": None,
            "accepted": False,
            "window": {"n_train": 0, "n_holdout": 0, "first_day": None, "last_day": None},
            "note": f"insufficient_samples:{count}<{min_samples}",
        }

    holdout_n = max(1, int(round(count * _clamp(float(holdout_ratio), 0.0, 0.5))))
    train = rows[: count - holdout_n]
    holdout = rows[count - holdout_n :]

    fitted = fit_two_way(train)
    calibrated = shrink(fitted, base_prior, lam)
    brier_prior = brier(base_prior, holdout)
    brier_calibrated = brier(calibrated, holdout)
    gain = (brier_prior - brier_calibrated) / brier_prior if brier_prior > 0 else 0.0
    accepted = gain >= ACCEPT_GAIN

    return {
        "version": 1,
        "as_of": now,
        "n_samples": count,
        "prior": base_prior,
        "weights": calibrated if accepted else base_prior,
        "stat_prior": base_stat_prior,
        "stat_weights": stat_weights,
        "stat_note": stat_note,
        "shrink_lambda": lam,
        "brier_prior": round(brier_prior, 6),
        "brier_calibrated": round(brier_calibrated, 6),
        "brier_gain": round(gain, 6),
        "accepted": accepted,
        "window": {
            "n_train": len(train),
            "n_holdout": len(holdout),
            "first_day": str(rows[0].get("ts") or "")[:10] or None,
            "last_day": str(rows[-1].get("ts") or "")[:10] or None,
        },
        "note": "accepted" if accepted else f"brier_gain_below:{gain:.4f}<{ACCEPT_GAIN}",
    }


def save_weights(result: Mapping[str, Any], path: str | Path | None = None) -> str:
    """原子性无关的简单落盘；返回实际路径。"""
    target = Path(path) if path else default_weights_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(dict(result), ensure_ascii=False, indent=2), encoding="utf-8")
    return str(target)


def load_weights(path: str | Path | None = None) -> dict | None:
    """读取权重先验文件；缺失/损坏/缺字段返回 None（调用方回退常量）。"""
    target = Path(path) if path else default_weights_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("weights"), Mapping):
        return None
    return payload
