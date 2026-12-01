# -*- coding: utf-8 -*-
"""预测市场联想的薄 I/O provider；结构化读取只能经 19 QueryService。"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Sequence

from dreambuddy_dal.models.prediction_market import (
    MarketSearchQuery,
    OutcomeHistoryQuery,
    as_dict,
    ensure_utc,
    iso_ts,
)

from .suggest import PREDICTION_MARKET_ASSOCIATION_INTENTS, rank_candidates

_UNQUALIFIED_QUOTE_FLAGS = frozenset({"stale_quote", "wide_spread", "one_sided_quote"})
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _default_db_path() -> str | None:
    """宿主未注入 service 时显式指向 19 主库，避免默认 ./data 落到调用方目录。"""
    if os.environ.get("DAL_DB_PATH"):
        return None
    candidate = _PROJECT_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
    return str(candidate) if candidate.is_file() else None


class PredictionMarketProvider:
    """把已识别的高置信映射转换为至多三条相关市场；任何失败均省略附加区块。"""

    def __init__(self, service=None):
        self._service = service

    def _service_or_default(self):
        if self._service is None:
            from dreambuddy_dal import get_prediction_market_query_service

            self._service = get_prediction_market_query_service(db_path=_default_db_path())
        return self._service

    def associate(
        self,
        *,
        intent: str,
        as_of: datetime,
        symbol: str = "",
        topic: str | None = None,
        entity: str | None = None,
        standard_event: str | None = None,
        asked: Iterable[Sequence[str]] = (),
        limit: int = 3,
    ) -> list[dict]:
        if intent not in PREDICTION_MARKET_ASSOCIATION_INTENTS:
            return []
        filters = tuple(
            (kind, str(value).strip())
            for kind, value in (
                ("topic", topic),
                ("symbol", symbol),
                ("entity", entity),
                ("standard_event", standard_event),
            )
            if value and str(value).strip()
        )
        if not filters or limit <= 0:
            return []

        try:
            timestamp = ensure_utc(as_of, field="as_of")
            service = self._service_or_default()
            matched: dict[str, dict] = {}
            for kind, value in filters:
                result = service.search(
                    MarketSearchQuery(
                        **{kind: value},
                        active_only=True,
                        limit=100,
                        as_of=timestamp,
                    )
                )
                for item in result.items:
                    if not self._eligible_quote(item, timestamp):
                        continue
                    key = item.outcome_uid or item.market_uid
                    entry = matched.setdefault(key, {"item": item, "reasons": set()})
                    entry["reasons"].update(item.match_reasons)

            candidates = []
            for key, entry in sorted(matched.items()):
                item = entry["item"]
                reasons = tuple(sorted(entry["reasons"]))
                item = replace(item, match_reasons=reasons)
                entry["item"] = item
                availability = "stale" if item.quality_flags else "ready"
                candidates.append(
                    {
                        "id": f"pm:association:{key}",
                        "kind": "related_prediction_market",
                        "intent": "prediction_market_detail",
                        "dimension": "prediction_market",
                        "entity": item.market_uid,
                        "label": item.market_question,
                        "query": f"预测市场详情 {item.market_uid}",
                        "reason": "、".join(reasons) or "高置信市场映射",
                        "hop": 0,
                        "availability": availability,
                        "availability_score": 0.3 if availability == "stale" else 1.0,
                        "novelty_base": float(max(1, len(reasons))),
                        "evidence_ref": f"19:prediction_market:{key}",
                    }
                )

            current_entity = symbol or entity or topic or standard_event or ""
            ranked = rank_candidates(
                candidates,
                current={"intent": intent, "entity": current_entity},
                asked=asked,
                limit=min(int(limit), 3),
            )
            by_id = {
                candidate["id"]: key for key, candidate in zip(matched, candidates, strict=False)
            }
            items = []
            for suggestion in ranked:
                key = by_id[suggestion["id"]]
                payload = matched[key]["item"].to_dict()
                payload.update(
                    {
                        "association_id": suggestion["id"],
                        "score": suggestion["score"],
                        "availability": suggestion["availability"],
                        "evidence_ref": suggestion["evidence_ref"],
                    }
                )
                items.append(payload)
            return items
        except Exception:
            return []

    def shadow(
        self,
        *,
        intent: str,
        as_of: datetime,
        symbol: str = "",
        topic: str | None = None,
        entity: str | None = None,
        standard_event: str | None = None,
        asked: Iterable[Sequence[str]] = (),
    ) -> list[dict]:
        """构造独立 shadow item；不聚合平台、不生成统计显著性或方向结论。"""
        associations = self.associate(
            intent=intent,
            as_of=as_of,
            symbol=symbol,
            topic=topic,
            entity=entity,
            standard_event=standard_event,
            asked=asked,
        )
        if not associations:
            return []
        timestamp = ensure_utc(as_of, field="as_of")
        service = self._service_or_default()
        items = []
        for association in associations:
            try:
                view = service.detail(association["market_uid"], as_of=timestamp)
                if view is None:
                    continue
                outcome = next(
                    (
                        candidate
                        for candidate in view.outcomes
                        if candidate.outcome_uid == association["outcome_uid"]
                    ),
                    None,
                )
                quote = outcome.quote if outcome else None
                snapshot = view.snapshot
                if quote is None or quote.mid is None or snapshot is None:
                    continue

                deltas = {}
                missing_fields = set(quote.missing_fields) | set(snapshot.missing_fields)
                for hours, field in ((1, "delta_1h"), (24, "delta_24h")):
                    baseline = self._baseline(service, outcome.outcome_uid, timestamp, hours)
                    deltas[field] = quote.mid - baseline if baseline is not None else None
                    if baseline is None:
                        missing_fields.add(field)
                for field in ("volume_24h", "open_interest", "liquidity"):
                    if getattr(snapshot, field) is None:
                        missing_fields.add(field)

                links = tuple(
                    link
                    for link in view.links
                    if link.status == "active" and link.confidence >= Decimal("0.8")
                )
                topics = sorted({link.target_id for link in links if link.target_type == "topic"})
                symbols = sorted({link.target_id for link in links if link.target_type == "symbol"})
                if symbol and symbol.upper() not in symbols:
                    symbols.append(symbol.upper())
                    symbols.sort()
                event_ids = sorted(
                    {link.target_id for link in links if link.target_type == "standard_event"}
                )
                standard_event_id = standard_event or (event_ids[0] if event_ids else None)

                quality_flags = (
                    set(association.get("quality_flags") or ())
                    | set(quote.quality_flags)
                    | set(snapshot.quality_flags)
                )
                for hours in (1, 24):
                    if deltas[f"delta_{hours}h"] is None:
                        quality_flags.add(f"missing_{hours}h_baseline")
                if self._is_self_reference(view.question, symbols):
                    quality_flags.add("self_reference")

                source_ts = quote.source_ts or quote.received_at
                identity = "|".join(
                    (
                        view.market_uid,
                        outcome.outcome_uid,
                        "implied_probability",
                        iso_ts(timestamp),
                        "pm_shadow_v1",
                    )
                )
                evidence_id = "EV-PM-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
                sample_n = 1 + sum(value is not None for value in deltas.values())
                item = {
                    "evidence_id": evidence_id,
                    "capability_id": "prediction_market",
                    "method_id": "pm_shadow_v1",
                    "record_type": "prediction_market",
                    "market_uid": view.market_uid,
                    "outcome_uid": outcome.outcome_uid,
                    "venue": view.venue,
                    "standard_event_id": standard_event_id,
                    "topics": topics,
                    "symbols": symbols,
                    "value": quote.mid,
                    "implied_probability": quote.mid,
                    "price_basis": quote.price_basis,
                    **deltas,
                    "volume_24h": snapshot.volume_24h,
                    "open_interest": snapshot.open_interest,
                    "liquidity": snapshot.liquidity,
                    "spread": quote.spread,
                    "quote_age_s": int((timestamp - source_ts).total_seconds()),
                    "source_ts": source_ts,
                    "available_at": quote.available_at,
                    "as_of": timestamp,
                    "sample_n": sample_n,
                    "source_count": 1,
                    "degraded": bool(quality_flags or missing_fields),
                    "quality_flags": sorted(quality_flags),
                    "missing_fields": sorted(missing_fields),
                    "shadow_only": True,
                    "eligible_for_stat": False,
                }
                items.append(as_dict(item))
            except Exception:
                continue
        return items

    @staticmethod
    def _baseline(service, outcome_uid: str, as_of: datetime, hours: int) -> Decimal | None:
        target = as_of - timedelta(hours=hours)
        try:
            raw = service.history(
                OutcomeHistoryQuery(
                    outcome_uid=outcome_uid,
                    start=target - timedelta(hours=2),
                    end=target,
                    as_of=as_of,
                )
            )
            points = [point for point in raw.points if point.mid is not None]
            if points:
                return points[-1].mid
            candles = service.history(
                OutcomeHistoryQuery(
                    outcome_uid=outcome_uid,
                    start=target - timedelta(hours=2),
                    end=target,
                    as_of=as_of,
                    interval="1h",
                )
            )
            points = [
                point for point in candles.points if point.close is not None and point.is_complete
            ]
            return points[-1].close if points else None
        except Exception:
            return None

    @staticmethod
    def _is_self_reference(question: str, symbols: Sequence[str]) -> bool:
        text = str(question or "")
        directional = re.search(
            r"up|down|above|below|exceed|reach|rise|fall|increase|decrease|涨|跌|高于|低于",
            text,
            re.IGNORECASE,
        )
        if not directional:
            return False
        aliases = {"BTC": ("BTC", "Bitcoin", "比特币"), "ETH": ("ETH", "Ethereum", "以太坊")}
        for symbol in symbols:
            for alias in aliases.get(symbol.upper(), (symbol,)):
                if re.search(
                    rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])",
                    text,
                    re.IGNORECASE,
                ):
                    return True
        return False

    @staticmethod
    def _eligible_quote(item, as_of: datetime) -> bool:
        return bool(
            item.outcome_uid
            and item.implied_probability is not None
            and item.bid is not None
            and item.ask is not None
            and item.quote_ts is not None
            and item.quote_ts <= as_of
            and not _UNQUALIFIED_QUOTE_FLAGS.intersection(item.quality_flags)
        )
