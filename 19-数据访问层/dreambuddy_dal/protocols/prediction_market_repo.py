"""预测市场 Repository 公共协议；消费方不得依赖 SQLite 实现细节。"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from dreambuddy_dal.models.prediction_market import (
    IngestionRunRecord,
    MarketCatalogRecord,
    MarketLinkRecord,
    MarketResolution,
    MarketResolutionRecord,
    MarketSnapshotRecord,
    MarketViewBatch,
    MarketViewQuery,
    OutcomeHistoryPoint,
    OutcomeHistoryQuery,
    OutcomeQuote,
    OutcomeQuoteRecord,
    PredictionCandleRecord,
    PredictionTradeRecord,
    PropositionLinkRecord,
    QuoteQuery,
    ResolutionQuery,
    WriteResult,
)


@runtime_checkable
class PredictionMarketRepository(Protocol):
    def write_catalog(
        self, records: list[MarketCatalogRecord], *, batch_id: str
    ) -> WriteResult: ...

    def append_market_snapshots(
        self, records: list[MarketSnapshotRecord], *, batch_id: str
    ) -> WriteResult: ...

    def append_outcome_quotes(
        self, records: list[OutcomeQuoteRecord], *, batch_id: str
    ) -> WriteResult: ...

    def append_trades(
        self, records: list[PredictionTradeRecord], *, batch_id: str
    ) -> WriteResult: ...

    def append_candles(
        self, records: list[PredictionCandleRecord], *, batch_id: str
    ) -> WriteResult: ...

    def write_market_links(
        self, records: list[MarketLinkRecord], *, batch_id: str
    ) -> WriteResult: ...

    def write_resolutions(
        self, records: list[MarketResolutionRecord], *, batch_id: str
    ) -> WriteResult: ...

    def upsert_proposition_links(
        self, records: list[PropositionLinkRecord], *, batch_id: str
    ) -> WriteResult: ...

    def load_proposition_links(
        self, *, entity: str | None = None, limit: int = 0
    ) -> list[dict]: ...

    def load_market_view(self, query: MarketViewQuery) -> MarketViewBatch: ...

    def load_resolutions(self, query: ResolutionQuery) -> list[MarketResolution]: ...

    def load_outcome_quotes(self, query: QuoteQuery) -> list[OutcomeQuote]: ...

    def load_outcome_history(self, query: OutcomeHistoryQuery) -> list[OutcomeHistoryPoint]: ...

    def upsert_ingestion_run(self, record: IngestionRunRecord) -> None: ...
