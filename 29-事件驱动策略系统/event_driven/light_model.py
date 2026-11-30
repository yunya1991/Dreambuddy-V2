"""light_model — M1 轻量模型在线影子推理（SPEC-29 §5.7 / §10 P2-1 / P2-2）。

职责：
    * 懒加载 ``models*/event_model_v1.txt`` + manifest + vocab + 等渗校准器；
    * 把 NewsTrack 的目标桶转成与训练同口径的 20 维特征并给出 up 概率；
    * 结果只写审计（``components.m1``）：**不修改** VetoState 的方向/强度；
    * 模型缺失 / 依赖异常 / 特征缺失一律 FAIL-OPEN（``available=False``）。

在线特征口径（对齐 ``abc_sample_builder.build_samples``）：
    * ``matrix_score``：long=+0.5 / short=-0.5（训练用 ``raw_sign/2``）；
    * ``stat_*`` / ``zscore``：在线无历史同类 CAR 维护 → 记 0 并计入缺失；
    * ``event_type_code`` / ``sub_type_code``：NewsTrack 无此字段 → 记 0；
    * ``vol20`` / ``mom20`` / ``ma_dist`` / ``dd60``：价格序列尾部窗口；
    * ``xs_dispersion``：本次受影响桶 ``mom20`` 的总体标准差；
    * ``ev_*``：54 证据包未在线注入 → 记 0 并计入缺失。

缺失一律不臆造：``missing`` / ``coverage`` 明确写入审计，便于后续逐项补特征。
"""

from __future__ import annotations

import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from .abc_sample_builder import trailing_features
from .m1_model import FEATURE_NAMES, load_m1, predict_matrix

__all__ = ["HORIZON_MODEL_DIRS", "M1ShadowModel", "make_default_provider"]

BASE_DIR = Path(__file__).resolve().parents[1]
HORIZON_MODEL_DIRS: dict[str, str] = {"24h": "models", "4h": "models_4h"}
PRICE_CACHE_TTL_S = 900.0

PRICE_FEATURE_NAMES: tuple[str, ...] = ("vol20", "mom20", "ma_dist", "dd60")

SeriesLoader = Callable[[], tuple[dict[str, list], list[str]]]


def _default_series_loader() -> tuple[dict[str, list], list[str]]:
    """复用影子回放的价格加载（klines 优先，19 DB 兜底）。"""
    scripts_dir = BASE_DIR / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import shadow_replay  # noqa: PLC0415 — 仅在线取价时导入

    return shadow_replay.load_price_series()


def _direction(target: Any) -> str:
    if isinstance(target, Mapping):
        return str(target.get("direction") or "")
    return str(getattr(target, "direction", "") or "")


def _strength(target: Any) -> float:
    raw = (
        target.get("strength") if isinstance(target, Mapping) else getattr(target, "strength", 0.0)
    )
    try:
        return max(0.0, min(1.0, float(raw or 0.0)))
    except (TypeError, ValueError):
        return 0.0


def _population_std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))


