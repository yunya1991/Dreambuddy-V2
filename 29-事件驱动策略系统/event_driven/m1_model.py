"""m1_model — 专属轻量模型 M1（LightGBM + 等渗校准 + 准入闸门）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.7 / §10 P2-1~P2-3

硬口径：
    * 有标签事件 <500 → **不训练 M1**，保持 M0（矩阵 + 统计基线）；
    * 按事件时间切分（70/15/15）+ embargo ≥5 天，禁止泄漏；
    * 相对 M0 Brier 改善 ≥5% **且** 赢过常数基准率 Brier、命中率 >52% 才允许
      shadow（只赢 M0 可能只是校准到样本偏置，没有方向 edge）；shadow 30 天后才 live；
    * 特征只取现有样本字段，缺特征不臆造（§5.7 的 54 指标待证据包回填后再扩）。

产物：
    ``models/event_model_v1.txt`` + ``models/model_manifest.json``（版本/特征/指标/
    数据窗口/manifest_hash），供 29 进程内懒加载与回放校验。
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .evidence_features import EVIDENCE_FEATURE_NAMES
from .micro_features import MICRO_FEATURE_NAMES
from .micro_features import NEUTRAL_VALUES as MICRO_NEUTRAL_VALUES
from .shock_features import NEUTRAL_VALUES as SHOCK_NEUTRAL_VALUES
from .shock_features import SHOCK_FEATURE_NAMES
from .source_features import NEUTRAL_VALUES as SOURCE_NEUTRAL_VALUES
from .source_features import SOURCE_FEATURE_NAMES

__all__ = [
    "CALIBRATOR_FILE",
    "CATEGORICAL_FEATURES",
    "EMBARGO_DAYS",
    "FEATURE_NAMES",
    "MIN_EVENTS",
    "SHADOW_BRIER_GAIN",
    "SHOCK_FEATURE_NAMES",
    "SOURCE_FEATURE_NAMES",
    "VOCAB_FILE",
    "IsotonicCalibrator",
    "build_feature_rows",
    "event_level_split",
    "load_m1",
    "meta_label_for",
    "predict_matrix",
    "predict_proba",
    "train_m1",
    "validate_samples",
]

# 训练产物契约：booster 文本 + manifest 之外，分类编码与校准器必须一并落盘，
# 否则线上无法按训练口径还原特征与概率。
VOCAB_FILE = "model_vocab.json"
CALIBRATOR_FILE = "isotonic_calibrator.json"

MIN_EVENTS = 500
EMBARGO_DAYS = 5
SHADOW_BRIER_GAIN = 0.05
FEATURE_NAMES: tuple[str, ...] = (
    (
        "matrix_score",
        "stat_score",
        "stat_usable",
        "zscore",
        "event_type_code",
        "asset_class_code",
        "sub_type_code",
        "vol20",
        "mom20",
        "ma_dist",
        "dd60",
        "xs_dispersion",
        "event_importance",
        "event_is_important",
        "event_surprise",
        # 两段式元标记的主信号强度/方向（仅由 matrix_score 派生，无未来信息）：
        # matrix_score 值域 -1..1（= raw_sign/2），故强度取 |score|、方向取 sign(score)，
        # 不能写成 |score-0.5|*2（那是假定值域 0..1 的错误归约）。
        "signal_dir",
        "signal_strength",
    )
    + EVIDENCE_FEATURE_NAMES
    + MICRO_FEATURE_NAMES
)
HIT_RATE_MIN = 0.55
CATEGORICAL_FEATURES: tuple[str, ...] = (
    "event_type_code",
    "asset_class_code",
    "sub_type_code",
)
_REQUIRED_FIELDS = ("event_id", "asset_class", "matrix_score", "stat", "forward_return", "ts")
_CATEGORICAL_SOURCES = ("event_type", "asset_class", "sub_type")


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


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


def validate_samples(samples: Iterable[Mapping[str, Any]]) -> tuple[bool, str]:
    """校验样本必备字段；不修改数据，不做任何补全。"""
    rows = list(samples or [])
    if not rows:
        return False, "empty_samples"
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            return False, f"invalid_row@{index}"
        for field in _REQUIRED_FIELDS:
            if field not in row or row.get(field) is None:
                return False, f"missing_field:{field}@row{index}"
        if not isinstance(row.get("stat"), Mapping):
            return False, f"invalid_stat@row{index}"
        if _parse_ts(row.get("ts")) is None:
            return False, f"invalid_ts@row{index}"
    return True, "ok"


def _build_vocab(values: Iterable[Any]) -> dict[str, int]:
    unique = sorted({str(value or "") for value in values})
    return {value: index for index, value in enumerate(unique)}


def _vocab_from(samples: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    rows = list(samples or [])
    return {
        source: _build_vocab(row.get(source) for row in rows) for source in _CATEGORICAL_SOURCES
    }


def build_feature_rows(
    samples: Iterable[Mapping[str, Any]],
    vocab: Mapping[str, Mapping[str, int]] | None = None,
) -> list[dict[str, float]]:
    """样本 → 特征行（不读未来信息；分类变量仅做稳定编码）。"""
    rows = [row for row in samples or [] if isinstance(row, Mapping)]
    mapping = vocab or _vocab_from(rows)
    features: list[dict[str, float]] = []
    for row in rows:
        stat = row.get("stat") if isinstance(row.get("stat"), Mapping) else {}
        price = row.get("features") if isinstance(row.get("features"), Mapping) else {}
        raw_evidence = row.get("evidence_features")
        evidence = raw_evidence if isinstance(raw_evidence, Mapping) else {}
        raw_micro = row.get("micro_features")
        micro = raw_micro if isinstance(raw_micro, Mapping) else {}
        raw_source = row.get("source_features")
        source = raw_source if isinstance(raw_source, Mapping) else {}
        raw_shock = row.get("shock_features")
        shock = raw_shock if isinstance(raw_shock, Mapping) else {}
        features.append(
            {
                "matrix_score": _to_float(row.get("matrix_score")),
                "signal_dir": 1.0 if _to_float(row.get("matrix_score")) >= 0.0 else -1.0,
                "signal_strength": abs(_to_float(row.get("matrix_score"))),
                "stat_score": _to_float(stat.get("score")),
                "stat_usable": 1.0 if stat.get("usable") else 0.0,
                "zscore": _to_float(stat.get("zscore")),
                "event_type_code": float(
                    mapping.get("event_type", {}).get(str(row.get("event_type") or ""), 0)
                ),
                "asset_class_code": float(
                    mapping.get("asset_class", {}).get(str(row.get("asset_class") or ""), 0)
                ),
                "sub_type_code": float(
                    mapping.get("sub_type", {}).get(str(row.get("sub_type") or ""), 0)
                ),
                "vol20": _to_float(price.get("vol20")),
                "mom20": _to_float(price.get("mom20")),
                "ma_dist": _to_float(price.get("ma_dist")),
                "dd60": _to_float(price.get("dd60")),
                "xs_dispersion": _to_float(price.get("xs_dispersion")),
                # 事件强度/意外度：importance 已有真实值；surprise/is_important
                # 目前样本多为空，先以中性 0 占位，等宏观 actual/expected 数据源接入。
                "event_importance": _to_float(row.get("importance")) / 100.0,
                "event_is_important": 1.0 if row.get("is_important") else 0.0,
                "event_surprise": _to_float(row.get("surprise")),
                **{name: _to_float(evidence.get(name)) for name in EVIDENCE_FEATURE_NAMES},
                **{
                    name: _to_float(micro.get(name, MICRO_NEUTRAL_VALUES.get(name, 0.0)))
                    for name in MICRO_FEATURE_NAMES
                },
                # P1 候选特征：来源门四维 + 即时冲击。是否进 ``FEATURE_NAMES``
                # 由 scripts/experiments/exp_gain_p1_features.py 消融决定。
                **{
                    name: _to_float(source.get(name, SOURCE_NEUTRAL_VALUES.get(name, 0.0)))
                    for name in SOURCE_FEATURE_NAMES
                },
                **{
                    name: _to_float(shock.get(name, SHOCK_NEUTRAL_VALUES.get(name, 0.0)))
                    for name in SHOCK_FEATURE_NAMES
                },
            }
        )
        # P2 候选派生列：z 分数三元（价格 z score / 周期 z score / 周期分位）合并为一维。
        # 是否入模由 scripts/experiments/exp_p2_prune_features.py 消融决定。
        features[-1]["z_consensus"] = round(
            (features[-1]["zscore"] + features[-1]["ev_zscore"]) / 2.0, 6
        )
    return features


def _event_times(samples: Iterable[Mapping[str, Any]]) -> dict[str, datetime]:
    times: dict[str, datetime] = {}
    for row in samples or []:
        if not isinstance(row, Mapping):
            continue
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if not event_id or moment is None:
            continue
        current = times.get(event_id)
        if current is None or moment < current:
            times[event_id] = moment
    return times


def event_level_split(
    samples: Iterable[Mapping[str, Any]],
    *,
    embargo_days: int = EMBARGO_DAYS,
    train_ratio: float = 0.70,
    valid_ratio: float = 0.15,
) -> dict:
    """按事件时间切分 70/15/15，并在边界剔除 embargo 窗口内的事件。"""
    rows = [row for row in samples or [] if isinstance(row, Mapping)]
    times = _event_times(rows)
    ordered = sorted(times, key=lambda event_id: (times[event_id], event_id))
    total = len(ordered)
    gap = timedelta(days=max(0, int(embargo_days)))

    train_end = int(total * train_ratio)
    valid_end = train_end + int(total * valid_ratio)

    train_ids = ordered[:train_end]
    valid_start = train_end
    if train_ids:
        cutoff = times[train_ids[-1]] + gap
        while valid_start < valid_end and times[ordered[valid_start]] < cutoff:
            valid_start += 1
    valid_ids = ordered[valid_start:valid_end]

    test_start = valid_end
    if valid_ids:
        cutoff = times[valid_ids[-1]] + gap
        while test_start < total and times[ordered[test_start]] < cutoff:
            test_start += 1
    test_ids = ordered[test_start:]

    def _rows(ids: list[str]) -> list[dict]:
        chosen = set(ids)
        return [row for row in rows if str(row.get("event_id") or "") in chosen]

    return {
        "train": _rows(train_ids),
        "valid": _rows(valid_ids),
        "test": _rows(test_ids),
        "train_last_ts": times[train_ids[-1]] if train_ids else None,
        "valid_first_ts": times[valid_ids[0]] if valid_ids else None,
        "valid_last_ts": times[valid_ids[-1]] if valid_ids else None,
        "test_first_ts": times[test_ids[0]] if test_ids else None,
    }


LABEL_HORIZON = "24h"
_LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_24h", "forward_return"),
    "4h": ("forward_return_4h",),
}
# P0：以超额收益为训练目标，剥离样本期单边行情漂移（见 DIAGNOSIS-29-M1 诊断 §4）
_EXCESS_LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_excess_24h",),
    "4h": ("forward_return_excess_4h",),
}


_EXCESS_CONFIRM_LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_excess_confirm_24h",),
    "4h": ("forward_return_excess_confirm_4h",),
}
_LABEL_TABLES: dict[str, dict[str, tuple[str, ...]]] = {
    "raw": _LABEL_KEYS,
    "excess": _EXCESS_LABEL_KEYS,
    # 决策时点 = entry bar 收盘（G1 契约）时用；标签与即时冲击特征不重叠。
    "excess_confirm": _EXCESS_CONFIRM_LABEL_KEYS,
}


def _label_keys(horizon: str = LABEL_HORIZON, label_mode: str = "raw") -> tuple[str, ...]:
    table = _LABEL_TABLES.get(str(label_mode)) or _LABEL_KEYS
    return table.get(horizon, table[LABEL_HORIZON])


def _forward(
    row: Mapping[str, Any], horizon: str = LABEL_HORIZON, label_mode: str = "raw"
) -> float:
    """按标签周期取前瞻收益；缺失回退旧字段（仅 24h）。"""
    for key in _label_keys(horizon, label_mode):
        value = row.get(key)
        if value is not None:
            return _to_float(value)
    return 0.0


def _labels(
    rows: Iterable[Mapping[str, Any]], horizon: str = LABEL_HORIZON, label_mode: str = "raw"
) -> list[int]:
    return [1 if _forward(row, horizon, label_mode) > 0 else 0 for row in rows]


def meta_label_for(row: Mapping[str, Any], horizon: str = LABEL_HORIZON) -> int:
    """两段式元标记：主信号出手是否**扣成本后净赚**。

    主信号方向 = ``sign(matrix_score)``（值域 -1..1，>=0 记 +1）；成本逐行取
    ``close_cost``（比例）。标签不是行内既有字段，必须派生，派生口径写 manifest。
    """
    direction = 1.0 if _to_float(row.get("matrix_score")) >= 0.0 else -1.0
    net = direction * _forward(row, horizon, "raw") - _to_float(row.get("close_cost"))
    return 1 if net > 0 else 0


def _derive_labels(
    rows: Iterable[Mapping[str, Any]], horizon: str = LABEL_HORIZON, label_mode: str = "raw"
) -> list[int]:
    """标签入口：``meta`` 走成本感知派生，其余沿用行内前瞻收益符号。"""
    if label_mode == "meta":
        return [meta_label_for(row, horizon) for row in rows]
    return _labels(rows, horizon, label_mode)


def _percentile(values: Sequence[float], quantile: float) -> float:
    """最近秩分位（无需 numpy，够用且可复算）。"""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int(round(quantile * (len(ordered) - 1)))))
    return float(ordered[index])


def _matrix(features: list[dict[str, float]]) -> list[list[float]]:
    return [[row[name] for name in FEATURE_NAMES] for row in features]


def _brier(probabilities: Iterable[float], labels: Iterable[int]) -> float:
    pairs = list(zip(probabilities, labels, strict=False))
    if not pairs:
        return 0.0
    return float(sum((probability - label) ** 2 for probability, label in pairs) / len(pairs))


def _balanced_weights(labels: Iterable[int]) -> tuple[list[float], dict[str, float]]:
    """按类别频率做样本权重平衡（近似 ``class_weight='balanced'``）。

    修正「恒涨偏置」：上涨样本占 55% 时，若不加权，模型倾向恒输出 up 也能拿到
    55% 命中率；加权后两类对损失贡献相等，方向 edge 才可被识别。
    """
    values = [1 if int(label) else 0 for label in labels]
    if not values:
        return [], {"down": 1.0, "up": 1.0}
    total = float(len(values))
    up = float(sum(values))
    down = total - up
    weight_up = total / (2.0 * up) if up > 0 else 1.0
    weight_down = total / (2.0 * down) if down > 0 else 1.0
    weights = [weight_up if label == 1 else weight_down for label in values]
    return weights, {"down": round(weight_down, 6), "up": round(weight_up, 6)}


def _balanced_accuracy(
    probabilities: Sequence[float], labels: Sequence[int], threshold: float
) -> float:
    tp = tn = fp = fn = 0
    for probability, label in zip(probabilities, labels, strict=False):
        predicted_up = probability >= threshold
        if predicted_up and label == 1:
            tp += 1
        elif predicted_up and label == 0:
            fp += 1
        elif not predicted_up and label == 1:
            fn += 1
        else:
            tn += 1
    tpr = tp / (tp + fn) if (tp + fn) else 0.0
    tnr = tn / (tn + fp) if (tn + fp) else 0.0
    return 0.5 * (tpr + tnr)


def _best_threshold(
    probabilities: Sequence[float],
    labels: Sequence[int],
    *,
    lo: float = 0.20,
    hi: float = 0.80,
    step: float = 0.01,
) -> float:
    """在验证集上按平衡准确率选阈值；并列取更接近 0.5 者（稳健）。"""
    pairs = list(zip(probabilities, labels, strict=False))
    if not pairs:
        return 0.5
    best = 0.5
    best_score = -1.0
    steps = int(round((hi - lo) / step))
    for index in range(steps + 1):
        threshold = lo + index * step
        score = _balanced_accuracy(probabilities, labels, threshold)
        if score > best_score + 1e-12 or (
            abs(score - best_score) <= 1e-12 and abs(threshold - 0.5) < abs(best - 0.5)
        ):
            best_score = score
            best = threshold
    return round(best, 4)


def _hash(payload: Mapping[str, Any]) -> str:
    blob = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _write_manifest(model_dir: Path | None, manifest: Mapping[str, Any]) -> None:
    if model_dir is None:
        return
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model_manifest.json").write_text(
        json.dumps(dict(manifest), ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _write_json(target: Path, payload: Any) -> None:
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _calibrator_payload(calibrator: Any) -> dict[str, Any]:
    """校准器参数，供推理期无 sklearn/numpy 复现。

    支持 isotonic（阈值表）/ platt（系数）/ shrink（阈值表+基准率+权重）/ none。
    """
    if isinstance(calibrator, _PlattCalibrator):
        return {
            "type": "platt",
            "coef": calibrator.coef,
            "intercept": calibrator.intercept,
        }
    if isinstance(calibrator, _ShrinkCalibrator):
        inner = _calibrator_payload(calibrator._inner)
        inner.update({"type": "shrink", "base": calibrator.base, "weight": calibrator.weight})
        return inner
    if isinstance(calibrator, _IdentityCalibrator):
        return {"type": "none"}
    return {
        "type": "isotonic",
        "x_thresholds": [float(v) for v in getattr(calibrator, "X_thresholds_", ())],
        "y_thresholds": [float(v) for v in getattr(calibrator, "y_thresholds_", ())],
    }


def _load_calibrator(payload: Mapping[str, Any]) -> Any:
    """按 payload 的 type 重建校准器；参数不完整时返回 None（调用方用 raw）。"""
    kind = str(payload.get("type") or "isotonic")
    if kind == "platt":
        if "coef" not in payload or "intercept" not in payload:
            return None
        return _PlattCalibrator(float(payload["coef"]), float(payload["intercept"]))
    if kind == "none":
        return _IdentityCalibrator()
    xs = payload.get("x_thresholds") or []
    ys = payload.get("y_thresholds") or []
    if not xs or len(xs) != len(ys):
        return None
    inner = IsotonicCalibrator(xs, ys)
    if kind == "shrink":
        return _ShrinkCalibrator(
            inner, float(payload.get("base") or 0.5), float(payload.get("weight") or 0.7)
        )
    return inner


class IsotonicCalibrator:
    """等渗校准的分段线性插值（推理期不依赖 sklearn/numpy）。"""

    __slots__ = ("_x", "_y")

    def __init__(self, x: Iterable[float], y: Iterable[float]) -> None:
        self._x = [float(v) for v in x or ()]
        self._y = [float(v) for v in y or ()]

    def predict(self, values: Iterable[float]) -> list[float]:
        return [self._interp(float(v)) for v in values or ()]

    def _interp(self, value: float) -> float:
        x, y = self._x, self._y
        if not x or len(x) != len(y):
            return value
        if value <= x[0]:
            return y[0]
        if value >= x[-1]:
            return y[-1]
        right = bisect.bisect_right(x, value)
        left = max(0, right - 1)
        span = x[right] - x[left]
        if span <= 0:
            return y[right]
        ratio = (value - x[left]) / span
        return y[left] + ratio * (y[right] - y[left])


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


# 校准器可选类型。默认 isotonic 保持既有行为；platt（2 参数）与 shrink（向基准率
# 收缩）用于小样本下抑制等渗的阶梯过拟合（见 DIAGNOSIS-29-M1 §3.4、§6）。
CALIBRATOR_KINDS: tuple[str, ...] = ("isotonic", "platt", "shrink", "none")


class _PlattCalibrator:
    """Platt scaling：对 raw 概率做 1 维逻辑回归，推理期零依赖。"""

    __slots__ = ("coef", "intercept")

    def __init__(self, coef: float, intercept: float) -> None:
        self.coef = float(coef)
        self.intercept = float(intercept)

    def predict(self, values: Iterable[float]) -> list[float]:
        out: list[float] = []
        for value in values if values is not None else ():
            z = self.coef * float(value) + self.intercept
            z = max(-30.0, min(30.0, z))
            out.append(1.0 / (1.0 + math.exp(-z)))
        return out


class _ShrinkCalibrator:
    """向验证集基准率收缩：p = w*isotonic + (1-w)*base，降低极端概率的过拟合。"""

    __slots__ = ("_inner", "base", "weight")

    def __init__(self, inner: Any, base: float, weight: float = 0.7) -> None:
        self._inner = inner
        self.base = float(base)
        self.weight = float(weight)

    def predict(self, values: Iterable[float]) -> list[float]:
        vals = list(values if values is not None else ())
        raw = self._inner.predict(vals)
        w = self.weight
        return [w * float(v) + (1.0 - w) * self.base for v in raw]


class _IdentityCalibrator:
    """不校准：直接返回 raw（对照基线）。"""

    __slots__ = ()

    def predict(self, values: Iterable[float]) -> list[float]:
        return [float(v) for v in (values if values is not None else ())]


def _fit_calibrator(
    raw_valid: Iterable[float],
    y_valid: Iterable[int],
    kind: str = "isotonic",
    *,
    shrink_weight: float = 0.7,
) -> Any:
    """在验证集上拟合校准器；样本单一类别时回退恒等（不臆造校准）。"""
    labels = [int(v) for v in (y_valid if y_valid is not None else [])]
    scores = [float(v) for v in (raw_valid if raw_valid is not None else [])]
    if str(kind) == "none" or len(set(labels)) < 2 or not scores:
        return _IdentityCalibrator()
    if str(kind) == "platt":
        from sklearn.linear_model import LogisticRegression  # noqa: PLC0415

        model = LogisticRegression(C=1.0, max_iter=1000)
        model.fit([[value] for value in scores], labels)
        return _PlattCalibrator(float(model.coef_[0][0]), float(model.intercept_[0]))
    from sklearn.isotonic import IsotonicRegression  # noqa: PLC0415

    iso = IsotonicRegression(out_of_bounds="clip").fit(scores, labels)
    if str(kind) == "shrink":
        base = float(sum(labels) / len(labels))
        return _ShrinkCalibrator(iso, base, shrink_weight)
    return iso


def load_m1(model_dir: str | Path | None = None) -> dict | None:
    """加载训练产物（booster + manifest + vocab + 校准器）。

    产物缺失/损坏/LightGBM 不可用 → ``None``（调用方 FAIL-OPEN，回退 M0）。
    缺 vocab 或校准器时仍可加载，由调用方按「未校准 raw 概率」处理。
    """
    target = Path(model_dir) if model_dir else Path(__file__).resolve().parents[1] / "models"
    booster_path = target / "event_model_v1.txt"
    manifest_path = target / "model_manifest.json"
    if not booster_path.is_file() or not manifest_path.is_file():
        return None
    try:
        import lightgbm as lgb  # noqa: PLC0415 — 仅推理路径需要
    except ImportError:
        return None
    try:
        booster = lgb.Booster(model_file=str(booster_path))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — 损坏产物一律回退
        return None

    vocab: dict[str, dict[str, int]] | None = None
    vocab_path = target / VOCAB_FILE
    if vocab_path.is_file():
        try:
            raw = json.loads(vocab_path.read_text(encoding="utf-8"))
        except ValueError:
            raw = None
        if isinstance(raw, dict):
            vocab = raw

    calibrator: Any = None
    calibrator_path = target / CALIBRATOR_FILE
    if calibrator_path.is_file():
        try:
            payload = json.loads(calibrator_path.read_text(encoding="utf-8"))
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            calibrator = _load_calibrator(payload)

    return {
        "model_dir": str(target),
        "booster": booster,
        "calibrator": calibrator,
        "vocab": vocab,
        "manifest": manifest if isinstance(manifest, dict) else {},
    }


def _model_feature_names(result: Mapping[str, Any]) -> list[str]:
    """按 manifest 声明的列顺序取特征，保证新旧模型与当前特征表对齐。"""
    manifest = result.get("manifest") or {}
    names = manifest.get("feature_names")
    if isinstance(names, (list, tuple)) and names:
        declared = [str(name) for name in names]
        if all(name in FEATURE_NAMES for name in declared):
            return declared
    return list(FEATURE_NAMES)


def predict_matrix(result: Mapping[str, Any], rows: Iterable[Mapping[str, float]]) -> list[float]:
    """对已构造的特征行推理（有校准器则校准，否则用 raw）。"""
    features = list(rows or ())
    booster = result.get("booster")
    if booster is None:
        return [0.5 for _ in features]
    if not features:
        return []
    columns = _model_feature_names(result)
    matrix = [[_to_float(row.get(name)) for name in columns] for row in features]
    raw = [float(value) for value in booster.predict(matrix)]
    calibrator = result.get("calibrator")
    if calibrator is None:
        return [_clamp01(value) for value in raw]
    return [_clamp01(value) for value in calibrator.predict(raw)]


def _gate_manifest(*, reason: str, n_events: int, n_samples: int, trained: bool = False) -> dict:
    manifest = {
        "version": 1,
        "trained": trained,
        "reason": reason,
        "n_events": n_events,
        "n_samples": n_samples,
        "feature_names": list(FEATURE_NAMES),
        "categorical_features": list(CATEGORICAL_FEATURES),
        "gate": {
            "min_events": MIN_EVENTS,
            "embargo_days": EMBARGO_DAYS,
            "shadow_brier_gain": SHADOW_BRIER_GAIN,
            "decision_threshold": 0.5,
            "shadow_allowed": False,
            "live_allowed": False,
        },
    }
    manifest["manifest_hash"] = _hash(dict(manifest))
    return manifest


def train_m1(
    samples: Iterable[Mapping[str, Any]],
    *,
    model_dir: str | Path | None = None,
    min_events: int = MIN_EVENTS,
    embargo_days: int = EMBARGO_DAYS,
    label_horizon: str = LABEL_HORIZON,
    label_mode: str = "raw",
    calibrator_kind: str = "isotonic",
    calibrator_shrink: float = 0.7,
    sample_weight_key: str | None = None,
    return_predictions: bool = False,
) -> dict:
    """训练入口；样本不足直接拒绝（不训练、不写模型）。

    ``label_mode``（默认 ``raw``，不改变现有行为）：``excess`` 改用
    ``forward_return_excess_{horizon}`` 作训练目标，剥离样本期行情漂移；
    ``meta`` 改用两段式元标记 ``1{sign(matrix_score)·forward_return − close_cost > 0}``，
    由 ``_derive_labels`` 现算，派生口径写入 manifest ``label_derivation``。

    ``sample_weight_key``（默认 None，不改变现有行为）：按样本行的该字段值
    （0..1）对平衡后的训练权重再缩放，用于事件作用域权重的**消融实验**；
    缺字段/非法值按 1.0 处理，不臆造、不丢弃样本。
    """
    label_keys = _label_keys(label_horizon, label_mode)
    rows = [
        row
        for row in samples or []
        if isinstance(row, Mapping) and any(row.get(key) is not None for key in label_keys)
    ]
    valid, reason = validate_samples(rows)
    if not valid:
        manifest = _gate_manifest(reason=reason, n_events=0, n_samples=len(rows))
        _write_manifest(Path(model_dir) if model_dir else None, manifest)
        return {"trained": False, "reason": reason, "manifest": manifest}

    times = _event_times(rows)
    n_events = len(times)
    if n_events < int(min_events):
        reason = f"insufficient_events:{n_events}<{int(min_events)}"
        manifest = _gate_manifest(reason=reason, n_events=n_events, n_samples=len(rows))
        _write_manifest(Path(model_dir) if model_dir else None, manifest)
        return {"trained": False, "reason": reason, "manifest": manifest}

    split = event_level_split(rows, embargo_days=embargo_days)
    if not split["train"] or not split["valid"] or not split["test"]:
        reason = "insufficient_split_after_embargo"
        manifest = _gate_manifest(reason=reason, n_events=n_events, n_samples=len(rows))
        _write_manifest(Path(model_dir) if model_dir else None, manifest)
        return {"trained": False, "reason": reason, "manifest": manifest}

    try:
        import lightgbm as lgb  # noqa: PLC0415 — 仅训练路径需要
        import numpy as np  # noqa: PLC0415
        from sklearn.isotonic import IsotonicRegression  # noqa: PLC0415,F401
    except ImportError:
        reason = "lightgbm_or_sklearn_unavailable"
        manifest = _gate_manifest(reason=reason, n_events=n_events, n_samples=len(rows))
        _write_manifest(Path(model_dir) if model_dir else None, manifest)
        return {"trained": False, "reason": reason, "manifest": manifest}

    vocab = _vocab_from(rows)
    x_train = np.asarray(_matrix(build_feature_rows(split["train"], vocab)), dtype=float)
    x_valid = np.asarray(_matrix(build_feature_rows(split["valid"], vocab)), dtype=float)
    x_test = np.asarray(_matrix(build_feature_rows(split["test"], vocab)), dtype=float)
    label_derivation: dict[str, Any] | None = None
    if label_mode == "mag":
        # 幅度标签：|24h 收益| 是否超过**训练集** p70。阈值只在 train 上估计，
        # 禁止用 valid/test 定阈值（泄漏）。不重跑 build_samples，口径等价且幂等。
        train_abs = [abs(_forward(row, label_horizon, "raw")) for row in split["train"]]
        abs_threshold = _percentile(train_abs, 0.70)
        y_train = np.asarray([1 if value > abs_threshold else 0 for value in train_abs], dtype=int)
        y_valid = np.asarray(
            [
                1 if abs(_forward(row, label_horizon, "raw")) > abs_threshold else 0
                for row in split["valid"]
            ],
            dtype=int,
        )
        y_test = np.asarray(
            [
                1 if abs(_forward(row, label_horizon, "raw")) > abs_threshold else 0
                for row in split["test"]
            ],
            dtype=int,
        )
        label_derivation = {
            "mode": "mag",
            "target": f"|forward_return_{label_horizon}| > p70(train)",
            "threshold": round(abs_threshold, 8),
            "threshold_source": "train_split_p70",
        }
    else:
        y_train = np.asarray(_derive_labels(split["train"], label_horizon, label_mode), dtype=int)
        y_valid = np.asarray(_derive_labels(split["valid"], label_horizon, label_mode), dtype=int)
        y_test = np.asarray(_derive_labels(split["test"], label_horizon, label_mode), dtype=int)
        if label_mode == "meta":
            label_derivation = {
                "mode": "meta",
                "main_signal": "sign(matrix_score)",
                "cost_key": "close_cost",
                "formula": "1{sign(matrix_score)*forward_return - close_cost > 0}",
            }

    categorical_index = [FEATURE_NAMES.index(name) for name in CATEGORICAL_FEATURES]
    weights_train, class_weight = _balanced_weights(y_train)
    weight_meta: dict[str, Any] | None = None
    if sample_weight_key:
        adjusted: list[float] = []
        zero_count = 0
        for row, base_weight in zip(split["train"], weights_train, strict=False):
            raw = row.get(sample_weight_key)
            try:
                factor = 1.0 if raw is None else max(0.0, min(1.0, float(raw)))
            except (TypeError, ValueError):
                factor = 1.0
            if factor <= 0.0:
                zero_count += 1
            adjusted.append(float(base_weight) * factor)
        weights_train = adjusted
        weight_meta = {
            "key": sample_weight_key,
            "n_zero_weight": zero_count,
            "missing_or_invalid_policy": "factor=1.0",
        }
    params = {
        "objective": "binary",
        "learning_rate": 0.1,
        "num_leaves": 7,
        "min_data_in_leaf": 10,
        "feature_fraction": 0.9,
        "verbose": -1,
        "seed": 42,
        "num_threads": 2,
    }
    booster = lgb.train(
        params,
        lgb.Dataset(
            x_train,
            label=y_train,
            weight=np.asarray(weights_train, dtype=float),
            categorical_feature=categorical_index,
        ),
        num_boost_round=30,
    )

    raw_valid = list(booster.predict(x_valid))
    raw_test = list(booster.predict(x_test))
    calibrator = _fit_calibrator(
        raw_valid, y_valid, calibrator_kind, shrink_weight=calibrator_shrink
    )
    calibrated_valid = [float(max(0.0, min(1.0, value))) for value in calibrator.predict(raw_valid)]
    calibrated = [float(max(0.0, min(1.0, value))) for value in calibrator.predict(raw_test)]
    # 阈值在验证集上按平衡准确率选取，避免「恒涨」在 0.5 阈值下虚高命中率。
    decision_threshold = _best_threshold(calibrated_valid, y_valid)

    m0 = [(_to_float(row.get("matrix_score")) + 1.0) / 2.0 for row in split["test"]]
    brier_m0 = _brier(m0, y_test)
    brier_raw = _brier(raw_test, y_test)
    brier_cal = _brier(calibrated, y_test)
    improvement = float((brier_m0 - brier_cal) / brier_m0 if brier_m0 > 0 else 0.0)

    # 变体选择只在 valid 上做，test 仅用于一次性门禁，避免反复月度选择污染留出集。
    m0_valid = [(_to_float(row.get("matrix_score")) + 1.0) / 2.0 for row in split["valid"]]
    brier_valid_m0 = _brier(m0_valid, y_valid)
    brier_valid_raw = _brier(raw_valid, y_valid)
    brier_valid_cal = _brier(calibrated_valid, y_valid)
    base_rate_valid = float(sum(int(label) for label in y_valid) / len(y_valid))
    brier_valid_base = base_rate_valid * (1.0 - base_rate_valid)
    hit_rate_valid = float(
        sum(
            1
            for probability, label in zip(calibrated_valid, y_valid, strict=False)
            if (probability >= decision_threshold) == (label == 1)
        )
        / len(y_valid)
    )

    # 传统金融口径：仅赢过 M0 不够，还必须赢过「常数基准率」且有方向命中率，
    # 否则只是校准到样本偏置，没有可交易 edge。
    base_rate = float(sum(int(label) for label in y_test) / len(y_test))
    brier_base = base_rate * (1.0 - base_rate)
    edge_vs_base = float((brier_base - brier_cal) / brier_base if brier_base > 0 else 0.0)
    hit_rate = float(
        sum(
            1
            for probability, label in zip(calibrated, y_test, strict=False)
            if (probability >= decision_threshold) == (label == 1)
        )
        / len(y_test)
    )
    balanced_acc_test = _balanced_accuracy(calibrated, y_test, decision_threshold)
    shadow_allowed = bool(
        improvement >= SHADOW_BRIER_GAIN and brier_cal < brier_base and hit_rate > HIT_RATE_MIN
    )
    gate_note = "ok"
    if label_mode not in ("raw", "excess"):
        # 非方向语义标签（meta/mag）的 Brier/命中率与方向闸门不同源：幅度标签正例率
        # 仅 ~30%，improvement 是相对基准率被抬高出来的假象。必须硬性关掉 shadow，
        # 否则幅度模型会被下游误当方向信号使用。
        shadow_allowed = False
        gate_note = "label_semantics_not_direction"

    first_day = min(times.values()).date().isoformat()
    last_day = max(times.values()).date().isoformat()
    manifest = {
        "version": 1,
        "trained": True,
        "reason": "ok",
        "label_horizon": label_horizon,
        "label_mode": label_mode,
        "calibrator_kind": calibrator_kind,
        "n_events": n_events,
        "n_samples": len(rows),
        "feature_names": list(FEATURE_NAMES),
        "categorical_features": list(CATEGORICAL_FEATURES),
        "data_window": {
            "first_day": first_day,
            "last_day": last_day,
            "n_train": len(split["train"]),
            "n_valid": len(split["valid"]),
            "n_test": len(split["test"]),
        },
        "metrics": {
            "brier_m0": round(brier_m0, 6),
            "brier_m1_raw": round(brier_raw, 6),
            "brier_m1_cal": round(brier_cal, 6),
            "brier_base": round(brier_base, 6),
            "improvement": round(improvement, 6),
            "edge_vs_base": round(edge_vs_base, 6),
            "hit_rate": round(hit_rate, 6),
            "balanced_accuracy": round(balanced_acc_test, 6),
            "decision_threshold": decision_threshold,
        },
        "metrics_valid": {
            "brier_m0": round(brier_valid_m0, 6),
            "brier_m1_raw": round(brier_valid_raw, 6),
            "brier_m1_cal": round(brier_valid_cal, 6),
            "brier_base": round(brier_valid_base, 6),
            "hit_rate": round(hit_rate_valid, 6),
            "decision_threshold": decision_threshold,
        },
        "label_balance": {
            "train_up_rate": round(sum(int(label) for label in y_train) / len(y_train), 6),
            "valid_up_rate": round(sum(int(label) for label in y_valid) / len(y_valid), 6),
            "test_up_rate": round(base_rate, 6),
        },
        "class_weight": class_weight,
        "decision_threshold": decision_threshold,
        "threshold_policy": "balanced_accuracy_on_valid",
        "gate": {
            "min_events": int(min_events),
            "embargo_days": int(embargo_days),
            "shadow_brier_gain": SHADOW_BRIER_GAIN,
            "hit_rate_min": HIT_RATE_MIN,
            "require_base_rate_edge": True,
            "decision_threshold": decision_threshold,
            "shadow_allowed": shadow_allowed,
            "live_allowed": False,  # shadow 30 天后人工审核才可打开
            "note": gate_note,
        },
    }
    if weight_meta is not None:
        manifest["sample_weighting"] = weight_meta
    if label_derivation is not None:
        # 派生标签必须让下游知道它怎么来的（可复算/可审计）。
        manifest["label_derivation"] = {
            **label_derivation,
            "horizon": label_horizon,
            "train_positive_rate": round(sum(int(v) for v in y_train) / len(y_train), 6),
            "valid_positive_rate": round(sum(int(v) for v in y_valid) / len(y_valid), 6),
            "test_positive_rate": round(base_rate, 6),
        }
    manifest["manifest_hash"] = _hash(dict(manifest))

    target_dir = Path(model_dir) if model_dir else None
    if target_dir is not None:
        target_dir.mkdir(parents=True, exist_ok=True)
        booster.save_model(str(target_dir / "event_model_v1.txt"))
        _write_json(target_dir / VOCAB_FILE, vocab)
        _write_json(target_dir / CALIBRATOR_FILE, _calibrator_payload(calibrator))
    _write_manifest(target_dir, manifest)

    result = {
        "trained": True,
        "reason": "ok",
        "manifest": manifest,
        "booster": booster,
        "calibrator": calibrator,
        "vocab": vocab,
    }
    if return_predictions:
        # 逐行概率（与 event_level_split 同序）：供经济口径评估脚本复算净期望/覆盖率。
        result["predictions"] = {
            "valid": list(calibrated_valid),
            "test": list(calibrated),
            "labels_valid": [int(v) for v in y_valid],
            "labels_test": [int(v) for v in y_test],
        }
    return result


def predict_proba(result: Mapping[str, Any], samples: Iterable[Mapping[str, Any]]) -> list[float]:
    """用训练产物推理；模型缺失时返回中性 0.5（FAIL-OPEN）。"""
    features = build_feature_rows(samples, result.get("vocab"))
    return predict_matrix(result, features)
