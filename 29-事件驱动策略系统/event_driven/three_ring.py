"""three_ring — 三环训练编排入口与 R1 OOF 概率生成（SPEC-29 §2.3 / §3.1，PLAN T3 / T6）。

本模块覆盖 R1 与 R3 的训练编排，R2 方向环（语义解析侧）不在范围内：

1. ``r1_oof``：事件级 **purged K-fold**，为每个事件产出「由没见过该事件的模型给出」的
   幅度概率（out-of-fold）。这是 R3 串接 R1 的唯一合法通道——用 holdout/test 自身训练
   出的概率属于泄漏（SPEC §2.3）。
2. 模块入口：``python3 -m event_driven.three_ring --rings R1 ...``，落
   ``runtime/runs/r1_<run_id>.json``（``ring_output.v1``）与
   ``ml_data/aux_p_mag_oof_<run_id>.jsonl``（每行 ``{event_id, p_mag_oof, label}``）。
3. ``materialize_supports``（PLAN T4）：逐样本按 ``(bucket, as_of=事件 ts)`` 调一次
   ``aux_context``，把四维 support 物化为 ``ml_data/aux_supports_<tag>.jsonl``
   （独立新文件，不覆盖既有样本）；缺失维一律 ``support=0.5`` **且** ``mask_*=1``。
4. ``run_ablation``（PLAN T5）：R3 双头（``head_mag`` / ``head_dir``）在 A0–A4 × 4 窗上
   的消融，只产**判定标记**（``verdict_flags``），不自评通过、不写任何 ``gate=true``；
   CLI 为 ``python3 -m event_driven.three_ring --ablation A0,...,A4 --windows 4``。

硬口径（不满足即降级，**禁止**用默认值填充）：
    * 折间隔离带：holdout 前后 ``embargo_days`` 天内的事件从**训练集**剔除（不是从
      holdout 剔除）；训练集中任一事件与 holdout 时间区间的最小距离 ≥ ``embargo_days``；
    * 每折训练直接复用 ``m1_model.train_m1``（同算法、同特征、同 mag 标签派生），再用
      ``m1_model.predict_proba`` 预测 holdout——本轮不新造训练算法，也不改 m1_model；
    * 某折训练失败（样本不足/依赖缺失/异常）→ 该折事件计入 ``dropped`` 并写
      ``degraded``，既不出现在 ``p_mag_oof`` 也不出现在 ``label_by_event``；
    * 同一事件多行（多标的）→ 该事件的 OOF 概率取各行概率均值，标签取各行
      ``|forward_return|`` 均值与该折阈值比较；聚合口径写进 ``ring_output.split``。

用途边界（与 R1 既有护栏同构）：产出的是「这次事件后续 24h 会不会出现大波动」的
概率，**不是**方向、**不是**出手信号，故 ``gate.shadow_allowed/live_allowed`` 恒 false。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .aux_context import AUX_DIMS, aux_context

# 校准器/分位/权重平衡一律复用 m1_model 的现实现（SPEC §8：不新增第二套校准器与指标），
# 故这里按名引用其私有实现，避免三环之间出现两套口径。
from .m1_model import (  # noqa: PLC2701
    CATEGORICAL_FEATURES,
    EMBARGO_DAYS,
    FEATURE_NAMES,
    MIN_EVENTS,
    _balanced_weights,
    _fit_calibrator,
    _label_keys,
    _percentile,
    _vocab_from,
    build_feature_rows,
    event_level_split,
    predict_proba,
    train_m1,
    validate_samples,
)

__all__ = [
    "ABLATION_GROUPS",
    "DEFAULT_OUT_DIR",
    "DEFAULT_SAMPLES",
    "LABEL_HORIZON",
    "R1_REQUIRES_CONTEXT",
    "SUPPORT_DIM_FIELDS",
    "SUPPORTED_RINGS",
    "build_ring_output",
    "main",
    "materialize_supports",
    "r1_oof",
    "run_ablation",
]

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_structured_v2.jsonl"
DEFAULT_OUT_DIR = BASE_DIR / "runtime" / "runs"
ML_DATA_DIR = BASE_DIR / "ml_data"

LABEL_HORIZON = "24h"
SCHEMA = "ring_output.v1"
DOMAIN = "29"
SUPPORTED_RINGS: tuple[str, ...] = ("R1",)
R1_REQUIRES_CONTEXT: tuple[str, ...] = ("event_features",)
GATE_NOTE = "label_semantics_not_direction"

_LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_24h", "forward_return"),
    "4h": ("forward_return_4h",),
}

# 折训练器协议：给定训练事件行与 holdout 行，返回
# ``{"proba": [与 holdout_rows 对齐的概率] | None, "threshold": float | None,
#    "reason": str}``。默认实现复用 m1_model；测试可注入假训练器。
FoldTrainer = Callable[..., Mapping[str, Any]]


def _parse_ts(value: Any) -> datetime | None:
    """解析事件时间戳（与 m1_model 同口径），失败返回 None。"""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _to_float(value: Any) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _forward(row: Mapping[str, Any], horizon: str) -> float | None:
    """取前瞻收益；缺字段返回 None（由调用方计入 degraded，不臆造 0.0）。"""
    for key in _LABEL_KEYS.get(horizon, _LABEL_KEYS[LABEL_HORIZON]):
        value = row.get(key)
        if value is not None:
            return _to_float(value)
    return None


def _event_times(rows: Iterable[Mapping[str, Any]]) -> dict[str, datetime]:
    """事件 → 最早时间戳（事件级切分必须按事件时间，不按行时间）。"""
    times: dict[str, datetime] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if not event_id or moment is None:
            continue
        current = times.get(event_id)
        if current is None or moment < current:
            times[event_id] = moment
    return times


def _split_bounds(n_events: int, n_folds: int) -> list[int]:
    """把时间有序的事件等分成 K 折，返回 K+1 个边界（尽量均分，余数给前几折）。"""
    base, remainder = divmod(n_events, n_folds)
    bounds = [0]
    for index in range(n_folds):
        bounds.append(bounds[-1] + base + (1 if index < remainder else 0))
    return bounds


def _m1_fold_trainer(
    train_rows: Sequence[Mapping[str, Any]],
    holdout_rows: Sequence[Mapping[str, Any]],
    *,
    label_mode: str,
    min_events: int,
) -> dict[str, Any]:
    """默认折训练器：完全复用 m1_model 的训练与推理口径（不新造算法）。"""
    result = train_m1(
        list(train_rows),
        model_dir=None,
        min_events=int(min_events),
        embargo_days=EMBARGO_DAYS,
        label_horizon=LABEL_HORIZON,
        label_mode=label_mode,
        calibrator_kind="isotonic",
    )
    if not result.get("trained"):
        return {"proba": None, "threshold": None, "reason": str(result.get("reason") or "")}
    label_derivation = (result.get("manifest") or {}).get("label_derivation") or {}
    threshold = label_derivation.get("threshold")
    if threshold is None:
        return {"proba": None, "threshold": None, "reason": "missing_label_threshold"}
    proba = predict_proba(result, list(holdout_rows))
    return {"proba": [float(v) for v in proba], "threshold": float(threshold), "reason": "ok"}


def _mean(values: Sequence[float]) -> float:
    return float(sum(values) / len(values)) if values else 0.0


def r1_oof(
    samples: Iterable[Mapping[str, Any]],
    *,
    label_mode: str = "mag",
    n_folds: int = 4,
    embargo_days: int = EMBARGO_DAYS,
    min_events: int | None = None,
    label_horizon: str = LABEL_HORIZON,
    trainer: FoldTrainer | None = None,
) -> dict[str, Any]:
    """R1 幅度概率的事件级 purged K-fold OOF。

    流程：按事件时间排序 → 等分 K 折 → 每折以「其余折 - 隔离带」为训练集训练 →
    预测本折 holdout → 每事件一条 OOF 概率。**holdout 只被预测，从不参与本折训练。**

    参数
    ----
    samples: ``event_samples_*.jsonl`` 行（需含 ``event_id/ts/forward_return...``）。
    label_mode: 传给 ``m1_model.train_m1`` 的标签模式；本轮固定 ``mag``（幅度标签）。
    n_folds: 折数（≥2）。
    embargo_days: 折间隔离带天数；隔离带内事件从训练集剔除。
    min_events: 事件数下限（None → ``m1_model.MIN_EVENTS``）；不足直接拒绝，不训练。
    label_horizon: 标签周期，默认 24h。
    trainer: 可注入折训练器（测试用）；None → ``_m1_fold_trainer``。

    返回
    ----
    ``{"p_mag_oof": {event_id: p}, "label_by_event": {event_id: 0/1},
       "folds": [...], "dropped": n, "degraded": [...]}``；另附
    ``n_events / n_folds / embargo_days / thresholds / trained``。

    异常：样本为空/字段缺失/事件数 < ``min_events`` → ``ValueError``（拒绝训练，
    不造数据、不写盘）。
    """
    rows = [row for row in samples or [] if isinstance(row, Mapping)]
    if not rows:
        raise ValueError("empty_samples")
    valid, reason = validate_samples(rows)
    if not valid:
        raise ValueError(reason)

    degraded: list[str] = []
    labeled = [row for row in rows if _forward(row, label_horizon) is not None]
    n_unlabeled = len(rows) - len(labeled)
    if n_unlabeled:
        degraded.append(f"rows_without_label:{n_unlabeled}")
    if not labeled:
        raise ValueError("no_labeled_rows")

    times = _event_times(labeled)
    ordered = sorted(times, key=lambda event_id: (times[event_id], event_id))
    n_events = len(ordered)
    gate = MIN_EVENTS if min_events is None else int(min_events)
    if n_events < gate:
        raise ValueError(f"insufficient_events:{n_events}<{gate}")

    k = int(n_folds)
    if k < 2:
        raise ValueError(f"invalid_n_folds:{k}<2")
    if n_events < k * 2:
        raise ValueError(f"insufficient_events_for_folds:{n_events}<{k * 2}")

    rows_by_event: dict[str, list[Mapping[str, Any]]] = {}
    for row in labeled:
        rows_by_event.setdefault(str(row.get("event_id") or ""), []).append(row)

    fold_trainer = trainer or _m1_fold_trainer
    trainer_name = "injected" if trainer is not None else "m1_model.train_m1"

    gap = timedelta(days=max(0, int(embargo_days)))
    bounds = _split_bounds(n_events, k)
    p_mag_oof: dict[str, float] = {}
    label_by_event: dict[str, int] = {}
    fold_by_event: dict[str, int] = {}
    folds: list[dict[str, Any]] = []
    thresholds: list[float] = []
    dropped = 0

    for index in range(k):
        start, end = bounds[index], bounds[index + 1]
        holdout_ids = ordered[start:end]
        if not holdout_ids:
            degraded.append(f"fold{index}_empty_holdout")
            continue
        first_ts, last_ts = times[holdout_ids[0]], times[holdout_ids[-1]]
        holdout_set = set(holdout_ids)
        train_ids = [
            event_id
            for event_id in ordered
            if event_id not in holdout_set
            and ((first_ts - times[event_id]) >= gap or (times[event_id] - last_ts) >= gap)
        ]
        n_purged = (n_events - len(holdout_ids)) - len(train_ids)
        train_rows = [row for event_id in train_ids for row in rows_by_event[event_id]]
        holdout_rows = [row for event_id in holdout_ids for row in rows_by_event[event_id]]

        fold_meta: dict[str, Any] = {
            "fold": index,
            "n_holdout": len(holdout_ids),
            "n_train": len(train_ids),
            "n_purged": n_purged,
            "n_train_rows": len(train_rows),
            "holdout_first_ts": first_ts.isoformat(),
            "holdout_last_ts": last_ts.isoformat(),
            "trained": False,
            "reason": "",
            "threshold": None,
            "n_oof": 0,
        }

        outcome: Mapping[str, Any]
        if not train_rows:
            outcome = {"proba": None, "threshold": None, "reason": "empty_train_after_embargo"}
        else:
            try:
                outcome = fold_trainer(
                    train_rows,
                    holdout_rows,
                    label_mode=label_mode,
                    min_events=max(1, gate // max(1, k)),
                )
            except Exception as exc:  # noqa: BLE001 — 单折异常只降级该折，不中断整体
                outcome = {"proba": None, "threshold": None, "reason": type(exc).__name__}

        proba = outcome.get("proba")
        threshold = outcome.get("threshold")
        if proba is None or threshold is None or len(proba) != len(holdout_rows):
            fold_meta["reason"] = str(outcome.get("reason") or "fold_failed")
            dropped += len(holdout_ids)
            degraded.append(f"fold{index}_dropped:{len(holdout_ids)}:{fold_meta['reason']}")
            folds.append(fold_meta)
            continue

        threshold = float(threshold)
        thresholds.append(round(threshold, 8))
        cursor = 0
        for event_id in holdout_ids:
            event_rows = rows_by_event[event_id]
            event_proba = [float(v) for v in proba[cursor : cursor + len(event_rows)]]
            cursor += len(event_rows)
            p_mag_oof[event_id] = round(_mean(event_proba), 8)
            abs_mean = _mean([abs(_forward(row, label_horizon) or 0.0) for row in event_rows])
            label_by_event[event_id] = 1 if abs_mean > threshold else 0
            fold_by_event[event_id] = index
        fold_meta.update(
            {
                "trained": True,
                "reason": str(outcome.get("reason") or "ok"),
                "threshold": round(threshold, 8),
                "n_oof": len(holdout_ids),
            }
        )
        folds.append(fold_meta)

    if dropped:
        degraded.append(f"dropped_events:{dropped}")
    return {
        "trained": True,
        "n_events": n_events,
        "n_folds": k,
        "embargo_days": int(embargo_days),
        "label_mode": label_mode,
        "label_horizon": label_horizon,
        "trainer": trainer_name,
        "p_mag_oof": p_mag_oof,
        "label_by_event": label_by_event,
        "fold_by_event": fold_by_event,
        "folds": folds,
        "thresholds": thresholds,
        "dropped": dropped,
        "degraded": degraded,
    }


def _bss(probabilities: Sequence[float], labels: Sequence[int]) -> tuple[float, float, float]:
    """返回 ``(bss, brier, positive_rate)``；基准率为常数基准（brier_base = p(1-p)）。"""
    pairs = list(zip(probabilities, labels, strict=False))
    if not pairs:
        return 0.0, 0.0, 0.0
    base = float(sum(int(label) for _, label in pairs)) / len(pairs)
    brier = _mean([(float(probability) - int(label)) ** 2 for probability, label in pairs])
    brier_base = base * (1.0 - base)
    bss = float(1.0 - brier / brier_base) if brier_base > 0 else 0.0
    return round(bss, 6), round(brier, 6), round(base, 6)


def build_ring_output(
    oof: Mapping[str, Any],
    *,
    run_id: str,
    samples_path: str,
    created_at: str | None = None,
) -> dict[str, Any]:
    """把 ``r1_oof`` 结果塑成 ``ring_output.v1``（字段见 SPEC §3.1，只增不改）。"""
    p_mag_oof: Mapping[str, float] = oof.get("p_mag_oof") or {}
    label_by_event: Mapping[str, int] = oof.get("label_by_event") or {}
    event_ids = list(p_mag_oof)
    bss, brier, positive_rate = _bss(
        [p_mag_oof[event_id] for event_id in event_ids],
        [label_by_event[event_id] for event_id in event_ids],
    )

    folds = list(oof.get("folds") or [])
    fold_by_event: Mapping[str, int] = oof.get("fold_by_event") or {}
    by_window: list[dict[str, Any]] = []
    for fold in folds:
        fold_events = [
            event_id for event_id in event_ids if fold_by_event.get(event_id) == fold["fold"]
        ]
        fold_bss, fold_brier, fold_rate = _bss(
            [p_mag_oof[event_id] for event_id in fold_events],
            [label_by_event[event_id] for event_id in fold_events],
        )
        by_window.append(
            {
                "window": fold["fold"],
                "n_events": len(fold_events),
                "bss": fold_bss,
                "brier": fold_brier,
                "positive_rate": fold_rate,
                "threshold": fold.get("threshold"),
                "trained": bool(fold.get("trained")),
                "reason": fold.get("reason"),
            }
        )

    thresholds = [th for th in (oof.get("thresholds") or []) if th is not None]
    created = created_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "schema": SCHEMA,
        "ring": "R1",
        "run_id": run_id,
        "domain": DOMAIN,
        "label": {
            "name": "mag",
            "horizon": oof.get("label_horizon") or LABEL_HORIZON,
            "threshold_by_window": thresholds,
            "threshold_source": "train_split_p70_per_window",
            "positive_rate": positive_rate,
        },
        "split": {
            "protocol": "event_purged",
            "protocol_detail": "purged_kfold",
            "n_windows": int(oof.get("n_folds") or 0),
            "embargo_bars": int(oof.get("embargo_days") or 0),
            "embargo_unit": "days",
            "train_events": sum(int(fold.get("n_train") or 0) for fold in folds),
            "valid_events": 0,
            "test_events": len(event_ids),
            "purged_events": sum(int(fold.get("n_purged") or 0) for fold in folds),
            "dropped_events": int(oof.get("dropped") or 0),
            "aggregation": "event_mean_over_rows",
            "label_mode": oof.get("label_mode"),
            "samples": samples_path,
            "folds": folds,
        },
        "calibration": {"method": "isotonic", "fit_on": "train_only"},
        "metrics": {
            "primary": "bss",
            "value": bss,
            "by_window": by_window,
            "secondary": {
                "brier_oof": brier,
                "n_events": len(event_ids),
                "n_folds_used": len(thresholds),
                "mean_p_mag": (
                    round(_mean([p_mag_oof[eid] for eid in event_ids]), 6) if event_ids else 0.0
                ),
            },
        },
        "features": {
            "names": list(FEATURE_NAMES),
            "name_count": len(FEATURE_NAMES),
            "mask_rate": {"macro_support": 1.0, "micro_support": 1.0},
            "mask_rate_note": "R1 不消费四维 support；掩码率 1.0 表示四维不参与本次训练",
        },
        "artifact_uri": f"ml_data/aux_p_mag_oof_{run_id}.jsonl",
        "gate": {"shadow_allowed": False, "live_allowed": False, "note": GATE_NOTE},
        "requires_context": list(R1_REQUIRES_CONTEXT),
        "created_at": created,
        "degraded": list(oof.get("degraded") or []),
    }


# ----------------------------------------------------------------------
# T4：四维 support 物化（R3 训练特征，PLAN T4）
# ----------------------------------------------------------------------
# 每行物化后的列顺序（event_id/bucket/as_of 之后是四维 support、宏观收紧乘数、
# 四维 mask、可用维计数、降级原因）；顺序写死便于下游按列拼接。
SUPPORT_DIM_FIELDS: tuple[str, ...] = (
    "event_id",
    "bucket",
    "as_of",
    "support_tech",
    "support_breadth",
    "support_macro",
    "support_micro",
    "tighten_mult_macro",
    "mask_tech",
    "mask_breadth",
    "mask_macro",
    "mask_micro",
    "available_n",
    "degraded",
)

_AUX_NEUTRAL = 0.5  # 与 aux_context.NEUTRAL_SUPPORT 同义：0.5 = 中性/不可判断
_NO_TIGHTEN = 1.0
# 物化写盘分块大小：每块算完即 append + flush，中途失败只丢当前块（不重算已完成块）
SUPPORT_WRITE_CHUNK = 5000


def _load_bars_by_bucket() -> tuple[dict[str, list], list[str]]:
    """按生成 ``event_samples_*`` 的同口径装载日线 OHLCV bar（``(ts,o,h,l,c,v)``）。

    ``tech`` provider 的 ``MicroFeatureBuilder`` 需要完整 OHLCV（日线趋势/ATR/量能），
    而 ``load_price_series`` 只返 ``(ts, close)``；故复用同一脚本里的
    ``load_ohlcv_series``（同源策略：klines 日线优先，其次 19 DAL OHLC 兜底）。
    导入/读取失败一律降级为空序列（由 provider 自行标 ``available=false``），不向上抛。
    """
    try:
        from scripts.shadow_replay import load_ohlcv_series  # noqa: PLC0415 — 惰性导入
    except Exception:  # noqa: BLE001 — 装载失败不得阻塞物化（各维自行降级）
        return {}, ["bars_loader_unavailable"]
    try:
        series, missing = load_ohlcv_series()
    except Exception:  # noqa: BLE001 — 同上
        return {}, ["bars_loader_error"]
    return {str(key): list(rows or ()) for key, rows in (series or {}).items()}, list(missing or [])


def _bar_bucket(row: Mapping[str, Any]) -> str:
    """样本行的桶名：优先 ``bucket``，回退 ``asset_class``（样本既有字段）。"""
    return str(row.get("bucket") or row.get("asset_class") or "")


def _hour_key(moment: datetime | None) -> str:
    """缓存键的小时口径；as_of 不可解析时用 ``invalid``（仍只算一次）。"""
    if moment is None:
        return "invalid"
    return moment.replace(minute=0, second=0, microsecond=0).isoformat()


def _rate(numerator: int, denominator: int) -> float:
    return round(float(numerator) / float(denominator), 6) if denominator else 0.0


def _std(values: Sequence[float]) -> float:
    """总体标准差（不区分样本/总体，口径写进 stats 供复核）。"""
    if len(values) < 2:
        return 0.0
    mean = _mean(values)
    return math.sqrt(sum((float(value) - mean) ** 2 for value in values) / len(values))


def _support_stats(
    rows: Sequence[Mapping[str, Any]],
    *,
    tag: str,
    n_unique_keys: int,
    missing_buckets: Sequence[str],
) -> dict[str, Any]:
    """逐维统计：可用率、非中性率、真实取值的均值/标准差。

    口径：
        * ``available_rate``：``mask_*=0`` 的行占比（= 该维真算出来了）；
        * ``support_non_neutral_rate``：**全行**中有效信号偏离中性值的占比
          （tech/breadth/micro 看 ``support != 0.5``；宏观维看 ``tighten_mult < 1.0``，
          因为宏观维按 SPEC §3.3 不用 support 表达）；
        * ``support_mean/std``：只统计**可用行**的真实取值（缺失行的 0.5 是占位，
          混进去会系统性拉低均值，禁止）。
    """
    total = len(rows)
    stats: dict[str, Any] = {
        "tag": tag,
        "n_rows": total,
        "n_unique_keys": int(n_unique_keys),
        "missing_buckets": list(missing_buckets),
        "dims": {},
    }
    for name in AUX_DIMS:
        support_field = f"support_{name}"
        mask_field = f"mask_{name}"
        available_rows = [row for row in rows if int(row[mask_field]) == 0]
        if name == "macro":
            signal = [float(row["tighten_mult_macro"]) for row in rows]
            real = [float(row["tighten_mult_macro"]) for row in available_rows]
            neutral = _NO_TIGHTEN
            non_neutral = sum(1 for value in signal if value < neutral - 1e-12)
        else:
            signal = [float(row[support_field]) for row in rows]
            real = [float(row[support_field]) for row in available_rows]
            neutral = _AUX_NEUTRAL
            non_neutral = sum(1 for value in signal if abs(value - neutral) > 1e-12)
        stats["dims"][name] = {
            "available_rate": _rate(len(available_rows), total),
            "mask_rate": _rate(total - len(available_rows), total),
            "support_non_neutral_rate": _rate(non_neutral, total),
            # 无可用行时留 null（0.0 会被误读成「真实取值是 0」）
            "support_mean": round(_mean(real), 6) if real else None,
            "support_std": round(_std(real), 6) if real else None,
            "signal_column": "tighten_mult_macro" if name == "macro" else support_field,
        }
    return stats


def materialize_supports(
    samples: Iterable[Mapping[str, Any]],
    *,
    tag: str,
    bars_by_bucket: Mapping[str, Sequence[Any]] | None = None,
    dal: Any = None,
    macro: Any = None,
    cache: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把四维辅证 support 物化为「每行一条」的特征行（SPEC §3.3 / §3.4，PLAN T4）。

    对每个样本只按 ``(bucket, as_of=事件 ts)`` 调**一次** ``aux_context``；同一桶同一
    小时（as_of 截断到小时）复用首次结果（进程内缓存 ``cache`` 跨调用可续用）。
    按 ``(bucket, 时刻)`` 升序计算，保证同小时里**最早**的那条先算，缓存永不把「后一
    时刻算出的值」回填给更早的事件（严格 PIT）。

    参数
    ----
    samples: 事件样本行（需 ``event_id`` 与 ``ts``；桶取 ``bucket`` 或 ``asset_class``）。
    tag: 产物标签（写盘文件名用）。
    bars_by_bucket: 桶 → bar 序列；None 时按样本生成同口径装载日线 OHLCV。
    dal / macro: 透传 ``aux_context``（19 DAL 适配 / 40 产物）。
    cache: 进程内缓存（键 ``(bucket, 小时)``）；外部可传入以跨批复用。

    返回
    ----
    ``{"tag", "rows": [SUPPORT_DIM_FIELDS 各列…], "stats": {n_rows, n_unique_keys,
       dims:{每维 available_rate / support_non_neutral_rate / support_mean/std}}}``；
    ``mask_*=1`` 表示该维不可用，此时该维 ``support`` 恒为 0.5 —— **禁止**把 0.5 当
    真实取值喂下游（必须按 mask 屏蔽）。

    异常：样本为空 → ``ValueError("empty_samples")``（不产空产物、不臆造）。
    """
    rows_in = [row for row in samples or [] if isinstance(row, Mapping)]
    if not rows_in:
        raise ValueError("empty_samples")

    if bars_by_bucket is None:
        bars_map, missing_buckets = _load_bars_by_bucket()
    else:
        bars_map = {str(key): list(rows or ()) for key, rows in bars_by_bucket.items()}
        missing_buckets = []
    memo = cache if cache is not None else {}

    planned: list[tuple[str, datetime | None, str, Mapping[str, Any]]] = []
    for row in rows_in:
        moment = _parse_ts(row.get("ts"))
        planned.append((_bar_bucket(row), moment, str(row.get("event_id") or ""), row))
    # 升序：同桶同小时只算最早那条，后续复用（缓存方向永远「用过去填未来」）
    planned.sort(
        key=lambda item: (
            item[0],
            item[1] or datetime.min.replace(tzinfo=timezone.utc),
            item[2],
        )
    )

    out_rows: list[dict[str, Any]] = []
    for bucket, moment, event_id, row in planned:
        key = (bucket, _hour_key(moment))
        if key not in memo:
            memo[key] = aux_context(
                bucket,
                moment,
                bars_by_bucket=bars_map,
                dal=dal,
                macro=macro,
            )
        context = memo[key]
        dims = context.get("dims") or {}
        out: dict[str, Any] = {
            "event_id": event_id,
            "bucket": bucket,
            "as_of": str(row.get("ts") or ""),
        }
        for name in AUX_DIMS:
            dim = dims.get(name) or {}
            available = bool(dim.get("available"))
            support = _AUX_NEUTRAL if not available else float(dim.get("support") or 0.0)
            if name == "macro":
                tighten = _NO_TIGHTEN
                if available:
                    tighten = float(dim.get("tighten_mult") or _NO_TIGHTEN)
                out["tighten_mult_macro"] = round(tighten, 6)
            out[f"support_{name}"] = round(support, 6)
        for name in AUX_DIMS:
            available = bool((dims.get(name) or {}).get("available"))
            out[f"mask_{name}"] = 0 if available else 1
        out["available_n"] = int(context.get("available_n") or 0)
        out["degraded"] = list(context.get("degraded") or [])
        out_rows.append({field: out[field] for field in SUPPORT_DIM_FIELDS})

    return {
        "tag": str(tag),
        "rows": out_rows,
        "stats": _support_stats(
            out_rows,
            tag=str(tag),
            n_unique_keys=len(memo),
            missing_buckets=missing_buckets,
        ),
    }