class M1ShadowModel:
    """M1 模型懒加载 + 在线特征构造 + 概率输出（只读，不改门禁）。"""

    def __init__(
        self,
        model_dir: str | Path | None = None,
        *,
        horizon: str = "24h",
        series_loader: SeriesLoader | None = None,
    ) -> None:
        self.horizon = str(horizon)
        self.model_dir = (
            Path(model_dir)
            if model_dir
            else BASE_DIR / HORIZON_MODEL_DIRS.get(self.horizon, "models")
        )
        self._series_loader = series_loader or _default_series_loader
        self._result: dict | None = None
        self._load_failed = False
        self._series: dict[str, list] | None = None
        self._missing_buckets: list[str] = []
        self._series_at = 0.0

    # ---------------------------------------------------------- 加载

    def _model(self) -> dict | None:
        if self._result is not None:
            return self._result
        if self._load_failed:
            return None
        result = load_m1(self.model_dir)
        if result is None:
            self._load_failed = True
            return None
        self._result = result
        return result

    def _price_series(self, moment: datetime) -> dict[str, list]:
        stamp = moment.timestamp()
        if self._series is not None and stamp - self._series_at < PRICE_CACHE_TTL_S:
            return self._series
        try:
            series, missing = self._series_loader()
        except Exception:  # noqa: BLE001 — 取价失败不得阻断门禁
            series, missing = {}, []
        self._series = dict(series or {})
        self._missing_buckets = [str(item) for item in (missing or [])]
        self._series_at = stamp
        return self._series

    # ---------------------------------------------------------- 推理

    def predict(self, targets: Mapping[str, Any], *, now: datetime | None = None) -> dict:
        """目标桶 → up 概率；任何不可用均返回 ``available=False``（FAIL-OPEN）。"""
        moment = now or datetime.now(timezone.utc)
        payload: dict[str, Any] = {
            "available": False,
            "reason": "model_unavailable",
            "model_dir": str(self.model_dir),
            "label_horizon": self.horizon,
        }
        result = self._model()
        if result is None:
            return payload

        manifest = result.get("manifest") or {}
        gate = manifest.get("gate") or {}
        payload.update(
            {
                "available": True,
                "reason": "ok",
                "manifest_hash": manifest.get("manifest_hash"),
                "shadow_allowed": bool(gate.get("shadow_allowed")),
                "live_allowed": bool(gate.get("live_allowed")),
                "calibrated": result.get("calibrator") is not None,
                "as_of": moment.isoformat(),
                "missing_price_buckets": list(self._missing_buckets),
            }
        )

        buckets = [str(bucket) for bucket in (targets or {})]
        if not buckets:
            payload["probabilities"] = {}
            return payload

        series = self._price_series(moment)
        price_by_bucket = {
            bucket: (trailing_features(series.get(bucket) or [], moment) or {})
            for bucket in buckets
        }
        moms = [
            float(price["mom20"])
            for price in price_by_bucket.values()
            if price.get("mom20") is not None
        ]
        dispersion = _population_std(moms)
        vocab = result.get("vocab") or {}

        rows: list[dict[str, float]] = []
        provided_by_bucket: dict[str, int] = {}
        missing_by_bucket: dict[str, list[str]] = {}
        for bucket in buckets:
            target = targets[bucket]
            direction = _direction(target)
            strength = _strength(target)
            price = price_by_bucket[bucket]

            row = dict.fromkeys(FEATURE_NAMES, 0.0)
            provided: set[str] = set()
            if direction == "long":
                row["matrix_score"] = round(0.5 * strength, 6)
                provided.add("matrix_score")
            elif direction == "short":
                row["matrix_score"] = round(-0.5 * strength, 6)
                provided.add("matrix_score")
            for name in PRICE_FEATURE_NAMES:
                if name in price:
                    row[name] = float(price[name] or 0.0)
                    provided.add(name)
            if len(moms) >= 2:
                row["xs_dispersion"] = round(dispersion, 6)
                provided.add("xs_dispersion")
            code = (vocab.get("asset_class") or {}).get(bucket)
            if code is not None:
                row["asset_class_code"] = float(code)
                provided.add("asset_class_code")

            rows.append(row)
            provided_by_bucket[bucket] = len(provided)
            missing_by_bucket[bucket] = [name for name in FEATURE_NAMES if name not in provided]

        scores = predict_matrix(result, rows)
        probabilities = {
            bucket: {
                "p_up": round(float(score), 6),
                "coverage": round(provided_by_bucket[bucket] / len(FEATURE_NAMES), 4),
                "missing": missing_by_bucket[bucket],
            }
            for bucket, score in zip(buckets, scores, strict=False)
        }
        payload["probabilities"] = probabilities
        payload["coverage"] = round(
            sum(provided_by_bucket.values()) / (len(FEATURE_NAMES) * len(buckets)), 4
        )
        return payload


def make_default_provider(
    model_dir: str | Path | None = None, *, horizon: str = "24h"
) -> Callable[[Any, datetime], dict]:
    """构造 EventGateRunner 的 ``m1_provider(track, moment)``。"""
    model = M1ShadowModel(model_dir, horizon=horizon)

    def provider(track: Any, moment: datetime) -> dict:
        targets = getattr(track, "targets", None) or {}
        result = model.predict(targets, now=moment)
        result["degraded"] = not bool(result.get("available"))
        return result

    return provider
