"""prediction market resolution results (PIT)

Revision ID: 0003_pm_resolutions
Revises: 0002_prediction_market
Create Date: 2026-12-01
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0003_pm_resolutions"
down_revision: Union[str, None] = "0002_prediction_market"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from dreambuddy_dal.implementations.sqlite_unified.schema_init import (
        _CREATE_INDEXES_SQL,
        _CREATE_TABLES_SQL,
    )

    for sql in _CREATE_TABLES_SQL:
        if "CREATE TABLE IF NOT EXISTS pm_market_resolutions" in sql:
            op.execute(sql)
    for sql in _CREATE_INDEXES_SQL:
        if "idx_pm_resolutions_" in sql:
            op.execute(sql)


def downgrade() -> None:
    for index in ("idx_pm_resolutions_resolved", "idx_pm_resolutions_asof"):
        op.execute(f"DROP INDEX IF EXISTS {index}")
    op.execute("DROP TABLE IF EXISTS pm_market_resolutions")
