"""news_event_source — 新闻轨道（news_shock）方向聚合与情绪回写。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.1 / §5.2
依赖: event_driven.event_asset_matrix（事件 → 敞口桶方向）

职责：
    1. 读 39 的 ``hot_news.json``（``top``）或同类 items；
    2. 按 ``scope`` 与事件矩阵把新闻聚合为"每个敞口桶一个方向 + 脉冲强度"；
    3. 产出 ``news_sentiment_score``（[0,1]），供宏观轨 news 维回写；
    4. 噪声/作用域/降级全部显式化，缺失数据 FAIL-OPEN 为中性。

口径（§5.1）：
    w_i    = (importance/100) × corroboration
    s_i(c) = sign_i(c) / 2
    S_c    = Σ(w_i·s_i) / Σ(w_i)      # sign=0 的桶不进入分母
    heat_c = min(1, Σ(w_i) / HEAT_REF)
    S0_c   = |S_c| × heat_c
    direction: |S| > 0.15 才判 long/short，否则 neutral

硬边界：本模块只产出方向/强度，不含任何开仓或仓位语义。
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .event_asset_matrix import (
    EXPOSURE_BUCKETS,
    bucket_of,
    canonical_event_type,
    infer_sub_type,
    is_tighten_only,
)
from .event_tag import EventTag, build_event_tag
from .regime_matrix import regime_class_directions, regime_sign
from .sector_map import aggregate_sector_signals

__all__ = [
    "DIRECTION_EPS",
    "HEAT_REF",
    "MIN_CORROBORATION",
    "MIN_IMPORTANCE",
    "NewsEventSource",
    "NewsTarget",
    "NewsTrack",
    "default_hot_news_path",
]

DIRECTION_EPS = 0.15
HEAT_REF = 3.0
# G-04：政策事件类型（驱动政策底→市场底冷却钟）
_POLICY_EVENT_TYPES = frozenset({"policy_support", "policy_tightening"})
MIN_IMPORTANCE = 60.0
MIN_CORROBORATION = 0.815
DEFAULT_WINDOW_H = 24

_CORROBORATION_BY_SOURCE_COUNT = {1: 0.5, 2: 0.815}


@dataclass(frozen=True)
class NewsTarget:
    """单个敞口桶的聚合结果（VetoState.targets 的初值）。

    除方向/强度外，携带事件四要素（G-01）：
        actor / surprise / credibility / capacity / quality / tighten_only / tag_notes
    旧调用方可不传这些字段（默认 None/False），行为与接线前一致。
    """

    asset_class: str
    direction: str
    strength: float
    score: float
    heat: float
    symbols: tuple[str, ...] = ()
    event_ids: tuple[str, ...] = ()
    actor: str | None = None
    surprise: float | None = None
    credibility: float | None = None
    capacity: float | None = None
    quality: float | None = None
    tighten_only: bool = False
    tag_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class NewsTrack:
    """一次新闻聚合的完整输出。"""

    targets: dict[str, NewsTarget] = field(default_factory=dict)
    symbol_hits: dict[str, int] = field(default_factory=dict)
    sentiment_score: float = 0.5
    as_of: str = ""
    degraded: bool = False
    degraded_reason: str = ""
    tighten_event_ids: tuple[str, ...] = ()
    # G-04：本窗口内出现的政策事件 canonical 类型（policy_support/policy_tightening）
    policy_event_types: tuple[str, ...] = ()
    # 赛道层（SPEC-29 赛道层事件禁开 §4）：候选目标，阈值由 runner 决定
    sector_targets: tuple[dict, ...] = ()
    symbol_targets: tuple[dict, ...] = ()
    # 真实新闻元数据：event_id → {title/event_type/sub_type/importance/published_at/source_count}
    # 只供状态审计与飞书预警展示，不参与方向/强度计算。
    event_meta: dict[str, dict] = field(default_factory=dict)


def default_hot_news_path() -> Path:
    """仓库内 39 域热榜默认路径。"""
    return Path(__file__).resolve().parents[2] / "39-金融语义蒸馏系统" / "hot_news.json"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _optional_float(value: Any, default: float | None = None) -> float | None:
    """数值字段容错解析；缺失/非法回退 default（不臆造）。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return default


