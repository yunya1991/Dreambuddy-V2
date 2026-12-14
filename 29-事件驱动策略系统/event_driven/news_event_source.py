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
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .event_asset_matrix import (
    EXPOSURE_BUCKETS,
    bucket_of,
    canonical_event_type,
    cryptography_risk_severity,
    infer_sub_type,
    is_cryptography_risk,
    is_tighten_only,
)
from .event_tag import EventTag, build_event_tag
from .regime_matrix import regime_class_directions, regime_sign
from .sector_map import aggregate_sector_signals

__all__ = [
    "DIRECTION_EPS",
    "HEAT_REF",
    "HEAT_REF_BY_BUCKET",
    "MIN_CORROBORATION",
    "MIN_IMPORTANCE",
    "NewsEventSource",
    "NewsTarget",
    "NewsTrack",
    "default_hot_news_path",
    "news_ingest_health",
]

DIRECTION_EPS = 0.15
HEAT_REF = 3.0
# crypto 事件弹性高、半衰期短：热力基准独立，单条系统档事件可进 0.75 拦截档
HEAT_REF_BY_BUCKET: dict[str, float] = {"crypto_l1l2": 1.2, "crypto_l3l4": 1.2}
_CRYPTO_RISK_SUBTYPES = frozenset({"cryptographic_risk", "cryptographic_risk_systemic"})
_OFFICIAL_ACTOR_TERMS: tuple[str, ...] = (
    "政府",
    "白宫",
    "nist",
    "bsi",
    "sec",
    "美联储",
    "财政部",
    "欧洲央行",
    "欧盟",
    "监管",
)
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
    # 摄取健康：considered/passed/filtered_ratio/filter_reasons（只审计，不改方向）
    ingest_stats: dict = field(default_factory=dict)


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


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, TypeError, ValueError):
        return default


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
    dup_count = item.get("dup_count")
    if isinstance(dup_count, int) and dup_count > 0:
        return 1.0 if dup_count >= 2 else 0.815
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
        heat_ref_by_bucket: dict[str, float] | None = None,
    ) -> None:
        self.hot_news_path = Path(hot_news_path) if hot_news_path else default_hot_news_path()
        self.window_h = float(window_h)
        self.min_importance = float(min_importance)
        self.min_corroboration = _env_float(
            "EVENT_NEWS_MIN_CORROBORATION", float(min_corroboration)
        )
        self.heat_ref = float(heat_ref) if heat_ref > 0 else HEAT_REF
        self.heat_ref_by_bucket = (
            dict(heat_ref_by_bucket) if heat_ref_by_bucket is not None else dict(HEAT_REF_BY_BUCKET)
        )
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
        crypto_weight: dict[str, float] = defaultdict(float)
        bucket_symbols: dict[str, set[str]] = defaultdict(set)
        bucket_events: dict[str, set[str]] = defaultdict(set)
        tag_rollup: dict[str, dict] = {}

        symbol_sum: dict[str, float] = defaultdict(float)
        symbol_weight: dict[str, float] = defaultdict(float)
        meta_by_id: dict[str, dict] = {}
        tighten_ids: list[str] = []
        seen_event_ids: set[str] = set()
        policy_types: set[str] = set()
        considered = 0
        passed = 0
        filter_reasons: dict[str, int] = defaultdict(int)

        for item in items_list:
            if not isinstance(item, dict):
                continue
            considered += 1
            if not self._passes_filters(item, moment):
                filter_reasons[self._filter_reason(item, moment)] += 1
                continue
            passed += 1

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

            if event_type == "crypto_specific" and sub_type in _CRYPTO_RISK_SUBTYPES:
                sub_type = self._escalate_cryptography_risk(sub_type, item)
                if sub_type == "cryptographic_risk":
                    # 单源/学术叙事只收紧，不进方向分母、不平仓
                    if event_id:
                        tighten_ids.append(event_id)
                    continue

            if is_tighten_only(event_type, sub_type):
                if event_id:
                    tighten_ids.append(event_id)
                continue

            if sub_type == "cryptographic_risk_systemic":
                # 官方/多机构联合声明本身即多源共识：按 importance 计权，不再乘单源折扣
                weight = float(item.get("importance") or 0.0) / 100.0
            else:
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
                surprise=_optional_float(item.get("surprise", tags.get("surprise"))),
                credibility=_optional_float(item.get("credibility")),
                capacity=_optional_float(item.get("capacity", tags.get("capacity"))),
                positioning=_optional_float(item.get("positioning")),
                repeat_count_90d=int(item.get("repeat_count_90d") or 0),
                institutional=_optional_float(item.get("institutional"), 0.6),
                follow_through=_optional_float(item.get("follow_through"), 0.5),
            )

            symbols = [str(s) for s in (item.get("symbols") or []) if s]
            scope = str(item.get("scope") or "").strip().lower()
            # 系统性密码学风险是全市场级冲击：不论 scope / 符号如何，都按 broadcast
            # 应用矩阵整行（crypto_l1l2/l3l4 + 避险）。否则实体链接把符号锚到个股后
            # regime_sign 返回 0，crypto 桶方向丢失 —— 2026-12-03 漏报根因之一。
            is_broadcast = (
                scope in {"macro", "broadcast"}
                or (not scope and "MACRO" in symbols)
                or (event_type == "crypto_specific" and sub_type == "cryptographic_risk_systemic")
            )

            if is_broadcast:
                directions = regime_class_directions(event_type, sub_type, regime_context)
                for bucket, direction in directions.items():
                    if direction == 0:
                        continue
                    weighted_sum[bucket] += weight * (direction / 2.0)
                    weight_total[bucket] += weight
                    if event_type == "crypto_specific":
                        crypto_weight[bucket] += weight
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
                    if event_type == "crypto_specific":
                        crypto_weight[bucket] += weight
                    bucket_symbols[bucket].add(symbol)
                    if event_id:
                        bucket_events[bucket].add(event_id)
                    _accumulate_tag(tag_rollup, bucket, weight, tag)

        targets = self._build_targets(
            weighted_sum,
            weight_total,
            bucket_symbols,
            bucket_events,
            tag_rollup,
            crypto_weight,
        )
        symbol_hits = {
            symbol: int(round(symbol_sum[symbol] / symbol_weight[symbol]))
            for symbol in symbol_sum
            if symbol_weight[symbol] > 0
        }
        symbol_hits = {k: v for k, v in symbol_hits.items() if v != 0}
        used_ids = set().union(*bucket_events.values()) if bucket_events else set()
        event_meta = {eid: meta_by_id[eid] for eid in used_ids if eid in meta_by_id}

        all_filtered = considered > 0 and passed == 0
        degraded_reason = ""
        if all_filtered:
            top_reason = (
                max(filter_reasons, key=lambda k: filter_reasons[k])
                if filter_reasons
                else "unknown"
            )
            degraded_reason = f"news_all_filtered:{top_reason}"
        ingest_stats = {
            "considered": considered,
            "passed": passed,
            "filtered_ratio": round((considered - passed) / considered, 4) if considered else 0.0,
            "filter_reasons": dict(filter_reasons),
        }

        return NewsTrack(
            targets=targets,
            symbol_hits=symbol_hits,
            sentiment_score=self._global_sentiment(targets),
            as_of=moment.isoformat(),
            degraded=all_filtered,
            degraded_reason=degraded_reason,
            tighten_event_ids=tuple(dict.fromkeys(tighten_ids)),
            policy_event_types=tuple(sorted(policy_types)),
            sector_targets=tuple(sector_payload.get("sector_targets") or ()),
            symbol_targets=tuple(sector_payload.get("symbol_targets") or ()),
            event_meta=event_meta,
            ingest_stats=ingest_stats,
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
        if _corroboration(item) < self.min_corroboration and not self._cryptography_override(item):
            return False
        published = _parse_ts(item.get("published_at"))
        if published is not None:
            age_h = (moment - published).total_seconds() / 3600.0
            if age_h > self.window_h:
                return False
        return True

    def _cryptography_override(self, item: dict) -> bool:
        """密码学安全事件豁免单源 corroboration 门槛。

        叙事档只进 tighten 审计、不产方向；系统档仍需 importance/官方 actor 升级。
        上游 39 去重后 source_count 普遍=1，若不豁免，该类事件会被静默丢弃。
        """
        title = str(item.get("title") or "")
        if not is_cryptography_risk(title):
            return False
        importance = item.get("importance")
        return isinstance(importance, (int, float)) and float(importance) >= self.min_importance

    def _filter_reason(self, item: dict, moment: datetime) -> str:
        importance = item.get("importance")
        if not isinstance(importance, (int, float)) or importance < self.min_importance:
            return "low_importance"
        if _corroboration(item) < self.min_corroboration and not self._cryptography_override(item):
            return "low_corroboration"
        published = _parse_ts(item.get("published_at"))
        if published is not None:
            age_h = (moment - published).total_seconds() / 3600.0
            if age_h > self.window_h:
                return "out_of_window"
        return "unknown"

    def _escalate_cryptography_risk(self, sub_type: str, item: dict) -> str:
        """官方 actor + 重要性/多源 → 系统档；否则一律降级为叙事档（SPEC §4）。

        标题基线只作候选：即使标题含「政府/联合声明」，未达确认条件也降级为
        只收紧，避免单篇声明就平仓。
        """
        if sub_type not in _CRYPTO_RISK_SUBTYPES:
            return sub_type
        title = str(item.get("title") or "")
        tags = item.get("tags") if isinstance(item.get("tags"), dict) else {}
        actor = str(item.get("actor") or tags.get("actor") or "").lower()
        official = cryptography_risk_severity(title) == "systemic" or any(
            term in actor for term in _OFFICIAL_ACTOR_TERMS
        )
        importance = float(item.get("importance") or 0.0)
        confirmed = _corroboration(item) >= self.min_corroboration or importance >= 85.0
        return "cryptographic_risk_systemic" if official and confirmed else "cryptographic_risk"

    def _build_targets(
        self,
        weighted_sum: dict[str, float],
        weight_total: dict[str, float],
        bucket_symbols: dict[str, set[str]],
        bucket_events: dict[str, set[str]],
        tag_rollup: dict[str, dict] | None = None,
        crypto_weight: dict[str, float] | None = None,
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
            bucket_heat_ref = self.heat_ref
            crypto_share = (
                float((crypto_weight or {}).get(bucket, 0.0)) / total if total > 0 else 0.0
            )
            if crypto_share >= 0.5:
                bucket_heat_ref = float(self.heat_ref_by_bucket.get(bucket, self.heat_ref))
            if bucket_heat_ref <= 0:
                bucket_heat_ref = self.heat_ref
            heat = _clamp(total / bucket_heat_ref, 0.0, 1.0)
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


def news_ingest_health(
    payload: Any,
    *,
    now: datetime | None = None,
    source: NewsEventSource | None = None,
) -> dict:
    """热榜摄取健康快照（只读，供 15 域监控）：过滤比例与 crypto 覆盖。"""
    moment = now or datetime.now(timezone.utc)
    items = _items_of(payload)
    src = source or NewsEventSource()
    passed = 0
    crypto_n = 0
    importance_values: list[float] = []
    corroboration_values: list[float] = []
    for item in items:
        corroboration_values.append(_corroboration(item))
        importance = item.get("importance")
        if isinstance(importance, (int, float)):
            importance_values.append(float(importance))
        if src._passes_filters(item, moment):
            passed += 1
        if (
            canonical_event_type(
                str(item.get("event_type") or ""),
                topic=item.get("topic"),
                title=item.get("title"),
            )
            == "crypto_specific"
        ):
            crypto_n += 1
    top_n = len(items)
    return {
        "top_n": top_n,
        "importance_mean": (
            round(sum(importance_values) / len(importance_values), 2) if importance_values else 0.0
        ),
        "corroboration_mean": (
            round(sum(corroboration_values) / len(corroboration_values), 4)
            if corroboration_values
            else 0.0
        ),
        "filtered_ratio": round(1.0 - passed / top_n, 4) if top_n else 0.0,
        "crypto_top_n": crypto_n,
        "crypto_top_ratio": round(crypto_n / top_n, 4) if top_n else 0.0,
    }


def _items_of(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("top", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []
