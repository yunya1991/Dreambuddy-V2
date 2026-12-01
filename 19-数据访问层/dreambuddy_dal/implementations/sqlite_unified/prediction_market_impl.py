"""SQLite Unified 预测市场 Repository：幂等修订与严格 As-Of 原语。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable

from dreambuddy_dal.connection import get_sqlite_connection
from dreambuddy_dal.models.prediction_market import (
    IngestionRunRecord,
    MarketCatalogRecord,
    MarketLink,
    MarketLinkRecord,
    MarketResolution,
    MarketResolutionRecord,
    MarketSnapshot,
    MarketSnapshotRecord,
    MarketView,
    MarketViewBatch,
    MarketViewQuery,
    OutcomeHistoryPoint,
    OutcomeHistoryQuery,
    OutcomeQuote,
    OutcomeQuoteRecord,
    OutcomeView,
    PredictionCandleRecord,
    PredictionTradeRecord,
    PropositionLinkRecord,
    QuoteQuery,
    ResolutionQuery,
    WriteResult,
    ensure_utc,
    iso_ts,
    parse_ts,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _d(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _dec(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _json(values: Iterable[str]) -> str:
    return json.dumps(sorted(set(values)), ensure_ascii=False)


def _tuple_json(value: str | None) -> tuple[str, ...]:
    return tuple(json.loads(value or "[]"))


def _record_flags(
    quality_flags: tuple[str, ...],
    source_ts: datetime | None,
    received_at: datetime,
    available_at: datetime,
) -> tuple[str, ...]:
    flags = set(quality_flags)
    if source_ts is None:
        flags.add("received_only_time")
    elif (available_at - source_ts).total_seconds() > 60:
        flags.add("late_backfill")
    if source_ts is not None and source_ts > received_at:
        flags.add("source_clock_skew")
    return tuple(sorted(flags))


class SqlitePredictionMarketRepository:
    def __init__(self, db_path: str):
        self.db_path = db_path

    def connection(self):
        return get_sqlite_connection(self.db_path)

    # ------------------------------------------------------------------ writes
    def write_catalog(self, records: list[MarketCatalogRecord], *, batch_id: str) -> WriteResult:
        written = 0
        ingested_at = iso_ts(_now())
        with self.connection() as conn:
            for record in records:
                conn.execute(
                    """
                    INSERT INTO pm_markets
                        (market_uid, event_uid, venue, source_market_id, latest_version_id,
                         source_url, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(market_uid) DO NOTHING
                    """,
                    (
                        record.market_uid,
                        record.event_uid,
                        record.venue,
                        record.source_market_id,
                        record.market_version_id,
                        record.source_url,
                        ingested_at,
                    ),
                )
                existing = conn.execute(
                    "SELECT payload_hash FROM pm_market_versions WHERE market_version_id = ?",
                    (record.market_version_id,),
                ).fetchone()
                if existing is not None and existing[0] != record.payload_hash:
                    raise ValueError("market_version_id 相同但 payload_hash 不同，须生成新版本 ID")
                before = conn.total_changes
                conn.execute(
                    """
                    INSERT OR IGNORE INTO pm_market_versions (
                        market_version_id, market_uid, event_uid, venue, event_title, question,
                        description, source_category, canonical_category, close_time, rules_text,
                        resolution_source, rules_hash, source_url, source_updated_at,
                        source_published_at, received_at, available_at, ingested_at, dedupe_key,
                        payload_hash, batch_id, source_protocol_version, schema_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.market_version_id,
                        record.market_uid,
                        record.event_uid,
                        record.venue,
                        record.event_title,
                        record.question,
                        record.description,
                        record.source_category,
                        record.canonical_category,
                        iso_ts(record.close_time),
                        record.rules_text,
                        record.resolution_source,
                        record.rules_hash,
                        record.source_url,
                        iso_ts(record.source_updated_at),
                        iso_ts(record.source_published_at),
                        iso_ts(record.received_at),
                        iso_ts(record.available_at),
                        ingested_at,
                        record.dedupe_key,
                        record.payload_hash,
                        batch_id,
                        record.source_protocol_version,
                        record.schema_version,
                    ),
                )
                if conn.total_changes == before:
                    continue
                written += 1
                for outcome in record.outcomes:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO pm_outcomes (
                            outcome_uid, market_version_id, market_uid, source_outcome_id,
                            label, ordinal, outcome_type
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"{record.market_uid}:{outcome.source_outcome_id}",
                            record.market_version_id,
                            record.market_uid,
                            outcome.source_outcome_id,
                            outcome.label,
                            outcome.ordinal,
                            outcome.outcome_type,
                        ),
                    )
                conn.execute(
                    """
                    UPDATE pm_markets
                    SET latest_version_id = (
                        SELECT market_version_id FROM pm_market_versions v
                        WHERE v.market_uid = pm_markets.market_uid
                        ORDER BY v.available_at DESC, v.ingested_at DESC, v.market_version_id DESC
                        LIMIT 1
                    )
                    WHERE market_uid = ?
                    """,
                    (record.market_uid,),
                )
        return WriteResult(batch_id, len(records), written)

    def append_market_snapshots(
        self, records: list[MarketSnapshotRecord], *, batch_id: str
    ) -> WriteResult:
        ingested_at = iso_ts(_now())
        payload = [
            (
                r.market_uid,
                r.venue,
                r.status,
                int(r.is_tradeable),
                _d(r.volume_24h),
                _d(r.volume_total),
                _d(r.open_interest),
                _d(r.liquidity),
                r.volume_unit,
                _d(r.notional_usd),
                iso_ts(r.source_ts),
                iso_ts(r.received_at),
                iso_ts(r.available_at),
                ingested_at,
                _json(_record_flags(r.quality_flags, r.source_ts, r.received_at, r.available_at)),
                _json(r.missing_fields),
                r.dedupe_key,
                r.payload_hash,
                batch_id,
                r.source_protocol_version,
                r.schema_version,
            )
            for r in records
        ]
        return self._insert_many(
            """
            INSERT OR IGNORE INTO pm_market_snapshots (
                market_uid, venue, status, is_tradeable, volume_24h, volume_total,
                open_interest, liquidity, volume_unit, notional_usd, source_ts, received_at,
                available_at, ingested_at, quality_flags, missing_fields, dedupe_key,
                payload_hash, batch_id, source_protocol_version, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
            len(records),
            batch_id,
        )

    def append_outcome_quotes(
        self, records: list[OutcomeQuoteRecord], *, batch_id: str
    ) -> WriteResult:
        ingested_at = iso_ts(_now())
        payload = [
            (
                r.outcome_uid,
                r.market_uid,
                r.venue,
                _d(r.bid),
                _d(r.ask),
                _d(r.last),
                iso_ts(r.source_ts),
                iso_ts(r.received_at),
                iso_ts(r.available_at),
                ingested_at,
                _json(_record_flags(r.quality_flags, r.source_ts, r.received_at, r.available_at)),
                _json(r.missing_fields),
                r.derivation_method,
                r.dedupe_key,
                r.payload_hash,
                batch_id,
                r.source_protocol_version,
                r.schema_version,
            )
            for r in records
        ]
        return self._insert_many(
            """
            INSERT OR IGNORE INTO pm_outcome_quotes (
                outcome_uid, market_uid, venue, bid, ask, last, source_ts, received_at,
                available_at, ingested_at, quality_flags, missing_fields, derivation_method,
                dedupe_key, payload_hash, batch_id, source_protocol_version, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
            len(records),
            batch_id,
        )

    def append_trades(self, records: list[PredictionTradeRecord], *, batch_id: str) -> WriteResult:
        ingested_at = iso_ts(_now())
        payload = [
            (
                f"{r.venue}:{r.source_trade_id or r.dedupe_key}",
                r.outcome_uid,
                f"{r.venue}:{r.source_market_id}",
                r.venue,
                r.source_trade_id,
                _d(r.price),
                _d(r.size),
                r.side,
                iso_ts(r.source_ts),
                r.sequence,
                iso_ts(r.received_at),
                iso_ts(r.available_at),
                ingested_at,
                r.dedupe_key,
                r.payload_hash,
                batch_id,
                r.schema_version,
            )
            for r in records
        ]
        return self._insert_many(
            """
            INSERT OR IGNORE INTO pm_trades (
                trade_uid, outcome_uid, market_uid, venue, source_trade_id, price, size,
                side, source_ts, sequence, received_at, available_at, ingested_at,
                dedupe_key, payload_hash, batch_id, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
            len(records),
            batch_id,
        )

    def append_candles(
        self, records: list[PredictionCandleRecord], *, batch_id: str
    ) -> WriteResult:
        ingested_at = iso_ts(_now())
        payload = [
            (
                r.outcome_uid,
                f"{r.venue}:{r.source_market_id}",
                r.venue,
                r.interval,
                iso_ts(r.bucket_start),
                iso_ts(r.bucket_end),
                _d(r.open),
                _d(r.high),
                _d(r.low),
                _d(r.close),
                _d(r.volume),
                int(r.is_complete),
                r.source_revision,
                iso_ts(r.received_at),
                iso_ts(r.available_at),
                ingested_at,
                r.dedupe_key,
                r.payload_hash,
                batch_id,
                r.schema_version,
            )
            for r in records
        ]
        return self._insert_many(
            """
            INSERT OR IGNORE INTO pm_candles (
                outcome_uid, market_uid, venue, interval, bucket_start, bucket_end,
                open, high, low, close, volume, is_complete, source_revision, received_at,
                available_at, ingested_at, dedupe_key, payload_hash, batch_id, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
            len(records),
            batch_id,
        )

    def write_market_links(self, records: list[MarketLinkRecord], *, batch_id: str) -> WriteResult:
        ingested_at = iso_ts(_now())
        payload = [
            (
                r.market_uid,
                r.venue,
                r.target_type,
                r.target_id,
                r.relation,
                _d(r.confidence),
                r.method,
                r.status,
                iso_ts(r.valid_from),
                iso_ts(r.valid_to),
                iso_ts(r.received_at),
                iso_ts(r.available_at),
                ingested_at,
                r.dedupe_key,
                r.payload_hash,
                batch_id,
                r.schema_version,
            )
            for r in records
        ]
        return self._insert_many(
            """
            INSERT OR IGNORE INTO pm_market_links (
                market_uid, venue, target_type, target_id, relation, confidence, method,
                status, valid_from, valid_to, received_at, available_at, ingested_at,
                dedupe_key, payload_hash, batch_id, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
            len(records),
            batch_id,
        )

    def upsert_proposition_links(
        self, records: list[PropositionLinkRecord], *, batch_id: str
    ) -> WriteResult:
        """命题级配对幂等写入（N0/N1）：同一自然键重复运行覆盖旧行。"""
        ingested_at = iso_ts(_now())
        payload = [
            (
                r.link_id,
                r.market_uid,
                r.venue,
                r.entity,
                r.news_title,
                r.news_action,
                _d(r.news_value),
                r.news_period,
                iso_ts(r.news_published_at),
                iso_ts(r.event_time),
                r.market_question,
                r.event_title,
                r.group_item_title,
                r.market_action,
                _d(r.market_value),
                _d(r.market_value_hi),
                r.market_period,
                r.kind,
                float(r.match_score),
                iso_ts(r.close_time),
                r.hours_to_expiry,
                r.resolution_outcome,
                r.outcome_label,
                r.news_rule_label,
                _d(r.p_pre),
                _d(r.pm_mom_24h),
                _d(r.expiry_return),
                r.evaluation_bucket,
                r.evidence_json,
                r.dedupe_key,
                r.payload_hash,
                batch_id,
                r.schema_version,
                ingested_at,
            )
            for r in records
        ]
        return self._insert_many(
            """
            INSERT OR REPLACE INTO pm_proposition_link (
                link_id, market_uid, venue, entity, news_title, news_action, news_value,
                news_period, news_published_at, event_time, market_question, event_title,
                group_item_title, market_action, market_value, market_value_hi, market_period,
                kind, match_score, close_time, hours_to_expiry, resolution_outcome,
                outcome_label, news_rule_label, p_pre, pm_mom_24h, expiry_return,
                evaluation_bucket, evidence_json, dedupe_key, payload_hash, batch_id,
                schema_version, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
            len(records),
            batch_id,
        )

    def load_proposition_links(self, *, entity: str | None = None, limit: int = 0) -> list[dict]:
        clauses: list[str] = []
        params: list[object] = []
        if entity:
            clauses.append("entity = ?")
            params.append(entity)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM pm_proposition_link {where} ORDER BY event_time DESC, link_id"
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        with self.connection() as conn:
            cursor = conn.execute(sql, params)
            columns = [item[0] for item in cursor.description or ()]
            return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]

    def write_resolutions(
        self, records: list[MarketResolutionRecord], *, batch_id: str
    ) -> WriteResult:
        ingested_at = iso_ts(_now())
        payload = [
            (
                r.market_uid,
                r.venue,
                r.source_market_id,
                r.resolved_outcome_id,
                r.resolved_outcome_uid,
                r.resolved_outcome_label,
                r.resolution_status,
                iso_ts(r.resolved_at),
                iso_ts(r.source_ts),
                iso_ts(r.received_at),
                iso_ts(r.available_at),
                ingested_at,
                r.resolution_source,
                _json(_record_flags(r.quality_flags, r.source_ts, r.received_at, r.available_at)),
                _json(r.missing_fields),
                r.dedupe_key,
                r.payload_hash,
                batch_id,
                r.source_protocol_version,
                r.schema_version,
            )
            for r in records
        ]
        return self._insert_many(
            """
            INSERT OR IGNORE INTO pm_market_resolutions (
                market_uid, venue, source_market_id, resolved_outcome_id,
                resolved_outcome_uid, resolved_outcome_label, resolution_status, resolved_at,
                source_ts, received_at, available_at, ingested_at, resolution_source,
                quality_flags, missing_fields, dedupe_key, payload_hash, batch_id,
                source_protocol_version, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
            len(records),
            batch_id,
        )

    def upsert_ingestion_run(self, record: IngestionRunRecord) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO pm_ingestion_runs (
                    batch_id, venue, job, cursor, window_start, window_end, started_at,
                    ended_at, status, read_count, written_count, rejected_count, error_code
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    cursor=excluded.cursor, ended_at=excluded.ended_at, status=excluded.status,
                    read_count=excluded.read_count, written_count=excluded.written_count,
                    rejected_count=excluded.rejected_count, error_code=excluded.error_code
                """,
                (
                    record.batch_id,
                    record.venue,
                    record.job,
                    record.cursor,
                    iso_ts(record.window_start),
                    iso_ts(record.window_end),
                    iso_ts(record.started_at),
                    iso_ts(record.ended_at),
                    record.status,
                    record.read_count,
                    record.written_count,
                    record.rejected_count,
                    record.error_code,
                ),
            )

    # ------------------------------------------------------------------ resolutions
    def load_resolutions(self, query: ResolutionQuery) -> list[MarketResolution]:
        as_of = iso_ts(query.as_of)
        clauses = ["available_at <= ?", "(source_ts IS NULL OR source_ts <= ?)"]
        params: list[object] = [as_of, as_of]
        if query.strict_history:
            clauses.append("source_ts IS NOT NULL")
        if not query.include_void:
            clauses.append("resolution_status = 'resolved'")
        if query.venues:
            clauses.append(f"venue IN ({','.join('?' for _ in query.venues)})")
            params.extend(query.venues)
        if query.market_uids:
            clauses.append(f"market_uid IN ({','.join('?' for _ in query.market_uids)})")
            params.extend(query.market_uids)
        if query.resolved_after is not None:
            clauses.append("resolved_at >= ?")
            params.append(iso_ts(query.resolved_after))
        if query.resolved_before is not None:
            clauses.append("resolved_at <= ?")
            params.append(iso_ts(query.resolved_before))

        sql = f"""
        SELECT * FROM (
            SELECT r.*, ROW_NUMBER() OVER (
                PARTITION BY market_uid
                ORDER BY resolved_at DESC, available_at DESC, ingested_at DESC, payload_hash DESC
            ) AS rn
            FROM pm_market_resolutions r
            WHERE {' AND '.join(clauses)}
        ) WHERE rn = 1
        ORDER BY market_uid
        """
        with self.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._resolution_from_row(row) for row in rows]

    @staticmethod
    def _resolution_from_row(row: tuple) -> MarketResolution:
        return MarketResolution(
            market_uid=row[0],
            venue=row[1],
            resolved_outcome_id=row[3],
            resolved_outcome_uid=row[4],
            resolved_outcome_label=row[5],
            resolution_status=row[6],
            resolved_at=parse_ts(row[7]),
            source_ts=parse_ts(row[8]),
            received_at=parse_ts(row[9]),
            available_at=parse_ts(row[10]),
            ingested_at=parse_ts(row[11]),
            resolution_source=row[12],
            quality_flags=_tuple_json(row[13]),
            missing_fields=_tuple_json(row[14]),
            dedupe_key=row[15],
            payload_hash=row[16],
            batch_id=row[17],
        )

    def _insert_many(
        self, sql: str, payload: list[tuple], read_count: int, batch_id: str
    ) -> WriteResult:
        if not payload:
            return WriteResult(batch_id, 0, 0)
        with self.connection() as conn:
            before = conn.total_changes
            conn.executemany(sql, payload)
            written = conn.total_changes - before
        return WriteResult(batch_id, read_count, written)

    # ------------------------------------------------------------------ quotes
    def load_outcome_quotes(self, query: QuoteQuery) -> list[OutcomeQuote]:
        if not query.outcome_uids:
            return []
        as_of = iso_ts(query.as_of)
        placeholders = ",".join("?" for _ in query.outcome_uids)
        strict = "AND source_ts IS NOT NULL" if query.strict_history else ""
        sql = f"""
        SELECT * FROM (
            SELECT q.*, ROW_NUMBER() OVER (
                PARTITION BY outcome_uid
                ORDER BY source_ts DESC, available_at DESC, ingested_at DESC, payload_hash DESC
            ) AS rn
            FROM pm_outcome_quotes q
            WHERE outcome_uid IN ({placeholders})
              AND available_at <= ?
              AND (source_ts IS NULL OR source_ts <= ?)
              {strict}
        ) WHERE rn = 1
        """
        params = (*query.outcome_uids, as_of, as_of)
        with self.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._quote_from_row(row) for row in rows]

    @staticmethod
    def _quote_from_row(row: tuple) -> OutcomeQuote:
        (
            outcome_uid,
            market_uid,
            venue,
            bid,
            ask,
            last,
            source_ts,
            received_at,
            available_at,
            ingested_at,
            quality_flags,
            missing_fields,
            derivation_method,
            dedupe_key,
            payload_hash,
            batch_id,
            _source_protocol_version,
            _schema_version,
            _rn,
        ) = row
        bid_d, ask_d, last_d = _dec(bid), _dec(ask), _dec(last)
        mid = (bid_d + ask_d) / Decimal("2") if bid_d is not None and ask_d is not None else None
        spread = ask_d - bid_d if bid_d is not None and ask_d is not None else None
        return OutcomeQuote(
            outcome_uid=outcome_uid,
            market_uid=market_uid,
            venue=venue,
            bid=bid_d,
            ask=ask_d,
            last=last_d,
            mid=mid,
            spread=spread,
            price_basis="two_sided_mid" if mid is not None else "last_only",
            source_ts=parse_ts(source_ts),
            received_at=parse_ts(received_at),
            available_at=parse_ts(available_at),
            ingested_at=parse_ts(ingested_at),
            quality_flags=_tuple_json(quality_flags),
            missing_fields=_tuple_json(missing_fields),
            dedupe_key=dedupe_key,
            payload_hash=payload_hash,
            batch_id=batch_id,
            derivation_method=derivation_method,
        )

    # ------------------------------------------------------------------ market views
    def load_market_view(self, query: MarketViewQuery) -> MarketViewBatch:
        as_of = iso_ts(query.as_of)
        clauses = ["available_at <= ?", "(source_updated_at IS NULL OR source_updated_at <= ?)"]
        params: list[object] = [as_of, as_of]
        if query.strict_history:
            clauses.append("source_updated_at IS NOT NULL")
        if query.venues:
            clauses.append(f"venue IN ({','.join('?' for _ in query.venues)})")
            params.extend(query.venues)
        if query.category:
            clauses.append("canonical_category = ?")
            params.append(query.category)
        if query.market_uids:
            clauses.append(f"market_uid IN ({','.join('?' for _ in query.market_uids)})")
            params.extend(query.market_uids)
        if query.query:
            clauses.append("LOWER(question || ' ' || event_title || ' ' || description) LIKE ?")
            params.append(f"%{query.query.lower()}%")
        if query.close_after:
            clauses.append("close_time >= ?")
            params.append(iso_ts(query.close_after))
        if query.close_before:
            clauses.append("close_time <= ?")
            params.append(iso_ts(query.close_before))
        for target_type, target_id in (
            ("topic", query.topic),
            ("symbol", query.symbol),
            ("entity", query.entity),
            ("standard_event", query.standard_event),
        ):
            if target_id:
                clauses.append("""
                    EXISTS (
                        SELECT 1 FROM pm_market_links l
                        WHERE l.market_uid = v.market_uid AND l.target_type = ?
                          AND l.target_id = ? AND l.status = 'active'
                          AND CAST(l.confidence AS REAL) >= 0.8
                          AND l.available_at <= ? AND l.valid_from <= ?
                          AND (l.valid_to IS NULL OR l.valid_to > ?)
                    )
                    """)
                params.extend((target_type, target_id, as_of, as_of, as_of))

        sql = f"""
        SELECT * FROM (
            SELECT v.*, ROW_NUMBER() OVER (
                PARTITION BY market_uid
                ORDER BY source_updated_at DESC, available_at DESC, ingested_at DESC,
                         market_version_id DESC
            ) AS rn
            FROM pm_market_versions v
            WHERE {' AND '.join(clauses)}
        ) WHERE rn = 1
        ORDER BY market_uid
        """
        with self.connection() as conn:
            catalog_rows = conn.execute(sql, params).fetchall()
            snapshots = self._latest_snapshots(conn, [r[1] for r in catalog_rows], query)
            links = self._visible_links(conn, [r[1] for r in catalog_rows], query.as_of)

        outcome_rows: dict[str, list[tuple]] = {}
        quote_uids: list[str] = []
        for row in catalog_rows:
            market_uid, version_id = row[1], row[0]
            with self.connection() as conn:
                outcomes = conn.execute(
                    """
                    SELECT outcome_uid, source_outcome_id, label, ordinal, outcome_type
                    FROM pm_outcomes
                    WHERE market_version_id = ? AND market_uid = ?
                    ORDER BY ordinal, outcome_uid
                    """,
                    (version_id, market_uid),
                ).fetchall()
            outcome_rows[market_uid] = outcomes
            quote_uids.extend(item[0] for item in outcomes)
        quotes = {
            item.outcome_uid: item
            for item in self.load_outcome_quotes(
                QuoteQuery(tuple(quote_uids), query.as_of, query.strict_history)
            )
        }

        items = []
        for row in catalog_rows:
            market_uid = row[1]
            outcome_views = tuple(
                OutcomeView(
                    outcome_uid=item[0],
                    source_outcome_id=item[1],
                    label=item[2],
                    ordinal=item[3],
                    outcome_type=item[4],
                    quote=quotes.get(item[0]),
                )
                for item in outcome_rows[market_uid]
            )
            items.append(self._market_view_from_row(row, outcome_views, snapshots, links))
        return MarketViewBatch(tuple(items), ensure_utc(query.as_of))

    def _latest_snapshots(
        self, conn, market_uids: list[str], query: MarketViewQuery
    ) -> dict[str, MarketSnapshot]:
        if not market_uids:
            return {}
        as_of = iso_ts(query.as_of)
        placeholders = ",".join("?" for _ in market_uids)
        strict = "AND source_ts IS NOT NULL" if query.strict_history else ""
        rows = conn.execute(
            f"""
            SELECT * FROM (
                SELECT s.*, ROW_NUMBER() OVER (
                    PARTITION BY market_uid
                    ORDER BY source_ts DESC, available_at DESC, ingested_at DESC, payload_hash DESC
                ) AS rn
                FROM pm_market_snapshots s
                WHERE market_uid IN ({placeholders})
                  AND available_at <= ? AND (source_ts IS NULL OR source_ts <= ?) {strict}
            ) WHERE rn = 1
            """,
            (*market_uids, as_of, as_of),
        ).fetchall()
        return {row[0]: self._snapshot_from_row(row) for row in rows}

    @staticmethod
    def _snapshot_from_row(row: tuple) -> MarketSnapshot:
        return MarketSnapshot(
            market_uid=row[0],
            venue=row[1],
            status=row[2],
            is_tradeable=bool(row[3]),
            volume_24h=_dec(row[4]),
            volume_total=_dec(row[5]),
            open_interest=_dec(row[6]),
            liquidity=_dec(row[7]),
            volume_unit=row[8],
            notional_usd=_dec(row[9]),
            source_ts=parse_ts(row[10]),
            received_at=parse_ts(row[11]),
            available_at=parse_ts(row[12]),
            ingested_at=parse_ts(row[13]),
            quality_flags=_tuple_json(row[14]),
            missing_fields=_tuple_json(row[15]),
        )

    def _visible_links(
        self, conn, market_uids: list[str], as_of_dt: datetime
    ) -> dict[str, list[MarketLink]]:
        if not market_uids:
            return {}
        as_of = iso_ts(as_of_dt)
        placeholders = ",".join("?" for _ in market_uids)
        rows = conn.execute(
            f"""
            SELECT * FROM (
                SELECT l.*, ROW_NUMBER() OVER (
                    PARTITION BY market_uid, target_type, target_id, relation, valid_from
                    ORDER BY available_at DESC, ingested_at DESC, payload_hash DESC
                ) AS rn
                FROM pm_market_links l
                WHERE market_uid IN ({placeholders}) AND available_at <= ?
                  AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)
            ) WHERE rn = 1
            ORDER BY market_uid, target_type, target_id
            """,
            (*market_uids, as_of, as_of, as_of),
        ).fetchall()
        result: dict[str, list[MarketLink]] = {}
        for row in rows:
            link = MarketLink(
                market_uid=row[0],
                target_type=row[2],
                target_id=row[3],
                relation=row[4],
                confidence=Decimal(row[5]),
                method=row[6],
                status=row[7],
                valid_from=parse_ts(row[8]),
                valid_to=parse_ts(row[9]),
                available_at=parse_ts(row[11]),
            )
            result.setdefault(link.market_uid, []).append(link)
        return result

    @staticmethod
    def _market_view_from_row(
        row: tuple,
        outcomes: tuple[OutcomeView, ...],
        snapshots: dict[str, MarketSnapshot],
        links: dict[str, list[MarketLink]],
    ) -> MarketView:
        return MarketView(
            market_uid=row[1],
            event_uid=row[2],
            venue=row[3],
            source_market_id=row[1].split(":", 1)[1],
            market_version_id=row[0],
            event_title=row[4],
            question=row[5],
            description=row[6],
            source_category=row[7],
            canonical_category=row[8],
            close_time=parse_ts(row[9]),
            rules_text=row[10],
            resolution_source=row[11],
            rules_hash=row[12],
            source_url=row[13],
            source_updated_at=parse_ts(row[14]),
            catalog_available_at=parse_ts(row[17]),
            source_protocol_version=row[22],
            schema_version=row[23],
            outcomes=outcomes,
            snapshot=snapshots.get(row[1]),
            links=tuple(links.get(row[1], ())),
        )

    # ------------------------------------------------------------------ history
    def load_outcome_history(self, query: OutcomeHistoryQuery) -> list[OutcomeHistoryPoint]:
        as_of = iso_ts(min(ensure_utc(query.as_of), ensure_utc(query.end)))
        start, end = iso_ts(query.start), iso_ts(query.end)
        with self.connection() as conn:
            if query.interval == "raw":
                rows = conn.execute(
                    """
                    SELECT * FROM (
                        SELECT q.*, ROW_NUMBER() OVER (
                            PARTITION BY outcome_uid, source_ts
                            ORDER BY available_at DESC, ingested_at DESC, payload_hash DESC
                        ) AS history_rn
                        FROM pm_outcome_quotes q
                        WHERE outcome_uid = ? AND source_ts IS NOT NULL
                          AND source_ts >= ? AND source_ts <= ?
                          AND available_at <= ? AND source_ts <= ?
                    ) WHERE history_rn = 1
                    ORDER BY source_ts
                    """,
                    (query.outcome_uid, start, end, iso_ts(query.as_of), as_of),
                ).fetchall()
                return [self._history_quote(row) for row in rows]
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT c.*, ROW_NUMBER() OVER (
                        PARTITION BY outcome_uid, interval, bucket_start
                        ORDER BY available_at DESC, ingested_at DESC, payload_hash DESC
                    ) AS history_rn
                    FROM pm_candles c
                    WHERE outcome_uid = ? AND interval = ?
                      AND bucket_start >= ? AND bucket_start <= ?
                      AND available_at <= ? AND bucket_start <= ?
                ) WHERE history_rn = 1
                ORDER BY bucket_start
                """,
                (
                    query.outcome_uid,
                    query.interval,
                    start,
                    end,
                    iso_ts(query.as_of),
                    as_of,
                ),
            ).fetchall()
            return [self._history_candle(row) for row in rows]

    @staticmethod
    def _history_quote(row: tuple) -> OutcomeHistoryPoint:
        bid, ask = _dec(row[3]), _dec(row[4])
        return OutcomeHistoryPoint(
            outcome_uid=row[0],
            source_ts=parse_ts(row[6]),
            available_at=parse_ts(row[8]),
            received_at=parse_ts(row[7]),
            mid=(bid + ask) / Decimal("2") if bid is not None and ask is not None else None,
            bid=bid,
            ask=ask,
            quality_flags=_tuple_json(row[10]),
        )

    @staticmethod
    def _history_candle(row: tuple) -> OutcomeHistoryPoint:
        return OutcomeHistoryPoint(
            outcome_uid=row[0],
            source_ts=parse_ts(row[4]),
            available_at=parse_ts(row[14]),
            received_at=parse_ts(row[13]),
            close=_dec(row[9]),
            open=_dec(row[6]),
            high=_dec(row[7]),
            low=_dec(row[8]),
            volume=_dec(row[10]),
            interval=row[3],
            is_complete=bool(row[11]),
        )