# ----------------------------------------------------------------------
# T5：R3 四维辅证训练与消融（A0–A4 × 4 窗，双头；只产判定标记）
# ----------------------------------------------------------------------
# 口径三条（2026-12-23 用户修正，硬约束）：
#   1. **禁止 0.5 填充**：``p_mag_oof`` 缺失的行整行剔除并计入 ``dropped_no_pmag``；
#      ``support_*`` 缺失只由 ``mask_*`` 表达（support 取 NaN，训练段常量列整列剔除），
#      绝不把 0.5 当真实值喂模型；train 事件 < ``MIN_TRAIN_EVENTS`` 的窗标 ``insufficient``。
#   2. 训练/切分/校准/超参**照抄** ``m1_model.train_m1``（isotonic 在 **valid** 上拟合、无
#      early stopping、balanced 权重、30 轮 / lr 0.1），否则 A0 与 R1 不同构。
#   3. **R1 对齐 sanity 门**（2026-12-23 修正）：A0 每窗整行剔除了 ``dropped_no_pmag``
#      （embargo 隔离带内没有 OOF 的事件），test 行集合与登记基线不同，故不能拿 A0 的 BSS
#      直接比基线。主判据改为 **``R1REF``**（只用 ``FEATURE_NAMES``、不含 ``p_mag_oof`` /
#      support / 方向列，训练校准 τ 同协议，**评估行集合 = A0 的 test 行集合**）对
#      ``config/r1_baseline.json`` ±5pp；辅判据 ``A0 − R1REF``（加 ``p_mag_oof`` 的变化）
#      只报告、不设门槛。不落则不出 A1–A4 结论（禁止靠调参或改容差把 sanity 做上去）。
ABLATION_GROUPS: tuple[str, ...] = ("A0", "A1", "A2", "A3", "A4")
# R1 对齐参照组：特征只有 ``FEATURE_NAMES``（与登记基线同构），行集合与 A0 一致。
R1REF_GROUP = "R1REF"
GROUP_SUPPORT_DIMS: dict[str, tuple[str, ...]] = {
    "R1REF": (),
    "A0": (),
    "A1": ("tech",),
    "A2": ("breadth",),
    "A3": ("tech", "breadth"),
    "A4": ("tech", "breadth", "macro", "micro"),
}
# 宏观维按 SPEC §3.3 用「收紧乘数」表达；该列在 macro 全 mask 时是常量，会被训练段剪枝掉。
GROUP_EXTRA_FIELDS: dict[str, tuple[str, ...]] = {"A4": ("tighten_mult_macro",)}
# 方向代理列名：矩阵代理与 R2 语义代理各用各的名字（列名变了即口径变了，禁止混用）。
# ``none`` = 方向头挂起（2026-12-23 用户裁决，SPEC §2.1）：不加任何方向代理列、不算 p0/p1。
DIR_PROXY_COLUMNS: dict[str, tuple[str, ...]] = {
    "none": (),
    "matrix": ("dir_proxy", "dir_proxy_conf"),
    "sem": ("sem_dir_oof", "sem_conf_oof"),
}
# 4 窗扩张口径与 scripts/qwen_eval_4window.py 完全一致（事件时间前缀比例）
WINDOW_FRACTIONS: tuple[float, ...] = (0.55, 0.70, 0.85, 1.00)
TAU_COVERAGE_FLOOR = 0.20  # τ 只在 valid 上选，且覆盖不得低于 20%（SPEC §6.4）
# 平台选择系数：净期望 ≥ 最优的该倍数即算「同一平台」，平台内取覆盖最大者（防止 τ 顶到
# 最高分位把一切都拦掉）。
TAU_PLATEAU_RATIO = 0.95
TAU_QUANTILES: tuple[float, ...] = tuple(index / 20.0 for index in range(1, 20))
DIR_CONFIRM_PROB = 0.5  # 方向头「采信」阈值：方向头概率 ≥0.5 且幅度头 ≥τ 才算 confirm
VERDICT_BSS_GAIN_PP = 2.0
VERDICT_COVERAGE_MIN = 0.40
# 「≥3/4 窗同向才算过」（SPEC §6.4）：按窗口数的 75% 取上整，2 窗实验即 2 窗。
VERDICT_WINDOW_RATIO = 0.75
VERDICT_A4_A3_EPS_PP = 0.5
VERDICT_DIR_GAIN_PP = 3.0
MIN_TRAIN_EVENTS = 200  # 剔除后 train 事件少于此数 → 该窗 insufficient，不硬跑
# R1 基线（A0 的 sanity 基准）以 ``config/r1_baseline.json`` 为 SSoT：2026-12-23 在当前
# HEAD 重登记（BSS 6.5467/9.9302/−10.2531/11.4357%，isotonic，5007 行/1262 事件）。
# 旧常量（p03_mag 沙箱发布值）只在登记文件不可读时兜底，且必须在 sanity.source 里标出。
R1_BASELINE_PATH = BASE_DIR / "config" / "r1_baseline.json"
R1_FALLBACK_BSS: tuple[float, ...] = (0.1952, 0.3294, 0.1382, 0.1824)
SANITY_TOLERANCE_PP = 5.0
R3_GATE_NOTE = "aux_only_not_direction"
# A0–A4 / R1REF 的校准器（2026-12-23 定版）：基准 = 1400d + ``platt``，故默认 platt；
# ``isotonic`` 保留作对照（同一批行只换校准器，用于定位「校准器口径」影响）。
CALIBRATOR_CHOICES: tuple[str, ...] = ("platt", "isotonic")
DEFAULT_CALIBRATOR = "platt"

# 头训练器协议：``(x_train, y_train, x_valid, y_valid, x_test, *, feature_names, seed, head,
# group, window) -> {"proba_valid": [...], "proba_test": [...], "calibration": {...},
# "reason": str}``；默认实现照抄 m1（isotonic 在 valid 拟合），测试可注入假训练器。
HeadTrainer = Callable[..., Mapping[str, Any]]


def _abs_forward(row: Mapping[str, Any]) -> float | None:
    """24h 前瞻收益的绝对值；缺标签返回 None（不臆造 0.0）。"""
    value = _forward(row, LABEL_HORIZON)
    return None if value is None else abs(value)


def _window_fractions(windows: int) -> tuple[float, ...]:
    """窗口前缀比例：4 窗照抄 ``qwen_eval_4window``；其它窗数在 55%~100% 内等距。"""
    count = int(windows)
    if count < 2:
        raise ValueError(f"invalid_windows:{count}<2")
    if count == len(WINDOW_FRACTIONS):
        return WINDOW_FRACTIONS
    return tuple(0.55 + 0.45 * index / (count - 1) for index in range(count))


def _window_slices(
    rows: Sequence[Mapping[str, Any]], fractions: Sequence[float]
) -> list[dict[str, Any]]:
    """按「事件时间前缀」切扩张窗（cutoff 定义与 ``qwen_eval_4window`` 完全一致）。"""
    times = _event_times(rows)
    ordered = sorted(times, key=lambda event_id: (times[event_id], event_id))
    total = len(ordered)
    if total < 2:
        raise ValueError(f"insufficient_events:{total}<2")
    slices: list[dict[str, Any]] = []
    for index, fraction in enumerate(fractions, start=1):
        cutoff_idx = min(total, max(1, int(round(total * float(fraction)))))
        cutoff = times[ordered[cutoff_idx - 1]]
        window_rows = [row for row in rows if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        slices.append(
            {
                "window": index,
                "fraction": round(float(fraction), 4),
                "cutoff": cutoff,
                "events": cutoff_idx,
                "rows": window_rows,
            }
        )
    return slices


def _index_supports(
    supports_rows: Iterable[Mapping[str, Any]] | None,
) -> tuple[dict[tuple[str, str], Mapping[str, Any]], dict[str, Mapping[str, Any]]]:
    """``(event_id, bucket)`` → support 行；桶对不上时回退纯 ``event_id``。"""
    by_key: dict[tuple[str, str], Mapping[str, Any]] = {}
    by_event: dict[str, Mapping[str, Any]] = {}
    for row in supports_rows or []:
        if not isinstance(row, Mapping):
            continue
        event_id = str(row.get("event_id") or "")
        if not event_id:
            continue
        by_key[(event_id, str(row.get("bucket") or ""))] = row
        by_event.setdefault(event_id, row)
    return by_key, by_event


def _dir_proxy_of(row: Mapping[str, Any], dir_source: str) -> tuple[int, float]:
    """方向代理：matrix → ``sign(matrix_score)``（{-1,0,+1}）；sem → ``sem_dir_oof``。

    ``none``（方向头挂起）恒返回 ``(0, 0.0)``：不产生任何方向票。
    """
    if dir_source == "none":
        return 0, 0.0
    if dir_source == "sem":
        raw = int(round(_to_float(row.get("sem_dir_oof"))))
        direction = raw if raw in (-1, 0, 1) else (1 if raw > 0 else -1)
        return direction, abs(_to_float(row.get("sem_conf_oof")))
    score = _to_float(row.get("matrix_score"))
    return (1 if score > 0 else (-1 if score < 0 else 0)), abs(score)


def _group_feature_names(group: str, dir_source: str) -> list[str]:
    """某组的候选列（未剪枝）：基础（FEATURE_NAMES + p_mag_oof + 方向代理）+ 该组 support 列。

    ``R1REF`` 是「同一批 test 行上的 R1」参照组：**只有** ``FEATURE_NAMES``，不含
    ``p_mag_oof``、不含任何 ``support_*`` / ``mask_*``、不含方向代理列，故与登记基线同构。

    ``support_*`` 与 ``mask_*`` 成对出现：support 在 mask=1 的行取 NaN（缺失），由 mask 列
    表达可用性；训练段上常量（含全 NaN）的列会被 ``_prune_constant_columns`` 剔除。
    """
    if group == R1REF_GROUP:
        return list(FEATURE_NAMES)
    names = list(FEATURE_NAMES) + ["p_mag_oof"] + list(DIR_PROXY_COLUMNS[dir_source])
    for dim in GROUP_SUPPORT_DIMS[group]:
        names += [f"support_{dim}", f"mask_{dim}"]
    names += list(GROUP_EXTRA_FIELDS.get(group, ()))
    return names


def _augment_rows(
    window_rows: Sequence[Mapping[str, Any]],
    *,
    p_mag_by_event: Mapping[str, float],
    support_index: tuple[dict[tuple[str, str], Mapping[str, Any]], dict[str, Mapping[str, Any]]],
    dir_source: str,
    drop_no_pmag: bool,
    degraded: list[str],
) -> tuple[list[Mapping[str, Any]], list[dict[str, float]]]:
    """补三环列（R1 概率 / 方向代理 / 四维 support），并按缺失口径剔行。

    缺失口径（SPEC §3.2，禁止 0.5 填充）：
        * ``p_mag_oof`` 缺失 → 该行**整行剔除**（``drop_no_pmag=True`` 时），计数进
          ``dropped_no_pmag``；不写 0.5。
        * ``support_<dim>`` 在 ``mask_dim=1`` 时取 **NaN**（不是 0.5），可用性只由
          ``mask_<dim>`` 列表达；``tighten_mult_macro`` 同理（macro 不可用 → NaN）。

    返回 ``(保留的样本行, 与之一一对应的特征行)``。
    """
    base = build_feature_rows(window_rows)
    by_key, by_event = support_index
    proxy_columns = DIR_PROXY_COLUMNS[dir_source]
    proxy_dir_column = proxy_columns[0] if proxy_columns else ""
    proxy_conf_column = proxy_columns[1] if len(proxy_columns) > 1 else ""
    missing_p = 0
    missing_support = 0
    kept_rows: list[Mapping[str, Any]] = []
    augmented: list[dict[str, float]] = []
    for row, features in zip(window_rows, base, strict=False):
        event_id = str(row.get("event_id") or "")
        probability = p_mag_by_event.get(event_id)
        if probability is None:
            if drop_no_pmag:
                missing_p += 1
                continue
            probability = 0.5
            missing_p += 1
        direction, confidence = _dir_proxy_of(row, dir_source)
        support = by_key.get((event_id, _bar_bucket(row))) or by_event.get(event_id)
        if support is None:
            missing_support += 1
        out = dict(features)
        out["p_mag_oof"] = float(probability)
        if proxy_dir_column:  # "none"（方向头挂起）不加任何方向代理列
            out[proxy_dir_column] = float(direction)
            out[proxy_conf_column] = float(confidence)
        for dim in AUX_DIMS:
            available = support is not None and int(support.get(f"mask_{dim}") or 0) == 0
            if available:
                out[f"support_{dim}"] = float(support.get(f"support_{dim}") or 0.0)
                out[f"mask_{dim}"] = 0.0
            else:
                out[f"support_{dim}"] = math.nan
                out[f"mask_{dim}"] = 1.0
        macro_available = support is not None and int(support.get("mask_macro") or 0) == 0
        out["tighten_mult_macro"] = (
            float(support.get("tighten_mult_macro") or _NO_TIGHTEN) if macro_available else math.nan
        )
        kept_rows.append(row)
        augmented.append(out)
    if missing_p:
        degraded.append(
            f"{'dropped_no_pmag' if drop_no_pmag else 'p_mag_oof_missing_rows'}:{missing_p}"
        )
    if missing_support:
        degraded.append(f"support_rows_missing:{missing_support}")
    return kept_rows, augmented


PRUNABLE_PREFIXES: tuple[str, ...] = ("support_", "mask_", "tighten_")


def _prune_constant_columns(
    names: Sequence[str], train_matrix: Sequence[Sequence[float]]
) -> tuple[list[str], list[str], list[int]]:
    """剔除**训练段**上常量（含全 NaN）的 support/mask/tighten 列。

    返回 ``(保留列名, 剔除列名, 保留列下标)``。只在 train 段判断（不看 valid/test），
    故无泄漏。只有四维列会被剪（基础特征与 m1 保持逐列一致，便于 A0 对账）：macro/micro
    全 mask 时 support/mask/tighten 这几列在训练段是常量 → 整列退出训练，A4 与 A3 结构
    等价，而不是靠 0.5 占位掩盖缺失（SPEC §3.2）。
    """
    kept_names: list[str] = []
    dropped_names: list[str] = []
    kept_index: list[int] = []
    for index, name in enumerate(names):
        if name.startswith(PRUNABLE_PREFIXES):
            finite = {row[index] for row in train_matrix if row[index] == row[index]}
            if len(finite) < 2:
                dropped_names.append(name)
                continue
        kept_names.append(name)
        kept_index.append(index)
    return kept_names, dropped_names, kept_index


def _p_mag_by_event(
    window_rows: Sequence[Mapping[str, Any]],
    *,
    split: Mapping[str, Sequence[Mapping[str, Any]]],
    embargo_days: int,
    degraded: list[str],
    injected: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """逐窗 R1 幅度概率（事件级）：train 段用 purged K-fold OOF，valid/test 用整段 train 模型。

    反泄漏口径（SPEC §2.3）：train 段概率只能由「没见过该事件」的折模型给出（OOF）；
    valid/test 段由「只用 train 训练」的整段模型预测（纯样本外）。两段口径不同是 stacking
    的标准做法，并写进产物 ``p_mag_source``。事件级概率缺失（如被 embargo 剔出段间的事件）
    由调用方按「整行剔除」处理，不填 0.5。
    """
    if injected is not None:
        return {str(key): float(value) for key, value in injected.items()}
    train_rows = list(split["train"])
    n_train_events = len({str(row.get("event_id") or "") for row in train_rows})
    gate = max(20, min(MIN_EVENTS, max(20, n_train_events // 2)))
    probabilities: dict[str, float] = {}
    try:
        oof = r1_oof(
            train_rows,
            label_mode="mag",
            n_folds=4,
            embargo_days=embargo_days,
            min_events=gate,
        )
        probabilities.update(
            {str(key): float(value) for key, value in (oof.get("p_mag_oof") or {}).items()}
        )
        degraded.extend(f"r1_oof:{item}" for item in (oof.get("degraded") or []))
    except Exception as exc:  # noqa: BLE001 — 单窗 R1 失败只降级该窗列
        degraded.append(f"r1_oof_failed:{type(exc).__name__}")
    result = train_m1(
        train_rows,
        model_dir=None,
        min_events=gate,
        embargo_days=embargo_days,
        label_horizon=LABEL_HORIZON,
        label_mode="mag",
        calibrator_kind="isotonic",
    )
    if not result.get("trained"):
        degraded.append(f"r1_full_train_failed:{result.get('reason')}")
        return probabilities
    for segment in ("valid", "test"):
        segment_rows = list(split[segment])
        if not segment_rows:
            continue
        proba = predict_proba(result, segment_rows)
        grouped: dict[str, list[float]] = {}
        for row, value in zip(segment_rows, proba, strict=False):
            grouped.setdefault(str(row.get("event_id") or ""), []).append(float(value))
        for event_id, values in grouped.items():
            probabilities[event_id] = _mean(values)
    return probabilities


def _lgb_head_trainer(
    x_train: Sequence[Sequence[float]],
    y_train: Sequence[int],
    x_valid: Sequence[Sequence[float]],
    y_valid: Sequence[int],
    x_test: Sequence[Sequence[float]],
    *,
    feature_names: Sequence[str],
    seed: int,
    calibrator: str = DEFAULT_CALIBRATOR,
    **_meta: Any,
) -> dict[str, Any]:
    """默认头训练器：照抄 ``m1_model.train_m1``——LightGBM 同参、balanced 权重、
    30 轮、**校准器在 valid 上拟合**、无 early stopping（valid 只用于校准与 τ）。

    ``calibrator`` 由 ``run_ablation(calibrator=...)`` 透传（默认 ``platt``，与 R1 基准
    ``config/r1_baseline.json`` 同口径；``isotonic`` 保留作对照）。
    """
    labels = [int(value) for value in y_train]
    valid_labels = [int(value) for value in y_valid]
    if not x_train or not x_valid or not x_test:
        return {"proba_valid": None, "proba_test": None, "reason": "empty_segment"}
    if len(set(labels)) < 2:
        return {"proba_valid": None, "proba_test": None, "reason": "single_class_train"}
    try:
        import lightgbm as lgb  # noqa: PLC0415 — 仅训练路径需要
        import numpy as np  # noqa: PLC0415
    except ImportError:
        return {
            "proba_valid": None,
            "proba_test": None,
            "reason": "lightgbm_or_numpy_unavailable",
        }
    params = {
        "objective": "binary",
        "learning_rate": 0.1,
        "num_leaves": 7,
        "min_data_in_leaf": 10,
        "feature_fraction": 0.9,
        "verbose": -1,
        "seed": int(seed),
        "num_threads": 2,
    }
    weights, _ = _balanced_weights(labels)
    categorical = [
        index for index, name in enumerate(feature_names) if name in CATEGORICAL_FEATURES
    ]
    dataset_kwargs: dict[str, Any] = {"categorical_feature": categorical} if categorical else {}
    matrix_train = np.asarray(x_train, dtype=float)
    booster = lgb.train(
        params,
        lgb.Dataset(
            matrix_train,
            label=np.asarray(labels, dtype=int),
            weight=np.asarray(weights, dtype=float),
            **dataset_kwargs,
        ),
        num_boost_round=30,
    )
    raw_valid = [float(value) for value in booster.predict(np.asarray(x_valid, dtype=float))]
    raw_test = [float(value) for value in booster.predict(np.asarray(x_test, dtype=float))]
    # m1 口径：校准器在 **valid** 上拟合（不是 train）；无 early stopping。
    calibrator_kind = str(calibrator)
    fitted = _fit_calibrator(raw_valid, valid_labels, calibrator_kind)
    return {
        "proba_valid": [max(0.0, min(1.0, float(value))) for value in fitted.predict(raw_valid)],
        "proba_test": [max(0.0, min(1.0, float(value))) for value in fitted.predict(raw_test)],
        "calibration": {"kind": calibrator_kind, "fit_on": "valid", "early_stopping": False},
        "n_boost_round": 30,
        "reason": "ok",
    }


def _run_head(
    trainer: HeadTrainer,
    *,
    head: str,
    group: str,
    window: int,
    feature_names: Sequence[str],
    seed: int,
    calibrator: str,
    x_train: Sequence[Sequence[float]],
    y_train: Sequence[int],
    x_valid: Sequence[Sequence[float]],
    y_valid: Sequence[int],
    x_test: Sequence[Sequence[float]],
) -> Mapping[str, Any]:
    """调一次头训练器；单组失败只降级该组（不中断整窗）。``calibrator`` 原样透传。"""
    try:
        return trainer(
            x_train,
            y_train,
            x_valid,
            y_valid,
            x_test,
            feature_names=feature_names,
            seed=seed,
            calibrator=calibrator,
            head=head,
            group=group,
            window=window,
        )
    except Exception as exc:  # noqa: BLE001 — 单组异常只降级该组
        return {"proba_valid": None, "proba_test": None, "reason": type(exc).__name__}


def _select_tau(
    probas: Sequence[float],
    abs_returns: Sequence[float],
    costs: Sequence[float],
    *,
    floor: float = TAU_COVERAGE_FLOOR,
    plateau: float = TAU_PLATEAU_RATIO,
) -> float | None:
    """在 valid 上选 τ：覆盖 ≥ ``floor`` 且「每笔净期望」最大，并列取覆盖更大者。

    净期望 = ``mean_kept(|ret| − cost)``（**每笔**口径）。它随 τ 单调上升，纯取最大会把
    τ 顶到最高分位、把一切都拦掉刷指标；故用**平台选择**：凡净期望 ≥ 最优的 ``plateau``
    倍者都算平台，平台里取覆盖最大者。只在 valid 选，test 一次性裁决（SPEC §6.4）。
    """
    total = len(probas)
    if not total:
        return None
    candidates = sorted({round(_percentile(probas, quantile), 8) for quantile in TAU_QUANTILES})
    records: list[tuple[float, float, float]] = []
    for tau in candidates:
        kept = [index for index, value in enumerate(probas) if value >= tau]
        coverage = len(kept) / total
        if not kept or coverage < floor:
            continue
        net = sum(abs_returns[index] - costs[index] for index in kept) / len(kept)
        records.append((float(tau), float(coverage), float(net)))
    if not records:
        return None
    best_net = max(record[2] for record in records)
    tolerance = abs(best_net) * (1.0 - float(plateau)) + 1e-12
    chosen: tuple[float, float, float] | None = None
    for record in records:
        if record[2] < best_net - tolerance:
            continue
        if (
            chosen is None
            or record[1] > chosen[1]
            or (record[1] == chosen[1] and record[2] > chosen[2])
        ):
            chosen = record
    return None if chosen is None else chosen[0]


def _ranks(values: Sequence[float]) -> list[float]:
    """平均秩（并列取均值）；AUC 与 Spearman 都用它，避免引入 scipy。"""
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(order):
        end = cursor
        while end + 1 < len(order) and values[order[end + 1]] == values[order[cursor]]:
            end += 1
        average = (cursor + end) / 2.0 + 1.0
        for position in range(cursor, end + 1):
            ranks[order[position]] = average
        cursor = end + 1
    return ranks


def _auc(probas: Sequence[float], labels: Sequence[int]) -> float | None:
    """秩和法 AUC（正负类任一为空 → None，不臆造 0.5）。"""
    positives = sum(1 for label in labels if int(label) == 1)
    negatives = len(labels) - positives
    if not positives or not negatives:
        return None
    ranks = _ranks([float(value) for value in probas])
    rank_sum = sum(rank for rank, label in zip(ranks, labels, strict=False) if int(label) == 1)
    value = (rank_sum - positives * (positives + 1) / 2.0) / (positives * negatives)
    return round(float(value), 6)


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mean_x, mean_y = _mean(xs), _mean(ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=False))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x <= 0 or var_y <= 0:
        return None
    return cov / math.sqrt(var_x * var_y)


def _spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    value = _pearson(_ranks([float(v) for v in xs]), _ranks([float(v) for v in ys]))
    return None if value is None else round(float(value), 6)


def _median(values: Sequence[float]) -> float:
    ordered = sorted(float(value) for value in values)
    count = len(ordered)
    if not count:
        return 0.0
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _quintile_spearman(
    probas: Sequence[float], abs_returns: Sequence[float], *, bins: int = 5
) -> float | None:
    """按预测概率分箱 → 各箱实际 |ret| 中位数 → 与箱序号的 Spearman（单调性口径同 R1）。"""
    total = len(probas)
    if total < bins * 2:
        return None
    order = sorted(range(total), key=lambda index: (probas[index], index))
    medians: list[float] = []
    for bin_index in range(bins):
        start = int(round(bin_index * total / bins))
        end = int(round((bin_index + 1) * total / bins))
        chunk = order[start:end]
        if not chunk:
            return None
        medians.append(_median([abs_returns[index] for index in chunk]))
    return _spearman(list(range(1, bins + 1)), medians)


def _mag_metrics(
    probas: Sequence[float],
    labels: Sequence[int],
    abs_returns: Sequence[float],
    *,
    threshold: float,
    tau: float | None,
) -> dict[str, Any]:
    """幅度头 test 指标：BSS / AUC / 五分位 Spearman / 覆盖率 / 低幅拦截精确率与召回率。

    「拦截」= ``p < τ``（R3 否决）；``lowvol`` = 真实 ``|ret| ≤ p70(train)``。
    另报 ``brier_model`` / ``brier_base`` / ``mean_p`` 绝对值，供 A0 复现性诊断对账。
    """
    bss, brier, positive_rate = _bss(probas, labels)
    brier_base = positive_rate * (1.0 - positive_rate)
    coverage = 0.0 if tau is None else _mean([1.0 if value >= tau else 0.0 for value in probas])
    blocked = {index for index, value in enumerate(probas) if tau is None or value < tau}
    low = {index for index, value in enumerate(abs_returns) if value <= threshold}
    hits = len(blocked & low)
    return {
        "bss": bss,
        "brier": brier,
        "brier_base": round(float(brier_base), 6),
        "mean_p": round(_mean([float(value) for value in probas]), 6),
        "auc": _auc(probas, labels),
        "q_spearman": _quintile_spearman(probas, abs_returns),
        "coverage": round(coverage, 6),
        "precision_lowvol": _rate(hits, len(blocked)),
        "recall_lowvol": _rate(hits, len(low)),
        "positive_rate": positive_rate,
        "n_test": len(probas),
        "trained": True,
        "reason": "ok",
    }


def _dir_metrics(
    labels: Sequence[int],
    probas_dir: Sequence[float],
    *,
    probas_mag: Sequence[float],
    tau: float | None,
) -> dict[str, Any]:
    """方向头指标：``p0`` = 方向代理全样本准确率；``p1`` = confirm 子集准确率。

    confirm = （幅度头 ≥ τ）且（方向头 ≥ ``DIR_CONFIRM_PROB``）；``p0`` 不训练、只统计，
    故「R3 是否改善方向」不需要额外基线组（SPEC §7 双头训练口径）。
    """
    total = len(labels)
    if not total:
        return {
            "n_test": 0,
            "p0": None,
            "p1": None,
            "p1_minus_p0": None,
            "dir_confirm_coverage": None,
            "trained": False,
            "reason": "no_dir_rows",
        }
    hits_all = sum(1 for label in labels if int(label) == 1)
    p0 = _rate(hits_all, total)
    confirm = [
        index
        for index, value in enumerate(probas_dir)
        if tau is not None and value >= DIR_CONFIRM_PROB and probas_mag[index] >= tau
    ]
    p1 = (
        _rate(sum(1 for index in confirm if int(labels[index]) == 1), len(confirm))
        if confirm
        else None
    )
    return {
        "n_test": total,
        "p0": p0,
        "p1": p1,
        "p1_minus_p0": None if p1 is None else round(float(p1) - float(p0), 6),
        "dir_confirm_coverage": _rate(len(confirm), total),
        "trained": True,
        "reason": "ok",
    }


def _mean_or_none(values: Iterable[Any]) -> float | None:
    """非 None 值取均值（全空 → None，避免把「没算出来」写成 0）。"""
    clean = [float(value) for value in values if value is not None]
    return round(_mean(clean), 6) if clean else None


def _empty_group_metrics(
    names: Sequence[str], mask_rate: Mapping[str, float], dropped: Sequence[str] = ()
) -> dict[str, Any]:
    """某组指标模板（未算出时全 None，禁止填 0 冒充结果）。"""
    return {
        "features_n": len(names),
        "dropped_columns": list(dropped),
        "tau": None,
        "bss": None,
        "brier": None,
        "brier_base": None,
        "mean_p": None,
        "auc": None,
        "q_spearman": None,
        "coverage": None,
        "precision_lowvol": None,
        "recall_lowvol": None,
        "positive_rate": None,
        "n_test": 0,
        "p0": None,
        "p1": None,
        "p1_minus_p0": None,
        "dir_confirm_coverage": None,
        "mask_rate": dict(mask_rate),
        "trained": False,
        "reason": "",
        "degraded": [],
    }


def _m1_reference(
    window_rows: Sequence[Mapping[str, Any]], *, embargo_days: int, calibrator_kind: str
) -> dict[str, Any]:
    """R1 同协议复算（直接调 ``m1_model.train_m1``，只换校准器种类）——A0 对账的对照列。

    报告 ``manifest.metrics``（test 段）里的 brier/正例率与
    ``bss = 1 − brier_m1_cal / brier_base``，以及 train 段 p70 阈值与切分行数，
    用于把 A0 与 R1 的差异拆成「样本文件 / 校准器 / 标签 / 切分」几项。
    """
    result = train_m1(
        list(window_rows),
        model_dir=None,
        min_events=MIN_EVENTS,
        embargo_days=embargo_days,
        label_horizon=LABEL_HORIZON,
        label_mode="mag",
        calibrator_kind=calibrator_kind,
    )
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    brier_cal = metrics.get("brier_m1_cal")
    brier_base = metrics.get("brier_base")
    bss = None
    if brier_cal is not None and brier_base:
        bss = round(1.0 - float(brier_cal) / float(brier_base), 6)
    return {
        "trained": bool(result.get("trained")),
        "reason": result.get("reason"),
        "calibrator": calibrator_kind,
        "bss": bss,
        "brier_model": brier_cal,
        "brier_base": brier_base,
        "mean_p": None,
        "positive_rate": (manifest.get("label_balance") or {}).get("test_up_rate"),
        "threshold": (manifest.get("label_derivation") or {}).get("threshold"),
        "data_window": manifest.get("data_window"),
        "hit_rate": metrics.get("hit_rate"),
    }


def _need_windows(count: int) -> int:
    """同向窗口数门槛：窗口数的 75% 取上整（4 窗 → 3 窗）。"""
    return max(1, math.ceil(VERDICT_WINDOW_RATIO * int(count)))


def _verdict_flags(
    by_window: Sequence[Mapping[str, Any]],
    groups: Sequence[str],
    *,
    dir_head_available: bool,
    sanity_passed: bool,
    dir_source: str = "none",
) -> dict[str, Any]:
    """按 SPEC §7 否决条件逐条算标记；**只给标记，不给总结论、不写 gate**。

    ``sanity_passed=False``（R1REF 未对齐登记基线）时把所有 ``pass`` 置 None 并标
    ``blocked_by``——不同构就不出 A1–A4 的结论。
    """
    flags: dict[str, Any] = {}

    def _series(group: str, key: str) -> list[float]:
        values: list[float] = []
        for entry in by_window:
            value = ((entry.get("groups") or {}).get(group) or {}).get(key)
            if value is not None:
                values.append(float(value))
        return values

    if "A0" in groups and "A3" in groups:
        # 只有两组 bss 都算出来的窗口才配对（按窗口配对，不用 zip 的位置假设）
        gains: list[float] = []
        for entry in by_window:
            bucket = entry.get("groups") or {}
            a0 = (bucket.get("A0") or {}).get("bss")
            a3 = (bucket.get("A3") or {}).get("bss")
            if a0 is None or a3 is None:
                continue
            gains.append((float(a3) - float(a0)) * 100.0)
        gain_mean = _mean_or_none(gains)
        wins = sum(1 for value in gains if value > 0)
        flags["a3_vs_a0_bss_gain_pp"] = {
            "value": gain_mean,
            "threshold_pp": VERDICT_BSS_GAIN_PP,
            "windows": len(gains),
            "windows_pass": wins,
            "need_windows": _need_windows(len(gains)) if gains else None,
            "pass": bool(
                gain_mean is not None
                and gain_mean >= VERDICT_BSS_GAIN_PP
                and wins >= _need_windows(len(gains))
            ),
            "condition": "A3 相对 A0 的 BSS 提升 ≥2pp 且 ≥3/4 窗同向",
        }
        covers = _series("A3", "coverage")
        coverage_pass_windows = sum(1 for value in covers if value >= VERDICT_COVERAGE_MIN)
        flags["a3_coverage"] = {
            "value": _mean_or_none(covers),
            "threshold": VERDICT_COVERAGE_MIN,
            "windows": len(covers),
            "windows_pass": coverage_pass_windows,
            "need_windows": _need_windows(len(covers)) if covers else None,
            "pass": bool(covers) and coverage_pass_windows >= _need_windows(len(covers)),
            "condition": "A3 拦后覆盖率 ≥40%（≥3/4 窗）",
        }

    if "A3" in groups and "A4" in groups:
        diffs: list[float] = []
        for entry in by_window:
            bucket = entry.get("groups") or {}
            a3 = (bucket.get("A3") or {}).get("bss")
            a4 = (bucket.get("A4") or {}).get("bss")
            if a3 is None or a4 is None:
                continue
            diffs.append((float(a4) - float(a3)) * 100.0)
        diff_mean = _mean_or_none(diffs)
        two_dim = diff_mean is not None and abs(diff_mean) < VERDICT_A4_A3_EPS_PP
        flags["a4_vs_a3_bss_diff_pp"] = {
            "value": diff_mean,
            "threshold_pp": VERDICT_A4_A3_EPS_PP,
            "windows": len(diffs),
            "pass": None if diff_mean is None else (not two_dim),
            "two_dim_only": two_dim,
            "note": "|A4−A3|<0.5pp → 实为两维（四维口径不成立）",
        }

    if "A3" in groups:
        gains_dir = [value * 100.0 for value in _series("A3", "p1_minus_p0")]
        covers_dir = _series("A3", "dir_confirm_coverage")
        dir_windows = sum(1 for value in gains_dir if value >= VERDICT_DIR_GAIN_PP)
        coverage_mean = _mean_or_none(covers_dir)
        flags["dir_head_p1_minus_p0"] = {
            "value_pp": _mean_or_none(gains_dir),
            "threshold_pp": VERDICT_DIR_GAIN_PP,
            "windows": len(gains_dir),
            "windows_pass": dir_windows,
            "need_windows": _need_windows(len(gains_dir)) if gains_dir else None,
            "coverage_mean": coverage_mean,
            "coverage_pass": bool(
                coverage_mean is not None and coverage_mean >= VERDICT_COVERAGE_MIN
            ),
            "pass": bool(
                dir_head_available
                and gains_dir
                and dir_windows >= _need_windows(len(gains_dir))
                and coverage_mean is not None
                and coverage_mean >= VERDICT_COVERAGE_MIN
            ),
            "condition": "p1−p0 ≥3pp 且 confirm 覆盖 ≥40%（≥3/4 窗）",
        }
        if not dir_head_available:
            flags["dir_head_p1_minus_p0"]["note"] = (
                "dir_source=none（方向头挂起，2026-12-23 用户裁决）→ 方向头整组 skip"
                if dir_source == "none"
                else "dir_source=sem 且数据缺失 → 方向头整组 skip"
            )

    if not sanity_passed:
        for flag in flags.values():
            if isinstance(flag, dict) and "pass" in flag:
                flag["pass"] = None
                flag["blocked_by"] = "sanity_r1ref_vs_baseline_fail"
        flags["note"] = (
            "对齐 sanity（R1REF 对登记基线 ±5pp）未过或未跑 R1REF → 不同构，不出 A1–A4 结论；"
            "先修口径（见 sanity/diagnostics）"
        )
    else:
        flags["note"] = "仅判定标记：本函数不自评 R3 通过、不写任何 gate=true；晋升仍须人工批准"
    return flags


def run_ablation(
    samples: Iterable[Mapping[str, Any]],
    supports_rows: Iterable[Mapping[str, Any]] | None,
    *,
    windows: int = 4,
    groups: Sequence[str] = ABLATION_GROUPS,
    dir_source: str = "none",
    seed: int = 42,
    embargo_days: int = EMBARGO_DAYS,
    trainer: HeadTrainer | None = None,
    p_mag_oof: Mapping[str, float] | None = None,
    min_train_events: int = MIN_TRAIN_EVENTS,
    calibrator: str = DEFAULT_CALIBRATOR,
) -> dict[str, Any]:
    """R3 四维辅证消融：A0–A4 × N 窗，双头（head_mag / head_dir），只产判定标记。

    流程（每窗每组）：先按 m1 口径过滤无标签行 → ``event_level_split`` 70/15/15 + embargo
    → train 段训练（isotonic 在 valid 拟合）→ valid 段选 τ（覆盖 ≥20% 且每笔净期望最大）
    → test 段一次性裁决。缺 ``p_mag_oof`` 的行整行剔除，``support`` 缺失只用 ``mask`` 表达，
    训练段常量列整列剔除（macro/micro 全 mask 时 A4 与 A3 结构等价）。

    参数
    ----
    samples: 事件样本行（同 ``event_samples_*.jsonl``）。
    supports_rows: ``materialize_supports`` 产物行（键 ``event_id + bucket``）。
    windows: 窗口数；4 窗口径与 ``qwen_eval_4window`` 一致（55/70/85/100% 事件前缀）。
    groups: 消融组（默认 A0–A4；可加 ``R1REF``＝对齐 sanity 参照组）。
    dir_source: ``none``（方向头挂起，默认）/ ``matrix``（``sign(matrix_score)``）/
        ``sem``（``sem_dir_oof``）。``none`` 时**不加**方向代理列、不算 ``p0/p1``。
    seed: LightGBM 随机种子（m1 同为 42）。
    embargo_days: 切分隔离带天数（m1 同为 5）。
    trainer: 可注入头训练器（测试用，避免慢）；None → m1 同协议的 LightGBM 实现。
    p_mag_oof: 可注入的 ``event_id → p_mag_oof``（测试/复算用）；None → 逐窗跑 R1。
    min_train_events: 窗内 train 事件下限（默认 200）；不足该窗标 ``insufficient`` 不硬跑。
    calibrator: 幅度头/方向头的校准器（``platt`` 默认，与 R1 基准同口径；``isotonic`` 对照）。
        只作用于 A0–A4/R1REF 的头训练；``p_mag_oof`` 列仍按 ``m1_model`` 现口径（isotonic）
        产出，避免同一列在 train/valid/test 之间出现校准口径漂移。

    返回
    ----
    ``{"dir_source", "groups", "metrics": {"by_window": [...]}, "sanity", "diagnostics",
       "verdict_flags", "degraded", "label": {...}}``；``verdict_flags`` 逐条给 ``pass``
    标记，**不含任何 ``gate=true``**；``sanity.passed=False`` 时所有 ``pass`` 置 None。
    ``sanity`` 为对齐口径：主判据 ``R1REF.bss`` vs ``config/r1_baseline.json``（±5pp），
    辅判据 ``A0 − R1REF``（加 ``p_mag_oof`` 的变化）只报告、不设门槛。

    异常：样本为空 / 字段不全 / ``dir_source`` 或组名非法 → ``ValueError``。
    """
    rows = [row for row in samples or [] if isinstance(row, Mapping)]
    if not rows:
        raise ValueError("empty_samples")
    valid, reason = validate_samples(rows)
    if not valid:
        raise ValueError(reason)
    if dir_source not in DIR_PROXY_COLUMNS:
        raise ValueError(f"invalid_dir_source:{dir_source}")
    calibrator_kind = str(calibrator).strip().lower()
    if calibrator_kind not in CALIBRATOR_CHOICES:
        raise ValueError(f"invalid_calibrator:{calibrator_kind}")
    selected = [str(group).strip().upper() for group in groups or ()]
    unknown = [group for group in selected if group not in GROUP_SUPPORT_DIMS]
    if not selected or unknown:
        raise ValueError(f"invalid_groups:{unknown or selected}")

    fractions = _window_fractions(windows)
    degraded: list[str] = []
    dir_head_available = True
    if dir_source == "none":
        # 2026-12-23 用户裁决：方向头挂起（SPEC §2.1），待 R2 落地再评。
        degraded.append("dir_head_suspended")
        dir_head_available = False
    elif dir_source == "sem" and not any(row.get("sem_dir_oof") is not None for row in rows):
        degraded.append("dir_source_sem_missing:head_dir_skipped")
        dir_head_available = False
    support_index = _index_supports(supports_rows)
    if not support_index[0]:
        degraded.append("supports_missing:四维整列按常量处理（训练段剪枝）")
    head_trainer = trainer or _lgb_head_trainer
    label_keys = _label_keys(LABEL_HORIZON, "mag")

    by_window: list[dict[str, Any]] = []
    threshold_by_window: list[float] = []
    sanity_rows: list[dict[str, Any]] = []
    aligned = R1REF_GROUP in selected
    if not aligned:
        degraded.append("sanity_alignment_skipped:R1REF_not_selected")
    for window in _window_slices(rows, fractions):
        window_degraded: list[str] = []
        # 1) 与 train_m1 同口径：先剔无标签行，再做切分（顺序不同会改切分边界）
        labeled_rows = [
            row for row in window["rows"] if any(row.get(key) is not None for key in label_keys)
        ]
        n_unlabeled = len(window["rows"]) - len(labeled_rows)
        if n_unlabeled:
            window_degraded.append(f"rows_without_label:{n_unlabeled}")
        split = event_level_split(labeled_rows, embargo_days=int(embargo_days))
        train_events = len({str(row.get("event_id") or "") for row in split["train"]})
        vocab = _vocab_from(split["train"])
        trajectory = {
            "window": int(window["window"]),
            "fraction": window["fraction"],
            "cutoff_ts": window["cutoff"].isoformat(),
            "n_rows": len(window["rows"]),
            "split": {
                "n_train": len(split["train"]),
                "n_valid": len(split["valid"]),
                "n_test": len(split["test"]),
                "n_train_events": train_events,
                "train_last_ts": _iso(split.get("train_last_ts")),
                "valid_first_ts": _iso(split.get("valid_first_ts")),
                "valid_last_ts": _iso(split.get("valid_last_ts")),
                "test_first_ts": _iso(split.get("test_first_ts")),
                "embargo_days": int(embargo_days),
            },
            "insufficient": False,
            "groups": {},
        }
        if train_events < int(min_train_events):
            trajectory["insufficient"] = True
            trajectory["degraded"] = window_degraded + [
                f"insufficient_train_events:{train_events}<{int(min_train_events)}"
            ]
            by_window.append(trajectory)
            degraded.append(f"window{window['window']}:insufficient_train_events:{train_events}")
            sanity_rows.append(
                _sanity_row(
                    int(window["window"]),
                    r1ref_bss=None,
                    a0_bss=None,
                    n_test=None,
                    dropped_no_pmag=_dropped_no_pmag(window_degraded),
                )
            )
            continue

        # 2) R1 概率列；缺 p_mag 的行整行剔除（禁止 0.5 填充）
        probabilities = _p_mag_by_event(
            labeled_rows,
            split=split,
            embargo_days=int(embargo_days),
            degraded=window_degraded,
            injected=p_mag_oof,
        )
        kept_rows, augmented = _augment_rows(
            labeled_rows,
            p_mag_by_event=probabilities,
            support_index=support_index,
            dir_source=dir_source,
            drop_no_pmag=True,
            degraded=window_degraded,
        )
        feature_by_row = {
            id(row): features for row, features in zip(kept_rows, augmented, strict=False)
        }
        segments: dict[str, dict[str, list[Any]]] = {}
        for name in ("train", "valid", "test"):
            segment_rows: list[Mapping[str, Any]] = []
            segment_features: list[dict[str, float]] = []
            for row in split[name]:
                features = feature_by_row.get(id(row))
                if features is None:  # 无 p_mag_oof → 已被整行剔除
                    continue
                segment_rows.append(row)
                segment_features.append(features)
            segments[name] = {"rows": segment_rows, "features": segment_features}
        if not (
            segments["train"]["rows"] and segments["valid"]["rows"] and segments["test"]["rows"]
        ):
            trajectory["insufficient"] = True
            trajectory["degraded"] = window_degraded + ["empty_segment_after_drop"]
            by_window.append(trajectory)
            degraded.append(f"window{window['window']}:empty_segment_after_drop")
            sanity_rows.append(
                _sanity_row(
                    int(window["window"]),
                    r1ref_bss=None,
                    a0_bss=None,
                    n_test=None,
                    dropped_no_pmag=_dropped_no_pmag(window_degraded),
                )
            )
            continue

        train_abs = [_abs_forward(row) or 0.0 for row in segments["train"]["rows"]]
        threshold = _percentile(train_abs, 0.70)
        threshold_by_window.append(round(float(threshold), 8))
        labels_mag = {
            name: [
                1 if (_abs_forward(row) or 0.0) > threshold else 0 for row in segments[name]["rows"]
            ]
            for name in segments
        }
        abs_returns = {
            name: [_abs_forward(row) or 0.0 for row in segments[name]["rows"]] for name in segments
        }
        costs = {
            name: [max(0.0, _to_float(row.get("close_cost"))) for row in segments[name]["rows"]]
            for name in segments
        }
        dir_proxy = (
            {
                name: [_dir_proxy_of(row, dir_source)[0] for row in segments[name]["rows"]]
                for name in segments
            }
            if dir_head_available
            else {}
        )
        augmented_all = augmented
        mask_rate_by_dim = {
            dim: _rate(
                sum(1 for item in augmented_all if item[f"mask_{dim}"] == 1.0),
                len(augmented_all),
            )
            for dim in AUX_DIMS
        }

        # 3) R1 同协议参考列（isotonic 为主，platt 用于定位「校准器口径」影响）
        m1_ref_isotonic = _m1_reference(
            labeled_rows, embargo_days=int(embargo_days), calibrator_kind="isotonic"
        )
        m1_ref_platt = _m1_reference(
            labeled_rows, embargo_days=int(embargo_days), calibrator_kind="platt"
        )
        reference_threshold = m1_ref_isotonic.get("threshold")
        label_match = (
            reference_threshold is not None
            and abs(float(reference_threshold) - float(threshold)) <= 1e-9
        )
        trajectory["diagnostics"] = {
            "label": {
                "p70_ablation": round(float(threshold), 8),
                "p70_m1_manifest": reference_threshold,
                "threshold_match": label_match,
                "forward_abs_positive_rate_train": round(
                    _mean([float(value) for value in labels_mag["train"]]), 6
                ),
                "forward_abs_positive_rate_test": round(
                    _mean([float(value) for value in labels_mag["test"]]), 6
                ),
                "m1_train_positive_rate": (
                    (m1_ref_isotonic.get("data_window") or {}).get("n_train")
                ),
            },
            "split": dict(trajectory["split"]),
            "hyperparams": {
                "objective": "binary",
                "num_boost_round(n_estimators)": 30,
                "learning_rate": 0.1,
                "num_leaves": 7,
                "min_data_in_leaf": 10,
                "feature_fraction": 0.9,
                "class_weight": "balanced（_balanced_weights，与 m1 同）",
                "seed": int(seed),
                "source": "m1_model.train_m1 同参（未调参）",
            },
            "calibration": {
                "kind": calibrator_kind,
                "fit_on": "valid",
                "early_stopping": False,
                "note": "照抄 m1：valid 只用于校准器与 τ，不参与 early stopping",
            },
            "vocab": {
                "scope": "train_segment",
                "n_categories": {key: len(value) for key, value in vocab.items()},
                "note": "m1_model.train_m1 用窗内行建 vocab；本轮按 SPEC §2.3 收紧为 train 段建",
            },
            "distribution": {
                "a0_mean_p_test": None,
                "a0_positive_rate_test": None,
                "a0_brier_model": None,
                "a0_brier_base": None,
                "m1_isotonic_brier_model": m1_ref_isotonic.get("brier_model"),
                "m1_isotonic_brier_base": m1_ref_isotonic.get("brier_base"),
                "m1_platt_brier_model": m1_ref_platt.get("brier_model"),
                "m1_platt_brier_base": m1_ref_platt.get("brier_base"),
            },
            "m1_reference": {
                "isotonic": m1_ref_isotonic,
                "platt": m1_ref_platt,
            },
            "dropped_rows": window_degraded,
        }

        group_metrics: dict[str, Any] = {}
        for group in selected:
            candidate_names = _group_feature_names(group, dir_source)
            matrix = {
                name: [
                    [features[column] for column in candidate_names]
                    for features in segments[name]["features"]
                ]
                for name in segments
            }
            kept_names, dropped_names, kept_index = _prune_constant_columns(
                candidate_names, matrix["train"]
            )
            group_mask_rate = {
                dim: mask_rate_by_dim.get(dim, 0.0) for dim in GROUP_SUPPORT_DIMS[group]
            }
            entry = _empty_group_metrics(kept_names, group_mask_rate, dropped_names)
            pruned = {
                name: [[row[index] for index in kept_index] for row in matrix[name]]
                for name in segments
            }
            if not kept_names:
                entry["reason"] = "all_columns_constant"
                entry["degraded"].append("all_columns_constant")
                group_metrics[group] = entry
                continue

            mag_outcome = _run_head(
                head_trainer,
                head="mag",
                group=group,
                window=int(window["window"]),
                feature_names=kept_names,
                seed=int(seed),
                calibrator=calibrator_kind,
                x_train=pruned["train"],
                y_train=labels_mag["train"],
                x_valid=pruned["valid"],
                y_valid=labels_mag["valid"],
                x_test=pruned["test"],
            )
            proba_mag_valid = mag_outcome.get("proba_valid")
            proba_mag_test = mag_outcome.get("proba_test")
            if (
                proba_mag_valid is None
                or proba_mag_test is None
                or len(proba_mag_valid) != len(pruned["valid"])
                or len(proba_mag_test) != len(pruned["test"])
            ):
                entry["reason"] = str(mag_outcome.get("reason") or "head_mag_failed")
                entry["degraded"].append(entry["reason"])
                group_metrics[group] = entry
                continue
            tau = _select_tau(
                [float(value) for value in proba_mag_valid],
                abs_returns["valid"],
                costs["valid"],
            )
            if tau is None:
                entry["degraded"].append("tau_not_found:coverage_floor")
            entry.update(
                _mag_metrics(
                    [float(value) for value in proba_mag_test],
                    labels_mag["test"],
                    abs_returns["test"],
                    threshold=threshold,
                    tau=tau,
                )
            )
            entry["tau"] = tau

            if dir_head_available:
                eligible = {
                    name: [index for index, value in enumerate(dir_proxy[name]) if value != 0]
                    for name in segments
                }
                y_dir = {
                    name: [
                        (
                            1
                            if dir_proxy[name][index]
                            * (_forward(segments[name]["rows"][index], LABEL_HORIZON) or 0.0)
                            > 0
                            else 0
                        )
                        for index in eligible[name]
                    ]
                    for name in segments
                }
                if not (eligible["train"] and eligible["valid"] and eligible["test"]):
                    entry["degraded"].append("head_dir:no_eligible_rows")
                else:
                    dir_outcome = _run_head(
                        head_trainer,
                        head="dir",
                        group=group,
                        window=int(window["window"]),
                        feature_names=kept_names,
                        seed=int(seed),
                        calibrator=calibrator_kind,
                        x_train=[pruned["train"][index] for index in eligible["train"]],
                        y_train=y_dir["train"],
                        x_valid=[pruned["valid"][index] for index in eligible["valid"]],
                        y_valid=y_dir["valid"],
                        x_test=[pruned["test"][index] for index in eligible["test"]],
                    )
                    proba_dir_test = dir_outcome.get("proba_test")
                    if proba_dir_test is None or len(proba_dir_test) != len(eligible["test"]):
                        entry["degraded"].append(
                            str(dir_outcome.get("reason") or "head_dir_failed")
                        )
                    else:
                        entry.update(
                            {
                                key: value
                                for key, value in _dir_metrics(
                                    y_dir["test"],
                                    [float(value) for value in proba_dir_test],
                                    probas_mag=[
                                        float(proba_mag_test[index]) for index in eligible["test"]
                                    ],
                                    tau=tau,
                                ).items()
                                if key in ("p0", "p1", "p1_minus_p0", "dir_confirm_coverage")
                            }
                        )
            group_metrics[group] = entry

        # 4) 对齐 sanity：R1REF（同一批 test 行上的 R1）对登记基线 ±5pp；A0 − R1REF 只报告
        sanity_rows.append(
            _sanity_row(
                int(window["window"]),
                r1ref_bss=(group_metrics.get(R1REF_GROUP) or {}).get("bss"),
                a0_bss=(group_metrics.get("A0") or {}).get("bss"),
                n_test=len(segments["test"]["rows"]),
                dropped_no_pmag=_dropped_no_pmag(window_degraded),
                m1_isotonic_bss=m1_ref_isotonic.get("bss"),
                m1_platt_bss=m1_ref_platt.get("bss"),
            )
        )
        a0_entry = group_metrics.get("A0") or {}
        trajectory["diagnostics"]["distribution"].update(
            {
                "a0_mean_p_test": a0_entry.get("mean_p"),
                "a0_positive_rate_test": a0_entry.get("positive_rate"),
                "a0_brier_model": a0_entry.get("brier"),
                "a0_brier_base": a0_entry.get("brier_base"),
            }
        )
        trajectory.update(
            {
                "n_events": int(window["events"]),
                "mag_threshold": round(float(threshold), 8),
                "mask_rate_by_dim": mask_rate_by_dim,
                "groups": group_metrics,
                "degraded": window_degraded,
            }
        )
        by_window.append(trajectory)
        degraded.extend(f"window{window['window']}:{item}" for item in window_degraded)

    aggregate: dict[str, Any] = {}
    for group in selected:
        entries = [(entry.get("groups") or {}).get(group) or {} for entry in by_window]
        aggregate[group] = {
            "windows": len(entries),
            "windows_trained": sum(1 for entry in entries if entry.get("bss") is not None),
            "features_n": sorted({int(entry.get("features_n") or 0) for entry in entries}),
            "bss_mean": _mean_or_none(entry.get("bss") for entry in entries),
            "auc_mean": _mean_or_none(entry.get("auc") for entry in entries),
            "q_spearman_mean": _mean_or_none(entry.get("q_spearman") for entry in entries),
            "coverage_mean": _mean_or_none(entry.get("coverage") for entry in entries),
            "p0_mean": _mean_or_none(entry.get("p0") for entry in entries),
            "p1_mean": _mean_or_none(entry.get("p1") for entry in entries),
            "p1_minus_p0_mean": _mean_or_none(entry.get("p1_minus_p0") for entry in entries),
            "dir_confirm_coverage_mean": _mean_or_none(
                entry.get("dir_confirm_coverage") for entry in entries
            ),
        }

    sanity_failures = [row for row in sanity_rows if row["pass"] is not True]
    sanity_passed = bool(sanity_rows) and not sanity_failures
    baseline_bss, baseline_source = _r1_baseline()
    sanity = {
        "mode": "aligned_r1ref" if aligned else "r1ref_missing",
        "reference_group": R1REF_GROUP if aligned else None,
        "r1_published_bss": list(baseline_bss),
        "tolerance_pp": SANITY_TOLERANCE_PP,
        "source": baseline_source,
        "by_window": sanity_rows,
        "passed": sanity_passed,
        "note": (
            "R1REF（仅 FEATURE_NAMES、R1REF.test 行 = A0.test 行）落进登记基线 BSS ±5pp → 同构，"
            "可继续解读 A1–A4；A0−R1REF 为辅判据，只报告不设门槛"
            if sanity_passed
            else (
                "本轮未选 R1REF → 无法做对齐 sanity（--ablation 须含 R1REF），不出 A1–A4 结论"
                if not aligned
                else "R1REF 未落进登记基线 ±5pp → 不同构，A1–A4 结论一律不出；先修口径"
            )
        ),
        "failed_windows": [row["window"] for row in sanity_failures],
    }

    return {
        "schema": SCHEMA,
        "ring": "R3",
        "mode": "ablation",
        "domain": DOMAIN,
        "dir_source": dir_source,
        "windows": int(windows),
        "fractions": [round(float(value), 4) for value in fractions],
        "groups": selected,
        "seed": int(seed),
        "embargo_days": int(embargo_days),
        "calibrator": calibrator_kind,
        "p_mag_calibrator": "isotonic",
        "trainer": (
            "injected" if trainer is not None else f"lightgbm+{calibrator_kind}(m1_protocol)"
        ),
        "p_mag_source": (
            "injected" if p_mag_oof is not None else "r1_oof(train)+r1_full(valid/test)"
        ),
        "label": {
            "head_mag": f"1{{|forward_return_{LABEL_HORIZON}| > p70(train)}}",
            "head_dir": "1{sign(dir_proxy)*forward_return_24h > 0}（仅 dir_proxy≠0 的行）",
            "horizon": LABEL_HORIZON,
            "threshold_by_window": threshold_by_window,
            "threshold_source": "train_split_p70_per_window",
            "threshold_grain": "row",
        },
        "features": {
            "group_feature_names": {
                group: _group_feature_names(group, dir_source) for group in selected
            },
            "base_feature_count": len(FEATURE_NAMES),
            "mask_rate_by_dim": {
                dim: _mean_or_none(
                    ((entry.get("mask_rate_by_dim") or {}).get(dim)) for entry in by_window
                )
                for dim in AUX_DIMS
            },
            "missing_policy": "support 缺失取 NaN + mask 列；训练段常量列剪枝；p_mag 缺失整行剔除",
        },
        "metrics": {"primary": "bss", "by_window": by_window, "aggregate": aggregate},
        "sanity": sanity,
        "diagnostics": {
            "r1_reference_config": {
                "label_mode": "mag",
                "published_samples": "ml_data/event_samples_365d_ev_micro.jsonl",
                "published_calibrator": "platt",
                "published_windows": "55/70/85/100%",
                "note": "m1_reference 列 = 用当前样本文件跑 train_m1(label_mode=mag) 的同协议复算",
            }
        },
        "verdict_flags": _verdict_flags(
            by_window,
            selected,
            dir_head_available=dir_head_available,
            sanity_passed=sanity_passed,
            dir_source=dir_source,
        ),
        "gate": {"shadow_allowed": False, "live_allowed": False, "note": R3_GATE_NOTE},
        "degraded": degraded,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _r1_baseline_data() -> dict[str, Any]:
    """读 ``config/r1_baseline.json``；不可读/非对象 → ``{}``（不臆造基线）。"""
    try:
        data = json.loads(R1_BASELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _r1_baseline() -> tuple[tuple[float, ...], str]:
    """从 ``config/r1_baseline.json`` 取逐窗 BSS（SSoT）；不可读才回落旧常量并标注来源。"""
    data = _r1_baseline_data()
    rows = sorted(
        (
            row
            for row in (data.get("by_window") or [])
            if isinstance(row, Mapping) and row.get("bss") is not None
        ),
        key=lambda row: int(row.get("window") or 0),
    )
    values = tuple(float(row["bss"]) for row in rows)
    if not values:
        return R1_FALLBACK_BSS, "fallback:config/r1_baseline.json 不可读，回落 p03_mag 旧常量"
    return values, (
        f"config/r1_baseline.json（schema={data.get('schema')}，"
        f"samples={data.get('samples')}，calibrator={data.get('calibrator')}，"
        f"raw_output={data.get('raw_output')}）"
    )


def _baseline_n_test(window: int) -> int | None:
    """登记基线第 ``window`` 窗的 test 行数（缺失 → None，供行集合对齐核对）。"""
    for row in _r1_baseline_data().get("by_window") or []:
        if isinstance(row, Mapping) and int(row.get("window") or 0) == int(window):
            value = row.get("n_test")
            return None if value is None else int(value)
    return None


def _dropped_no_pmag(degraded: Sequence[str]) -> int | None:
    """从 ``degraded`` 里取 ``dropped_no_pmag`` 计数（没有该条 → None，不填 0）。"""
    for item in degraded:
        text = str(item)
        if text.startswith("dropped_no_pmag:"):
            try:
                return int(text.split(":", 1)[1])
            except (IndexError, ValueError):
                return None
    return None


def _sanity_row(
    window: int,
    *,
    r1ref_bss: float | None,
    a0_bss: float | None,
    n_test: int | None,
    dropped_no_pmag: int | None,
    m1_isotonic_bss: float | None = None,
    m1_platt_bss: float | None = None,
) -> dict[str, Any]:
    """对齐 sanity 的单窗行：主判据 ``r1ref_bss`` vs 登记基线，辅判据 ``A0 − R1REF`` 只报告。"""
    baseline = _published_bss(int(window))
    delta_pp = (
        None
        if (r1ref_bss is None or baseline is None)
        else (float(r1ref_bss) - float(baseline)) * 100.0
    )
    aux_pp = (
        None
        if (a0_bss is None or r1ref_bss is None)
        else (float(a0_bss) - float(r1ref_bss)) * 100.0
    )
    return {
        "window": int(window),
        "r1ref_bss": r1ref_bss,
        "baseline_bss": baseline,
        "delta_pp": None if delta_pp is None else round(delta_pp, 4),
        "pass": None if delta_pp is None else abs(delta_pp) <= SANITY_TOLERANCE_PP,
        "a0_bss": a0_bss,
        "a0_minus_r1ref_pp": None if aux_pp is None else round(aux_pp, 4),
        "row_alignment": {
            "n_test": n_test,
            "baseline_n_test": _baseline_n_test(int(window)),
            "dropped_no_pmag": dropped_no_pmag,
        },
        "m1_isotonic_bss": m1_isotonic_bss,
        "m1_platt_bss": m1_platt_bss,
    }


def _published_bss(window: int) -> float | None:
    """R1 基线第 ``window`` 窗的 BSS（1-based）；越界返回 None（不臆造）。"""
    values, _ = _r1_baseline()
    index = int(window) - 1
    if 0 <= index < len(values):
        return values[index]
    return None


def _iso(value: Any) -> str | None:
    """datetime → ISO 字符串（None 原样返回，供 split 边界展示）。"""
    return value.isoformat() if isinstance(value, datetime) else None


def _load_samples(path: Path) -> list[dict]:
    """逐行读 JSONL；坏行跳过（不造数据、不补值）。"""
    samples: list[dict] = []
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
                samples.append(item)
    return samples


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _run_materialize_supports(args: argparse.Namespace) -> int:
    """``--materialize-supports`` 分支：分块物化四维 support 并打印统计 JSON。

    分块口径（**必须**，避免中途失败全丢）：先按 ``(bucket, 时刻, event_id)`` **全局**升序，
    再按 ``--chunk-rows``（默认 5000）切块；每块算完立刻 append + flush 到产物文件。
    全局先排序是为了保证块内排序与全局一致——缓存是「用过去填未来」的单向复用，
    只有跨块也保持时间升序才不会把后一时刻的值回填给更早的事件（严格 PIT）。
    """
    tag = str(args.tag or "").strip()
    if not tag:
        print("[three_ring] --materialize-supports 需要 --tag", file=sys.stderr)
        return 2
    samples_path = Path(args.samples)
    limit = int(getattr(args, "limit", 0) or 0)
    chunk_rows = max(
        1, int(getattr(args, "chunk_rows", SUPPORT_WRITE_CHUNK) or SUPPORT_WRITE_CHUNK)
    )
    out_name = (
        f"aux_supports_{tag}.jsonl" if limit <= 0 else f"aux_supports_{tag}_limit{limit}.jsonl"
    )
    out_path = ML_DATA_DIR / out_name
    if args.dry_run:
        print("[three_ring] dry-run 计划 materialize-supports")
        print(
            f"  samples={samples_path} exists={samples_path.is_file()} tag={tag} "
            f"limit={limit} chunk_rows={chunk_rows}"
        )
        print(f"  将写：{out_path}（新文件，不覆盖既有 event_samples_*）")
        print("  不计算、不写盘")
        return 0
    if out_path.exists():
        print(f"[three_ring] 已存在：{out_path}，不覆盖")
        return 0
    if not samples_path.is_file():
        print(f"[three_ring] 样本缺失：{samples_path}", file=sys.stderr)
        return 2
    samples = _load_samples(samples_path)
    if not samples:
        print(f"[three_ring] 样本为空：{samples_path}", file=sys.stderr)
        return 2
    if limit > 0:
        samples = samples[:limit]

    started = time.time()
    planned = sorted(
        samples,
        key=lambda row: (
            _bar_bucket(row),
            _parse_ts(row.get("ts")) or datetime.min.replace(tzinfo=timezone.utc),
            str(row.get("event_id") or ""),
        ),
    )
    bars_map, missing_buckets = _load_bars_by_bucket()
    memo: dict[tuple[str, str], dict[str, Any]] = {}
    all_rows: list[dict[str, Any]] = []
    ML_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for start in range(0, len(planned), chunk_rows):
            chunk = planned[start : start + chunk_rows]
            result = materialize_supports(chunk, tag=tag, bars_by_bucket=bars_map, cache=memo)
            for row in result["rows"]:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            all_rows.extend(result["rows"])
            print(
                f"[three_ring] 已写 {len(all_rows)}/{len(planned)} 行"
                f"（unique_keys={len(memo)}，{round(time.time() - started, 1)}s）",
                file=sys.stderr,
            )
    stats = _support_stats(
        all_rows, tag=tag, n_unique_keys=len(memo), missing_buckets=missing_buckets
    )
    stats["elapsed_s"] = round(time.time() - started, 2)
    stats["chunk_rows"] = chunk_rows
    stats["limit"] = limit
    stats["out"] = str(out_path)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"[three_ring] 产物：{out_path}", file=sys.stderr)
    return 0


def _run_ablation(args: argparse.Namespace) -> int:
    """``--ablation`` 分支：R3 消融 A0–A4 × N 窗，产物落 ``runtime/runs/r3_ablation_*.json``。"""
    started = time.time()
    groups = [item.strip().upper() for item in str(args.ablation).split(",") if item.strip()]
    unknown = [group for group in groups if group not in GROUP_SUPPORT_DIMS]
    if not groups or unknown:
        print(f"[three_ring] 未知消融组：{unknown or groups}", file=sys.stderr)
        return 2
    dir_source = str(args.dir_source).strip().lower()
    if dir_source not in DIR_PROXY_COLUMNS:
        print(f"[three_ring] --dir-source 只支持 {list(DIR_PROXY_COLUMNS)}", file=sys.stderr)
        return 2

    samples_path = Path(args.samples)
    supports_path = Path(args.supports) if args.supports else None
    out_dir = Path(args.out)
    run_id = (
        f"{_utc_stamp()}-r3-ablation-{len(groups)}g-{int(args.windows)}w-"
        f"{dir_source}-{str(args.calibrator)}"
    )
    out_path = out_dir / f"r3_ablation_{run_id}.json"

    if args.dry_run:
        print(f"[three_ring] dry-run 计划 run_id={run_id}")
        print(
            f"  ablation={groups} windows={int(args.windows)} dir_source={dir_source} "
            f"calibrator={args.calibrator} seed={int(args.seed)} embargo_days={int(args.embargo_days)}"
        )
        print(f"  samples={samples_path} exists={samples_path.is_file()}")
        print(
            f"  supports={supports_path} "
            f"exists={supports_path.is_file() if supports_path else None}"
        )
        print(f"  窗比例={_window_fractions(int(args.windows))}（与 qwen_eval_4window 同口径）")
        print(f"  将写：{out_path}（r3 消融：dir_source/groups/metrics.by_window/verdict_flags）")
        print("  不训练、不写盘")
        return 0

    if out_path.exists():
        print(f"[three_ring] 已存在：{out_path}，不覆盖")
        return 0
    if not samples_path.is_file():
        print(f"[three_ring] 样本缺失：{samples_path}", file=sys.stderr)
        return 2
    samples = _load_samples(samples_path)
    if not samples:
        print(f"[three_ring] 样本为空：{samples_path}", file=sys.stderr)
        return 2
    supports_rows: list[dict] = []
    if supports_path is not None:
        if supports_path.is_file():
            supports_rows = _load_samples(supports_path)
        else:
            print(f"[three_ring] supports 缺失（按中性值降级）：{supports_path}", file=sys.stderr)

    try:
        payload = run_ablation(
            samples,
            supports_rows,
            windows=int(args.windows),
            groups=groups,
            dir_source=dir_source,
            seed=int(args.seed),
            embargo_days=int(args.embargo_days),
            calibrator=str(args.calibrator),
        )
    except ValueError as exc:
        print(f"[three_ring] 拒绝消融：{exc}", file=sys.stderr)
        return 2

    payload["run_id"] = run_id
    payload["samples"] = str(samples_path)
    payload["supports"] = str(supports_path) if supports_path else None
    payload["elapsed_s"] = round(time.time() - started, 2)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    sanity = payload.get("sanity") or {}
    print(
        f"[three_ring] sanity(mode={sanity.get('mode')}, R1REF vs baseline "
        f"±{sanity.get('tolerance_pp')}pp) passed={sanity.get('passed')} "
        f"failed_windows={sanity.get('failed_windows')}"
    )
    for row in sanity.get("by_window") or []:
        align = row.get("row_alignment") or {}
        print(
            f"  W{row['window']} r1ref_bss={row['r1ref_bss']} baseline={row['baseline_bss']} "
            f"delta_pp={row['delta_pp']} pass={row['pass']} "
            f"a0_bss={row['a0_bss']} a0-r1ref_pp={row.get('a0_minus_r1ref_pp')} "
            f"n_test={align.get('n_test')} baseline_n_test={align.get('baseline_n_test')} "
            f"dropped_no_pmag={align.get('dropped_no_pmag')} "
            f"m1_iso={row.get('m1_isotonic_bss')} m1_platt={row.get('m1_platt_bss')}"
        )
    for entry in payload["metrics"]["by_window"] or []:
        diag = entry.get("diagnostics") or {}
        if not diag:
            print(f"  W{entry['window']} insufficient（train 事件不足，未训练）")
            continue
        label = diag.get("label") or {}
        split = diag.get("split") or {}
        dist = diag.get("distribution") or {}
        print(
            f"  W{entry['window']} p70={label.get('p70_ablation')} "
            f"m1_p70={label.get('p70_m1_manifest')} threshold_match={label.get('threshold_match')} "
            f"train/valid/test={split.get('n_train')}/{split.get('n_valid')}/{split.get('n_test')} "
            f"train_events={split.get('n_train_events')} "
            f"pos_test={dist.get('a0_positive_rate_test')} mean_p={dist.get('a0_mean_p_test')} "
            f"brier={dist.get('a0_brier_model')} brier_base={dist.get('a0_brier_base')}"
        )
    for group, item in (payload["metrics"]["aggregate"] or {}).items():
        print(
            f"[three_ring] {group} bss_mean={item['bss_mean']} "
            f"q_spearman_mean={item['q_spearman_mean']} coverage_mean={item['coverage_mean']} "
            f"p1_minus_p0_mean={item['p1_minus_p0_mean']}"
        )
    for name, flag in (payload["verdict_flags"] or {}).items():
        if isinstance(flag, dict):
            value = flag.get("value") if flag.get("value") is not None else flag.get("value_pp")
            print(f"[three_ring] flag {name}: pass={flag.get('pass')} value={value}")
    print(f"[three_ring] 产物：{out_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """模块入口：``python3 -m event_driven.three_ring --rings R1 ...``。"""
    parser = argparse.ArgumentParser(description="29 三环训练入口（R1 OOF / 四维物化 / R3 消融）")
    parser.add_argument("--rings", default="R1", help="环列表，逗号分隔；--rings 本轮只支持 R1")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--n-folds", type=int, default=4)
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--min-events", type=int, default=MIN_EVENTS)
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="runtime/runs 目录")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不训练不写盘")
    parser.add_argument(
        "--materialize-supports",
        action="store_true",
        help="物化四维 support 到 ml_data/aux_supports_<tag>.jsonl（PLAN T4）",
    )
    parser.add_argument("--tag", default="", help="产物标签（--materialize-supports 必填）")
    parser.add_argument(
        "--ablation", default="", help="R3 消融组，逗号分隔：A0,A1,...,A4（PLAN T5）"
    )
    parser.add_argument(
        "--windows", type=int, default=4, help="消融窗口数（默认 4，口径同 qwen_eval_4window）"
    )
    parser.add_argument(
        "--dir-source",
        default="none",
        choices=list(DIR_PROXY_COLUMNS),
        help="方向代理来源：none=方向头挂起（默认，2026-12-23 用户裁决）/ "
        "matrix=sign(matrix_score) / sem=sem_dir_oof",
    )
    parser.add_argument(
        "--supports", default="", help="四维 support 物化产物（ml_data/aux_supports_*.jsonl）"
    )
    parser.add_argument(
        "--calibrator",
        default=DEFAULT_CALIBRATOR,
        choices=list(CALIBRATOR_CHOICES),
        help=(
            "消融头校准器（默认 platt，与 R1 基准 config/r1_baseline.json 同口径；"
            "isotonic 保留作对照）"
        ),
    )
    parser.add_argument(
        "--samples-tag",
        default="",
        help=(
            "R1 OOF 产物标签：给了就落 ml_data/aux_p_mag_oof_<tag>.jsonl"
            "（不给则用 run_id，保持旧行为）"
        ),
    )
    parser.add_argument(
        "--chunk-rows",
        type=int,
        default=SUPPORT_WRITE_CHUNK,
        help="--materialize-supports 的分块写盘行数（默认 5000，每块 flush 一次）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="--materialize-supports 只跑前 N 行（冒烟用，产物落 *_limit<N>.jsonl）",
    )
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    if args.materialize_supports:
        return _run_materialize_supports(args)
    if str(args.ablation).strip():
        return _run_ablation(args)

    rings = [item.strip().upper() for item in str(args.rings).split(",") if item.strip()]
    unsupported = [item for item in rings if item not in SUPPORTED_RINGS]
    if not rings or unsupported:
        print(
            f"[three_ring] 本轮只支持 {list(SUPPORTED_RINGS)}，收到 {rings}",
            file=sys.stderr,
        )
        return 2

    samples_path = Path(args.samples)
    out_dir = Path(args.out)
    samples_tag = str(getattr(args, "samples_tag", "") or "").strip()
    run_id = f"{_utc_stamp()}-r1-{int(args.n_folds)}f"
    if samples_tag:
        run_id = f"{run_id}-{samples_tag}"
    ring_path = out_dir / f"r1_{run_id}.json"
    oof_name = f"aux_p_mag_oof_{samples_tag or run_id}.jsonl"
    oof_path = ML_DATA_DIR / oof_name

    if args.dry_run:
        print(f"[three_ring] dry-run 计划 run_id={run_id}")
        print(f"  rings={rings} samples={samples_path} exists={samples_path.is_file()}")
        print(
            f"  n_folds={int(args.n_folds)} embargo_days={int(args.embargo_days)} "
            f"min_events={int(args.min_events)} label_mode=mag"
        )
        print(f"  将写：{ring_path}（{SCHEMA}）+ {oof_path}")
        print("  不训练、不写盘")
        return 0

    if ring_path.exists() or oof_path.exists():
        print(f"[three_ring] 已存在：{ring_path} / {oof_path}，不覆盖")
        return 0
    if not samples_path.is_file():
        print(f"[three_ring] 样本缺失：{samples_path}", file=sys.stderr)
        return 2
    samples = _load_samples(samples_path)
    if not samples:
        print(f"[three_ring] 样本为空：{samples_path}", file=sys.stderr)
        return 2

    try:
        oof = r1_oof(
            samples,
            label_mode="mag",
            n_folds=int(args.n_folds),
            embargo_days=int(args.embargo_days),
            min_events=int(args.min_events),
        )
    except ValueError as exc:
        print(f"[three_ring] 拒绝训练：{exc}", file=sys.stderr)
        return 2

    # ring_output.v1 落盘
    ring_output = build_ring_output(oof, run_id=run_id, samples_path=str(samples_path))
    ring_output["artifact_uri"] = f"ml_data/{oof_name}"

    out_dir.mkdir(parents=True, exist_ok=True)
    ML_DATA_DIR.mkdir(parents=True, exist_ok=True)
    ring_path.write_text(json.dumps(ring_output, ensure_ascii=False, indent=2), encoding="utf-8")
    with oof_path.open("w", encoding="utf-8") as handle:
        for event_id, probability in oof["p_mag_oof"].items():
            handle.write(
                json.dumps(
                    {
                        "event_id": event_id,
                        "p_mag_oof": probability,
                        "label": oof["label_by_event"].get(event_id),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

    print(
        f"[three_ring] run_id={run_id} n_events={oof['n_events']} "
        f"n_oof={len(oof['p_mag_oof'])} dropped={oof['dropped']} "
        f"bss={ring_output['metrics']['value']}"
    )
    print(f"  产物：{ring_path} + {oof_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
