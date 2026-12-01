from __future__ import annotations

from dreambuddy_dal.connection import get_sqlite_connection
from dreambuddy_dal.implementations.sqlite_unified.schema_init import init_db_schema


def test_public_prediction_market_exports_and_factories(monkeypatch, tmp_path):
    import dreambuddy_dal
    import dreambuddy_dal.di as di
    from dreambuddy_dal import (
        PredictionMarketQueryService,
        PredictionMarketRepository,
        get_prediction_market_query_service,
        get_prediction_market_repo,
    )

    db_path = tmp_path / "factory.db"
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DAL_DB_PATH", str(db_path))
    monkeypatch.setenv("DB_BACKEND", "sqlite_unified")
    di._INSTANCES.clear()
    with get_sqlite_connection(str(db_path)) as conn:
        init_db_schema(conn)

    repo = get_prediction_market_repo()
    service = get_prediction_market_query_service()
    assert isinstance(repo, PredictionMarketRepository)
    assert isinstance(service, PredictionMarketQueryService)
    assert service.repository is repo
    assert get_prediction_market_query_service() is service
    for name in (
        "MarketCatalogRecord",
        "MarketSnapshotRecord",
        "OutcomeQuoteRecord",
        "HotlistQuery",
        "MarketSearchQuery",
        "OutcomeHistoryQuery",
    ):
        assert name in dreambuddy_dal.__all__
        assert hasattr(dreambuddy_dal, name)


def test_prediction_market_does_not_silently_fall_back_to_legacy(monkeypatch, tmp_path):
    import pytest

    from dreambuddy_dal import get_prediction_market_repo

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DB_BACKEND", "json_legacy")
    with pytest.raises(NotImplementedError, match="sqlite_unified"):
        get_prediction_market_repo()
