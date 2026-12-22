"""source_features — 来源门四维特征（importance / credibility / source_count / actor）。

背景（DIAGNOSIS-29-M1 §3.3）
    29 域已有完整的来源可信度体系（``event_tag.compute_credibility`` +
    ``news_event_source`` 的 tier5 来源门），但 M1 的 43 维特征里**一维都没有**，
    等于把「谁说的、多可信、几家媒体」全部丢掉。

口径（严格 as_of = 事件时点 t0）
    * ``src_importance``        importance / 100（0..1）
    * ``src_credibility``       credibility（0..1，缺失 0）
    * ``src_source_count_log``  log1p(source_count)（1 → 0.693，2 → 1.099）
    * ``src_actor_known``       actor 是否已知（0/1）

硬边界：
    * 只用事件自身字段，不读价格/未来数据；
    * **缺失一律落中性 0**，不做「按 event_type 推断 actor」之类的臆造
      （2026-12-01 已验证：标题派生 actor 与 event_type_code |r|≈0.51-0.58，
      Δimprovement 均值 -0.0157，属负向决策）；
    * 训练侧逐样本行取；线上侧按桶内 ``event_ids`` 聚合（见
      ``aggregate_source_features``）。
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping

__all__ = [
    "NEUTRAL_VALUES",
    "SOURCE_FEATURE_NAMES",
    "aggregate_source_features",
    "extract_source_features",
]

SOURCE_FEATURE_NAMES: tuple[str, ...] = (
    "src_importance",
    "src_credibility",
    "src_source_count_log",
    "src_actor_known",
)
NEUTRAL_VALUES: dict[str, float] = dict.fromkeys(SOURCE_FEATURE_NAMES, 0.0)


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def extract_source_features(event: Mapping[str, Any]) -> dict[str, float]:
    """单事件 → 四维来源特征；缺失保持中性 0。"""
    row = event if isinstance(event, Mapping) else {}
    out = dict(NEUTRAL_VALUES)

    importance = _to_float(row.get("importance"))
    if importance is not None:
        out["src_importance"] = max(0.0, min(1.0, importance / 100.0))

    credibility = _to_float(row.get("credibility"))
    if credibility is not None:
        out["src_credibility"] = max(0.0, min(1.0, credibility))

    source_count = _to_float(row.get("source_count"))
    if source_count is not None and source_count >= 0:
        out["src_source_count_log"] = math.log1p(source_count)

    actor = row.get("actor")
    if isinstance(row.get("tags"), Mapping):
        actor = actor or row["tags"].get("actor")
    out["src_actor_known"] = 1.0 if actor else 0.0
    return out


def aggregate_source_features(
    events: Iterable[Mapping[str, Any]],
) -> dict[str, float]:
    """桶内多事件 → 四维来源特征（强度取 max，来源数取 max，actor 取 any）。"""
    out = dict(NEUTRAL_VALUES)
    seen = False
    for event in events or []:
        if not isinstance(event, Mapping):
            continue
        seen = True
        item = extract_source_features(event)
        for name in SOURCE_FEATURE_NAMES:
            out[name] = max(out[name], item[name])
    if not seen:
        return dict(NEUTRAL_VALUES)
    return out