def _accumulate_tag(
    rollup_by_bucket: dict[str, dict], bucket: str, weight: float, tag: EventTag
) -> None:
    """按事件权重把四维累计到类别（供聚合；只调强度不改方向）。"""
    rollup = rollup_by_bucket.get(bucket)
    if rollup is None:
        rollup = {
            "weight": 0.0,
            "credibility": 0.0,
            "capacity": 0.0,
            "quality": 0.0,
            "surprise_sum": 0.0,
            "surprise_weight": 0.0,
            "actor": None,
            "actor_weight": -1.0,
            "tighten_only": False,
            "notes": set(),
        }
        rollup_by_bucket[bucket] = rollup
    rollup["weight"] += weight
    rollup["credibility"] += weight * tag.credibility
    rollup["capacity"] += weight * tag.capacity
    rollup["quality"] += weight * tag.quality
    if tag.surprise is not None:
        rollup["surprise_sum"] += weight * tag.surprise
        rollup["surprise_weight"] += weight
    if weight > rollup["actor_weight"]:
        rollup["actor_weight"] = weight
        rollup["actor"] = tag.actor
    if tag.tighten_only:
        rollup["tighten_only"] = True
    rollup["notes"].update(tag.notes)


def _corroboration(item: dict) -> float:
    parts = item.get("parts") or {}
    value = parts.get("corroboration")
    if isinstance(value, (int, float)):
        return float(value)
    source_count = item.get("source_count")
    if isinstance(source_count, int):
        if source_count >= 3:
            return 1.0
        return _CORROBORATION_BY_SOURCE_COUNT.get(source_count, 0.5)
    return 0.5


