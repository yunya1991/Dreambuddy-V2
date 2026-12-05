"""29 读取 18→19 DAL 预测市场数据的单测（SPEC-29 PM / PM-DAL 对齐）。"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

BASE_DIR = Path(__file__).resolve().parents[1]
for _path in (BASE_DIR, BASE_DIR / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import pm_n6_poly_size_snapshot as size_snapshot  # noqa: E402
from event_driven import pm_dal_source  # noqa: E402

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


class FakeRepo:
    def __init__(self, views, history=None):
        self.views = list(views)
        self.history = history or {}
        self.queries: list = []

    def load_market_view(self, query):
        self.queries.append(query)
        return SimpleNamespace(items=tuple(self.views), as_of=query.as_of)

    def load_outcome_history(self, query):
        return self.history.get(query.outcome_uid, [])


def _snapshot(**overrides):
    base = {
        "market_uid": "polymarket:3215006",
        "venue": "polymarket",
        "status": "active",
        "is_tradeable": True,
        "volume_24h": Decimal("1200"),
        "volume_total": Decimal("50000"),
        "open_interest": Decimal("8000"),
        "liquidity": Decimal("3000"),
        "volume_unit": "shares",
        "notional_usd": None,
        "source_ts": NOW - timedelta(hours=1),
        "received_at": NOW,
        "available_at": NOW,
        "ingested_at": NOW,
        "quality_flags": (),
        "missing_fields": (),
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _view(uid="polymarket:3215006", question="Fed decision in December 2026: 25 bps cut"):
    return SimpleNamespace(
        market_uid=uid,
        event_uid="event:fed-dec",
        venue="polymarket",
        source_market_id=uid.partition(":")[2],
        market_version_id="v1",
        event_title="Fed decision in December 2026",
        question=question,
        description="",
        source_category=None,
        canonical_category="rates",
        close_time=datetime(2026, 12, 10, tzinfo=timezone.utc),
        rules_text=None,
        resolution_source=None,
        rules_hash="h",
        source_url="",
        source_updated_at=None,
        catalog_available_at=NOW,
        source_protocol_version="v1",
        schema_version="v1",
        outcomes=(
            SimpleNamespace(
                outcome_uid="pm-outcome-yes",
                source_outcome_id="1",
                label="Yes",
                ordinal=0,
                outcome_type="binary",
                quote=None,
            ),
            SimpleNamespace(
                outcome_uid="pm-outcome-no",
                source_outcome_id="2",
                label="No",
                ordinal=1,
                outcome_type="binary",
                quote=None,
            ),
        ),
        snapshot=_snapshot(),
        links=(),
    )


def test_pm_tables_available_checks_without_creating(tmp_path):
    db = tmp_path / "dal.db"
    sqlite3.connect(db).close()
    assert pm_dal_source.pm_tables_available(db) is False
    conn = sqlite3.connect(db)
    for table in ("pm_markets", "pm_market_versions", "pm_outcomes", "pm_market_snapshots"):
        conn.execute(f"CREATE TABLE {table} (id TEXT)")
    conn.commit()
    conn.close()
    assert pm_dal_source.pm_tables_available(db) is True


def test_load_active_market_dicts_converts_dal_view():
    repo = FakeRepo([_view()])
    markets, meta = pm_dal_source.load_active_market_dicts(now=NOW, ahead_days=90, repo=repo)
    assert meta["available"] is True and meta["views"] == 1
    assert markets == [
        {
            "id": "3215006",
            "question": "Fed decision in December 2026: 25 bps cut",
            "groupItemTitle": "",
            "endDate": "2026-12-10T00:00:00+00:00",
            "closed": False,
            "events": [{"title": "Fed decision in December 2026"}],
        }
    ]
    query = repo.queries[0]
    assert query.venues == ("polymarket",)
    assert query.close_after == NOW
    assert query.close_before == NOW + timedelta(days=90)


def test_load_active_market_dicts_degrades_when_tables_missing(tmp_path):
    markets, meta = pm_dal_source.load_active_market_dicts(tmp_path / "missing.db", now=NOW)
    assert markets == []
    assert meta == {"available": False, "reason": "pm_tables_missing"}


def test_load_snapshot_fields_is_pit_and_maps_gamma_fields():
    repo = FakeRepo([_view()])
    fields, meta = pm_dal_source.load_snapshot_fields(
        uids=["polymarket:3215006"], as_of=NOW, repo=repo
    )
    assert meta == {"available": True, "views": 1, "with_snapshot": 1}
    entry = fields["polymarket:3215006"]
    assert entry["fields"]["volume24hr"] == 1200.0
    assert entry["fields"]["openInterest"] == 8000.0
    assert entry["fields"]["volumeNum"] == 50000.0
    assert entry["fields"]["liquidity"] == 3000.0
    assert entry["status"] == "active"
    assert repo.queries[0].market_uids == ("polymarket:3215006",)
    assert repo.queries[0].as_of == NOW


def test_dal_snapshot_feeds_select_size_priority():
    entry = pm_dal_source.load_snapshot_fields(
        uids=["polymarket:3215006"], as_of=NOW, repo=FakeRepo([_view()])
    )[0]["polymarket:3215006"]
    selected = size_snapshot.select_size(entry["fields"])
    assert selected == {"size": 1200.0, "source": "volume_24h"}

    no_24h = _view()
    no_24h.snapshot = _snapshot(volume_24h=None, open_interest=None, volume_total=Decimal("77"))
    entry = pm_dal_source.load_snapshot_fields(
        uids=["polymarket:3215006"], as_of=NOW, repo=FakeRepo([no_24h])
    )[0]["polymarket:3215006"]
    assert size_snapshot.select_size(entry["fields"]) == {"size": 77.0, "source": "volume_total"}


def test_load_hourly_prices_uses_yes_outcome_and_pit_as_of():
    points = [
        SimpleNamespace(source_ts=NOW - timedelta(hours=3), mid=Decimal("0.62"), close=None),
        SimpleNamespace(source_ts=NOW - timedelta(hours=2), mid=None, close=Decimal("0.64")),
        SimpleNamespace(source_ts=NOW - timedelta(hours=1), mid=Decimal("0"), close=None),
    ]
    repo = FakeRepo([_view()], history={"pm-outcome-yes": points})
    hourly, meta = pm_dal_source.load_hourly_prices(
        market_uid="polymarket:3215006",
        close_ts=datetime(2026, 12, 10, tzinfo=timezone.utc),
        repo=repo,
    )
    assert meta["available"] is True and meta["points"] == 3
    assert hourly[int((NOW - timedelta(hours=3)).timestamp()) // 3600] == 0.62
    assert hourly[int((NOW - timedelta(hours=2)).timestamp()) // 3600] == 0.64
    assert len(hourly) == 2  # 0 价被剔除
    assert repo.queries[0].as_of == datetime(2026, 12, 10, tzinfo=timezone.utc)
