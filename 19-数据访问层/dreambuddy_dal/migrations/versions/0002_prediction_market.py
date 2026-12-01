"""prediction market P0 tables and indexes

Revision ID: 0002_prediction_market
Revises: 0001_v1_initial_schema
Create Date: 2026-12-01
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0002_prediction_market"
down_revision: Union[str, None] = "0001_v1_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from dreambuddy_dal.implementations.sqlite_unified.schema_init import (
        _CREATE_INDEXES_SQL,
        _CREATE_TABLES_SQL,
    )

    for sql in _CREATE_TABLES_SQL:
        if "CREATE TABLE IF NOT EXISTS pm_" in sql:
            op.execute(sql)
    for sql in _CREATE_INDEXES_SQL:
        if "idx_pm_" in sql:
            op.execute(sql)


def downgrade() -> None:
    for table in (
        "pm_ingestion_runs",
        "pm_market_links",
        "pm_candles",
        "pm_trades",
        "pm_outcome_quotes",
        "pm_market_snapshots",
        "pm_outcomes",
        "pm_market_versions",
        "pm_markets",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