class NewsEventSource:
    """新闻 → 方向/强度聚合器（无状态，可复用）。"""

    def __init__(
        self,
        hot_news_path: str | Path | None = None,
        *,
        window_h: float = DEFAULT_WINDOW_H,
        min_importance: float = MIN_IMPORTANCE,
        min_corroboration: float = MIN_CORROBORATION,
        heat_ref: float = HEAT_REF,
        regime_provider: Callable[[Any], dict] | None = None,
    ) -> None:
        self.hot_news_path = Path(hot_news_path) if hot_news_path else default_hot_news_path()
        self.window_h = float(window_h)
        self.min_importance = float(min_importance)
        self.min_corroboration = float(min_corroboration)
        self.heat_ref = float(heat_ref) if heat_ref > 0 else HEAT_REF
        self.regime_provider = regime_provider

    # ---------------------------------------------------------- 对外入口

    def load(self, *, now: datetime | None = None) -> NewsTrack:
        """读文件并聚合；文件缺失/损坏 → degraded + 中性。"""
        moment = now or datetime.now(timezone.utc)
        try:
            payload = json.loads(self.hot_news_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return NewsTrack(
                sentiment_score=0.5,
                as_of=moment.isoformat(),
                degraded=True,
                degraded_reason=f"hot_news_unavailable: {exc.__class__.__name__}",
            )
        return self.aggregate(_items_of(payload), now=moment)

    def aggregate(self, items: Iterable[dict], *, now: datetime | None = None) -> NewsTrack:
        """对一组新闻条目做聚合（window/importance/corroboration 过滤在此生效）。"""
        moment = now or datetime.now(timezone.utc)
        regime_context = self._regime_context(moment)

        items_list = [item for item in items if isinstance(item, dict)]
        sector_payload = aggregate_sector_signals(items_list, now=moment)

        weighted_sum: dict[str, float] = defaultdict(float)
        weight_total: dict[str, float] = defaultdict(float)
        bucket_symbols: dict[str, set[str]] = defaultdict(set)
        bucket_events: dict[str, set[str]] = defaultdict(set)
        tag_rollup: dict[str, dict] = {}

        symbol_sum: dict[str, float] = defaultdict(float)
        symbol_weight: dict[str, float] = defaultdict(float)
        meta_by_id: dict[str, dict] = {}
        tighten_ids: list[str] = []
        seen_event_ids: set[str] = set()
        policy_types: set[str] = set()

        for item in items_list:
            if not isinstance(item, dict):
                continue
            if not self._passes_filters(item, moment):
                continue

            event_id = str(item.get("event_id") or item.get("id") or "")
            # 同一新闻只计权一次（矩阵先验为准；避免重复抓取/多源转载重复计权）
            if event_id:
                if event_id in seen_event_ids:
                    continue
                seen_event_ids.add(event_id)

            event_type = canonical_event_type(
                str(item.get("event_type") or ""),
                topic=item.get("topic"),
                title=item.get("title"),
            )
            sub_type = infer_sub_type(event_type, str(item.get("title") or ""))
            if event_type in _POLICY_EVENT_TYPES:
                policy_types.add(event_type)

            if is_tighten_only(event_type, sub_type):
                if event_id:
                    tighten_ids.append(event_id)
                continue

            weight = (float(item.get("importance") or 0.0) / 100.0) * _corroboration(item)
            if weight <= 0:
                continue
            if event_id:
                meta_by_id[event_id] = {
                    "title": str(item.get("title") or ""),
                    "event_type": event_type,
                    "sub_type": sub_type,
                    "importance": round(float(item.get("importance") or 0.0), 1),
                    "published_at": item.get("published_at"),
                    "source_count": int(item.get("source_count") or 1),
                }

            # 39 把 actor 写在 tags 内（G-02），29 兼容读取顶层或 tags
            tags = item.get("tags") if isinstance(item.get("tags"), dict) else {}
            actor = item.get("actor") or tags.get("actor")

            tag = build_event_tag(
                event_type,
                sub_type,
                actor=actor,
                surprise=_optional_float(item.get("surprise")),
                credibility=_optional_float(item.get("credibility")),
                capacity=_optional_float(item.get("capacity")),
                positioning=_optional_float(item.get("positioning")),
                repeat_count_90d=int(item.get("repeat_count_90d") or 0),
                institutional=_optional_float(item.get("institutional"), 0.6),
                follow_through=_optional_float(item.get("follow_through"), 0.5),
            )

            symbols = [str(s) for s in (item.get("symbols") or []) if s]
            scope = str(item.get("scope") or "").strip().lower()
            is_broadcast = scope in {"macro", "broadcast"} or (not scope and "MACRO" in symbols)

            if is_broadcast:
                directions = regime_class_directions(event_type, sub_type, regime_context)
                for bucket, direction in directions.items():
                    if direction == 0:
                        continue
                    weighted_sum[bucket] += weight * (direction / 2.0)
                    weight_total[bucket] += weight
                    bucket_symbols[bucket].update(s for s in symbols if s != "MACRO")
                    if event_id:
                        bucket_events[bucket].add(event_id)
                    _accumulate_tag(tag_rollup, bucket, weight, tag)
                continue

            # 个股级 / single / multi：逐 symbol 解析，不外溢到类别
            for symbol in symbols:
                if symbol == "MACRO":
                    continue
                bucket = bucket_of(symbol)
                if bucket is None:
                    continue
                direction = regime_sign(event_type, sub_type, bucket, regime_context)
                if direction == 0:
                    continue
                symbol_sum[symbol] += weight * direction
                symbol_weight[symbol] += weight
                if scope == "multi":
                    weighted_sum[bucket] += weight * (direction / 2.0)
                    weight_total[bucket] += weight
                    bucket_symbols[bucket].add(symbol)
                    if event_id:
                        bucket_events[bucket].add(event_id)
                    _accumulate_tag(tag_rollup, bucket, weight, tag)

        targets = self._build_targets(
            weighted_sum, weight_total, bucket_symbols, bucket_events, tag_rollup
        )
        symbol_hits = {
            symbol: int(round(symbol_sum[symbol] / symbol_weight[symbol]))
            for symbol in symbol_sum
            if symbol_weight[symbol] > 0
        }
        symbol_hits = {k: v for k, v in symbol_hits.items() if v != 0}
        used_ids = set().union(*bucket_events.values()) if bucket_events else set()
        event_meta = {eid: meta_by_id[eid] for eid in used_ids if eid in meta_by_id}

        return NewsTrack(
            targets=targets,
            symbol_hits=symbol_hits,
            sentiment_score=self._global_sentiment(targets),
            as_of=moment.isoformat(),
            degraded=False,
            tighten_event_ids=tuple(dict.fromkeys(tighten_ids)),
            policy_event_types=tuple(sorted(policy_types)),
            sector_targets=tuple(sector_payload.get("sector_targets") or ()),
            symbol_targets=tuple(sector_payload.get("symbol_targets") or ()),
            event_meta=event_meta,
        )

    def sentiment_for_symbol(self, track: NewsTrack, symbol: str) -> float:
        """把类别方向映射为 [0,1] 的 ``news_sentiment_score``（0.5 中性）。"""
        bucket = bucket_of(symbol)
        target = track.targets.get(bucket) if bucket else None
        if target is not None:
            return _clamp((target.score + 1.0) / 2.0, 0.0, 1.0)
        return _clamp(track.sentiment_score, 0.0, 1.0)

    # ---------------------------------------------------------- 内部

    def _regime_context(self, moment: datetime) -> dict | None:
        """读取 regime 上下文；未注入或异常 → None（FAIL-OPEN，回退静态矩阵）。"""
        if self.regime_provider is None:
            return None
        try:
            context = self.regime_provider(moment)
        except Exception:  # noqa: BLE001 — regime 不可用不得阻断新闻聚合
            return None
        return context if isinstance(context, dict) else None

    def _passes_filters(self, item: dict, moment: datetime) -> bool:
        importance = item.get("importance")
        if not isinstance(importance, (int, float)) or importance < self.min_importance:
            return False
        if _corroboration(item) < self.min_corroboration:
            return False
        published = _parse_ts(item.get("published_at"))
        if published is not None:
            age_h = (moment - published).total_seconds() / 3600.0
            if age_h > self.window_h:
                return False
        return True

    def _build_targets(
        self,
        weighted_sum: dict[str, float],
        weight_total: dict[str, float],
        bucket_symbols: dict[str, set[str]],
        bucket_events: dict[str, set[str]],
        tag_rollup: dict[str, dict] | None = None,
    ) -> dict[str, NewsTarget]:
        targets: dict[str, NewsTarget] = {}
        rollups = tag_rollup or {}
        for bucket in EXPOSURE_BUCKETS:
            total = weight_total.get(bucket, 0.0)
            if total <= 0:
                continue
            rollup = rollups.get(bucket) or {}
            tag_weight = float(rollup.get("weight") or 0.0)
            if tag_weight > 0:
                credibility = round(float(rollup["credibility"]) / tag_weight, 6)
                capacity = round(float(rollup["capacity"]) / tag_weight, 6)
                quality = round(float(rollup["quality"]) / tag_weight, 6)
                surprise_weight = float(rollup.get("surprise_weight") or 0.0)
                surprise = (
                    round(float(rollup["surprise_sum"]) / surprise_weight, 6)
                    if surprise_weight > 0
                    else None
                )
                actor = rollup.get("actor")
                tighten_only = bool(rollup.get("tighten_only"))
                tag_notes = tuple(sorted(rollup.get("notes") or ()))
            else:
                credibility = capacity = quality = surprise = None
                actor = None
                tighten_only = False
                tag_notes = ()

            score = _clamp(weighted_sum[bucket] / total, -1.0, 1.0)
            heat = _clamp(total / self.heat_ref, 0.0, 1.0)
            strength = _clamp(abs(score) * heat, 0.0, 1.0)
            if score > DIRECTION_EPS:
                direction = "long"
            elif score < -DIRECTION_EPS:
                direction = "short"
            else:
                direction = "neutral"
            targets[bucket] = NewsTarget(
                asset_class=bucket,
                direction=direction,
                strength=round(strength, 4),
                score=round(score, 4),
                heat=round(heat, 4),
                symbols=tuple(sorted(bucket_symbols.get(bucket, set()))),
                event_ids=tuple(sorted(bucket_events.get(bucket, set()))),
                actor=actor,
                surprise=surprise,
                credibility=credibility,
                capacity=capacity,
                quality=quality,
                tighten_only=tighten_only,
                tag_notes=tag_notes,
            )
        return targets

    @staticmethod
    def _global_sentiment(targets: dict[str, NewsTarget]) -> float:
        if not targets:
            return 0.5
        total_heat = sum(t.heat for t in targets.values())
        if total_heat <= 0:
            return 0.5
        blended = sum(((t.score + 1.0) / 2.0) * t.heat for t in targets.values())
        return round(_clamp(blended / total_heat, 0.0, 1.0), 4)


def _items_of(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("top", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []
