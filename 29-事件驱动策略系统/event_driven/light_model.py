"""light_model — M1 轻量模型在线影子推理（SPEC-29 §5.7 / §10 P2-1 / P2-2）。

职责：
    * 懒加载 ``models*/event_model_v1.txt`` + manifest + vocab + 等渗校准器；
    * 把 NewsTrack 的目标桶转成与训练同口径的 33 维特征并给出 up 概率；
    * 结果只写审计（``components.m1``）：**不修改** VetoState 的方向/强度；
    * 模型缺失 / 依赖异常 / 特征缺失一律 FAIL-OPEN（``available=False``）。

在线特征口径（对齐 ``abc_sample_builder.build_samples``）：
    * ``matrix_score``：long=+0.5 / short=-0.5（训练用 ``raw_sign/2``）；
    * ``xs_dispersion``：本次受影响桶 ``mom20`` 的总体标准差；
    * 其余 18 维优先读低频预热的 ``runtime/m1_features.json`` 快照
      （``scripts/refresh_m1_features.py`` 产出：stat/编码/价格/54 证据）；
    * 快照缺失/过期/该桶未覆盖 → 回退价格现算：4 个价格特征 + asset_class_code，
      其余维度记 0 并计入 missing（``stat_*`` / ``ev_*`` 不在 tick 内调 54）。

缺失一律不臆造：``missing`` / ``coverage`` 明确写入审计，便于后续逐项补特征。
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from .abc_sample_builder import trailing_features
from .m1_model import FEATURE_NAMES, load_m1, predict_matrix
from .micro_features import MICRO_FEATURE_NAMES
from .micro_features import NEUTRAL_VALUES as MICRO_NEUTRAL_VALUES
from .veto_shadow import decide as decide_veto_shadow

__all__ = [
    "HORIZON_MODEL_DIRS",
    "M1ShadowModel",
    "make_default_provider",
    "SNAPSHOT_SCHEMA",
]

BASE_DIR = Path(__file__).resolve().parents[1]
HORIZON_MODEL_DIRS: dict[str, str] = {"24h": "models", "4h": "models_4h"}
PRICE_CACHE_TTL_S = 900.0

SNAPSHOT_SCHEMA = "m1_features.2"
# 快照由 systemd timer 每 15min 刷新；30min TTL 容忍一次漏跑，过期即回退价格现算。
SNAPSHOT_TTL_S = 1800.0
SNAPSHOT_MAX_SKEW_S = 300.0

PRICE_FEATURE_NAMES: tuple[str, ...] = ("vol20", "mom20", "ma_dist", "dd60")
DYNAMIC_FEATURES: tuple[str, ...] = ("matrix_score", "xs_dispersion")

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


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class M1ShadowModel:
    """M1 模型懒加载 + 在线特征构造 + 概率输出（只读，不改门禁）。"""

    def __init__(
        self,
        model_dir: str | Path | None = None,
        *,
        horizon: str = "24h",
        series_loader: SeriesLoader | None = None,
        snapshot_path: str | Path | None = None,
        snapshot_ttl_s: float = SNAPSHOT_TTL_S,
    ) -> None:
        self.horizon = str(horizon)
        self.model_dir = (
            Path(model_dir)
            if model_dir
            else BASE_DIR / HORIZON_MODEL_DIRS.get(self.horizon, "models")
        )
        self._series_loader = series_loader or _default_series_loader
        # 未显式指定时，快照与模型目录同级：<model_dir>/../runtime/m1_features*.json。
        # 生产 model_dir=BASE_DIR/models 恰好命中 BASE_DIR/runtime；测试用 tmp 目录天然隔离。
        if snapshot_path is None:
            suffix = "" if self.horizon == "24h" else f"_{self.horizon}"
            self.snapshot_path = self.model_dir.parent / "runtime" / f"m1_features{suffix}.json"
        else:
            self.snapshot_path = Path(snapshot_path)
        self.snapshot_ttl_s = float(snapshot_ttl_s)
        self._result: dict | None = None
        self._load_failed = False
        self._series: dict[str, list] | None = None
        self._missing_buckets: list[str] = []
        self._series_at = 0.0
        self._snapshot: dict | None = None
        self._snapshot_mtime: float | None = None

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

    def _snapshot_for(self, moment: datetime) -> dict | None:
        """读取并校验快照：schema/horizon 匹配且未超 TTL，否则 None（回退现算）。"""
        try:
            mtime = self.snapshot_path.stat().st_mtime
        except OSError:
            return None
        if self._snapshot is not None and self._snapshot_mtime == mtime:
            payload = self._snapshot
        else:
            try:
                payload = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            self._snapshot = payload if isinstance(payload, dict) else None
            self._snapshot_mtime = mtime
            payload = self._snapshot
        if not isinstance(payload, dict):
            return None
        if str(payload.get("schema") or "") != SNAPSHOT_SCHEMA:
            return None
        if str(payload.get("horizon") or self.horizon) != self.horizon:
            return None
        as_of = _parse_iso(payload.get("as_of"))
        if as_of is None:
            return None
        age = (moment - as_of).total_seconds()
        if age < -SNAPSHOT_MAX_SKEW_S or age > self.snapshot_ttl_s:
            return None
        return {"payload": payload, "age_s": age}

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
            payload["snapshot"] = {
                "used": False,
                "path": str(self.snapshot_path),
                "as_of": None,
                "age_s": None,
            }
            return payload

        snapshot = self._snapshot_for(moment)
        snap_payload = (snapshot or {}).get("payload") or {}
        snap_buckets = snap_payload.get("buckets") or {}
        snap_by_bucket = {
            bucket: snap_buckets.get(bucket)
            for bucket in buckets
            if isinstance(snap_buckets.get(bucket), Mapping)
            and isinstance(snap_buckets.get(bucket, {}).get("features"), Mapping)
        }

        vocab = result.get("vocab") or {}
        # 只有快照未覆盖的桶才取价现算（快照命中时 tick 内零价格/54 IO）。
        need_price = any(bucket not in snap_by_bucket for bucket in buckets)
        series = self._price_series(moment) if need_price else {}
        price_by_bucket = {
            bucket: (trailing_features(series.get(bucket) or [], moment) or {})
            for bucket in buckets
            if bucket not in snap_by_bucket
        }

        rows: list[dict[str, float]] = []
        provided_sets: dict[str, set[str]] = {}
        snapshot_used = False
        for bucket in buckets:
            target = targets[bucket]
            direction = _direction(target)
            strength = _strength(target)

            row = dict.fromkeys(FEATURE_NAMES, 0.0)
            # 微观特征缺失时用语义中性值（与训练侧缺省口径一致），避免 0 值偏置。
            for name in MICRO_FEATURE_NAMES:
                row[name] = float(MICRO_NEUTRAL_VALUES.get(name, 0.0))
            provided: set[str] = set()
            if direction == "long":
                row["matrix_score"] = round(0.5 * strength, 6)
                provided.add("matrix_score")
            elif direction == "short":
                row["matrix_score"] = round(-0.5 * strength, 6)
                provided.add("matrix_score")

            snap = snap_by_bucket.get(bucket)
            if snap is not None:
                snapshot_used = True
                features = snap.get("features") or {}
                for name in FEATURE_NAMES:
                    if name in DYNAMIC_FEATURES or name not in features:
                        continue
                    try:
                        row[name] = float(features[name] or 0.0)
                    except (TypeError, ValueError):
                        continue
                declared = snap.get("provided")
                if isinstance(declared, (list, tuple)):
                    provided.update(name for name in declared if name in FEATURE_NAMES)
                else:
                    provided.update(name for name in features if name in FEATURE_NAMES)
            else:
                price = price_by_bucket.get(bucket) or {}
                for name in PRICE_FEATURE_NAMES:
                    if name in price:
                        row[name] = float(price[name] or 0.0)
                        provided.add(name)
                code = (vocab.get("asset_class") or {}).get(bucket)
                if code is not None:
                    row["asset_class_code"] = float(code)
                    provided.add("asset_class_code")

            rows.append(row)
            provided_sets[bucket] = provided

        # xs_dispersion 依赖当次受影响桶集合：用各桶 mom20（快照或价格现算）现算。
        moms = [
            float(rows[index]["mom20"])
            for index, bucket in enumerate(buckets)
            if "mom20" in provided_sets[bucket]
        ]
        if len(moms) >= 2:
            dispersion = _population_std(moms)
            for row in rows:
                row["xs_dispersion"] = round(dispersion, 6)
            for bucket in buckets:
                provided_sets[bucket].add("xs_dispersion")

        scores = predict_matrix(result, rows)
        probabilities = {}
        for bucket, score in zip(buckets, scores, strict=False):
            provided = provided_sets[bucket]
            probabilities[bucket] = {
                "p_up": round(float(score), 6),
                "coverage": round(len(provided) / len(FEATURE_NAMES), 4),
                "missing": [name for name in FEATURE_NAMES if name not in provided],
            }
        payload["probabilities"] = probabilities
        payload["coverage"] = round(
            sum(len(provided_sets[bucket]) for bucket in buckets)
            / (len(FEATURE_NAMES) * len(buckets)),
            4,
        )
        # 影子 veto 意图：只记录规则/模型各自会拦/会平哪一侧，供事后对照，不改真实状态。
        payload["shadow_veto"] = {
            bucket: decide_veto_shadow(
                bucket,
                rule_direction=_direction(targets[bucket]),
                rule_strength=_strength(targets[bucket]),
                p_up=float(score),
            )
            for bucket, score in zip(buckets, scores, strict=False)
        }
        payload["snapshot"] = {
            "used": snapshot_used,
            "path": str(self.snapshot_path),
            "as_of": snap_payload.get("as_of") if snapshot else None,
            "age_s": round(float((snapshot or {}).get("age_s") or 0.0), 1) if snapshot else None,
        }
        return payload


def make_default_provider(
    model_dir: str | Path | None = None,
    *,
    horizon: str = "24h",
    snapshot_path: str | Path | None = None,
) -> Callable[[Any, datetime], dict]:
    """构造 EventGateRunner 的 ``m1_provider(track, moment)``。"""
    model = M1ShadowModel(model_dir, horizon=horizon, snapshot_path=snapshot_path)

    def provider(track: Any, moment: datetime) -> dict:
        targets = getattr(track, "targets", None) or {}
        result = model.predict(targets, now=moment)
        result["degraded"] = not bool(result.get("available"))
        return result

    return provider
