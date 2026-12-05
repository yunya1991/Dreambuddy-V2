"""Polymarket 未到期市场刷新 + 经济日历过滤单测（SPEC-29 / P2b）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
for _path in (BASE_DIR, BASE_DIR / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import pm_n6_market_refresh as refresh  # noqa: E402
from event_driven.macro_calendar_source import MacroRelease  # noqa: E402
from event_driven.pm_proposition import Proposition  # noqa: E402

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


def _release(event_id: str, event_type: str, iso: str, title: str = "") -> MacroRelease:
    return MacroRelease(
        event_id=event_id,
        event_type=event_type,
        subtype=event_type,
        release_at=datetime.fromisoformat(iso).replace(tzinfo=timezone.utc),
        title=title or event_id,
    )


def _market(uid: str, question: str, close_time: str) -> dict:
    return {
        "market_uid": uid,
        "question": question,
        "event_title": question,
        "group_item_title": "",
        "close_time": close_time,
    }


def test_normalize_market_uses_event_title_and_keeps_p1_fields():
    normalized = refresh.normalize_market(
        {
            "id": 123,
            "question": "Will CPI be above 3.0% in December?",
            "groupItemTitle": "Above 3.0%",
            "endDate": "2027-01-14T00:00:00Z",
            "events": [{"title": "CPI December 2026"}],
        }
    )
    assert normalized == {
        "market_uid": "polymarket:123",
        "question": "Will CPI be above 3.0% in December?",
        "group_item_title": "Above 3.0%",
        "event_title": "CPI December 2026",
        "close_time": "2027-01-14T00:00:00Z",
    }
    assert refresh.normalize_market({"question": "no id"}) is None


def test_extract_raw_markets_drops_non_proposition_and_dedupes():
    raw, counts = refresh.extract_raw_markets(
        [
            {
                "id": "1",
                "question": "Will CPI be above 3.0% in December?",
                "endDate": "2027-01-14T00:00:00Z",
            },
            {
                "id": "1",
                "question": "Will CPI be above 3.0% in December?",
                "endDate": "2027-01-14T00:00:00Z",
            },
            {"id": "2", "question": "Will Team A win the cup?", "endDate": "2027-01-10T00:00:00Z"},
            {"id": "3", "question": "Will CPI be above 3.0%?", "endDate": ""},
        ]
    )
    assert [item["market_uid"] for item in raw] == ["polymarket:1"]
    assert raw[0]["proposition"]["entity"] == "cpi"
    assert counts["no_proposition"] == 1
    assert counts["duplicate_market"] == 1
    assert counts["missing_close_time"] == 1


def test_releases_by_type_only_keeps_future_events():
    releases = [
        _release("past-cpi", "cpi", "2026-11-10T13:30:00"),
        _release("next-cpi", "cpi", "2026-12-15T13:30:00"),
        _release("next-fomc", "fomc", "2027-01-27T19:00:00"),
    ]
    grouped = refresh.releases_by_type(releases, now=NOW)
    assert list(grouped) == ["cpi", "fomc"]
    assert [item.event_id for item in grouped["cpi"]] == ["next-cpi"]


def test_release_period_uses_data_month_from_title():
    cpi = _release(
        "cpi-nov",
        "cpi",
        "2026-12-10T13:30:00",
        "Consumer Price Index for November 2026",
    )
    fomc = _release(
        "fomc-dec",
        "fomc",
        "2026-12-09T19:00:00",
        "FOMC statement December 9, 2026",
    )
    fallback = _release("nfp-jan", "nfp", "2027-01-08T13:30:00", "Employment Situation")
    assert refresh.release_period(cpi) == "2026-11"
    assert refresh.release_period(fomc) == "2026-12"
    assert refresh.release_period(fallback) == "2026-12"


def test_match_release_prefers_period_and_reports_mismatch():
    grouped = refresh.releases_by_type(
        [
            _release(
                "cpi-nov",
                "cpi",
                "2026-12-10T13:30:00",
                "Consumer Price Index for November 2026",
            ),
            _release(
                "fomc-dec",
                "fomc",
                "2026-12-09T19:00:00",
                "FOMC statement December 9, 2026",
            ),
        ],
        now=NOW,
    )
    close = datetime(2026, 12, 14, tzinfo=timezone.utc)
    prop = Proposition("cpi", "above", 3.0, "2026-11", "yoy")
    matched, reason = refresh.match_release(prop, close, grouped, window_days=14)
    assert reason == "period"
    assert matched["event_id"] == "cpi-nov"
    assert matched["event_period"] == "2026-11"
    assert matched["match_reason"] == "period"

    wrong_period = Proposition("cpi", "above", 3.0, "2026-10", "yoy")
    matched, reason = refresh.match_release(wrong_period, close, grouped, window_days=14)
    assert matched is None
    assert reason == "period_mismatch"


def test_match_release_window_fallback_only_without_period():
    grouped = refresh.releases_by_type([_release("cpi-dec", "cpi", "2026-12-15T13:30:00")], now=NOW)
    no_period = Proposition("cpi", "above", 3.0, "", "yoy")
    matched, reason = refresh.match_release(
        no_period, datetime(2026, 12, 20, tzinfo=timezone.utc), grouped, window_days=14
    )
    assert reason == "close_window"
    assert matched["event_id"] == "cpi-dec"

    too_late = refresh.match_release(
        no_period, datetime(2027, 2, 20, tzinfo=timezone.utc), grouped, window_days=14
    )
    assert too_late == (None, "outside_window")

    # 有 period 但不匹配时不允许用窗口兜底，避免跨年误配。
    mismatched = Proposition("cpi", "above", 3.0, "2026-10", "yoy")
    assert refresh.match_release(
        mismatched, datetime(2026, 12, 20, tzinfo=timezone.utc), grouped, window_days=14
    ) == (None, "period_mismatch")


def test_match_release_unmapped_entity_is_skipped():
    grouped = refresh.releases_by_type([_release("nfp-dec", "nfp", "2026-12-04T13:30:00")], now=NOW)
    u3 = Proposition("u3", "above", 4.5, "2026-12", "rate")
    assert refresh.match_release(
        u3, datetime(2026, 12, 20, tzinfo=timezone.utc), grouped, window_days=14
    ) == (None, "unmapped_entity")


def test_filter_markets_keeps_only_future_aligned_and_reports_reasons():
    raw = [
        _market(
            "polymarket:1",
            "Will CPI be above 3.0% in November 2026?",
            "2026-12-14T00:00:00Z",
        ),
        _market(
            "polymarket:2",
            "Fed decision in December 2026: 25 bps cut",
            "2026-12-10T00:00:00Z",
        ),
        _market(
            "polymarket:3",
            "Will the unemployment rate be above 4.5% in December?",
            "2027-01-14T00:00:00Z",
        ),
        _market("polymarket:4", "Will CPI be above 3.0% in October 2026?", "2026-12-14T00:00:00Z"),
        _market("polymarket:5", "Will CPI be above 3.0%?", "2026-11-01T00:00:00Z"),
    ]
    result = refresh.filter_markets(
        raw,
        [
            _release(
                "cpi-nov",
                "cpi",
                "2026-12-10T13:30:00",
                "Consumer Price Index for November 2026",
            ),
            _release(
                "fomc-dec",
                "fomc",
                "2026-12-09T19:00:00",
                "FOMC statement December 9, 2026",
            ),
            _release(
                "past-cpi",
                "cpi",
                "2026-11-10T13:30:00",
                "Consumer Price Index for October 2026",
            ),
        ],
        now=NOW,
        window_days=14,
    )
    kept = {item["market_uid"]: item for item in result["markets"]}
    assert set(kept) == {"polymarket:1", "polymarket:2"}
    assert kept["polymarket:1"]["calendar"]["event_id"] == "cpi-nov"
    assert kept["polymarket:2"]["calendar"]["event_id"] == "fomc-dec"
    assert result["counts"]["unmapped_entity"] == 1
    assert result["counts"]["period_mismatch"] == 1
    assert result["counts"]["expired"] == 1


def test_filter_markets_empty_calendar_yields_no_matches():
    raw = [
        _market(
            "polymarket:1",
            "Will CPI be above 3.0% in December?",
            "2027-01-14T00:00:00Z",
        )
    ]
    result = refresh.filter_markets(raw, [], now=NOW, window_days=14)
    assert result["markets"] == []
    assert result["counts"] == {"no_upcoming_calendar": 1}


def test_filter_markets_does_not_match_past_release():
    raw = [
        _market(
            "polymarket:1",
            "Will CPI be above 3.0% in November 2026?",
            "2026-12-14T00:00:00Z",
        )
    ]
    result = refresh.filter_markets(
        raw,
        [_release("past-cpi", "cpi", "2026-11-10T13:30:00")],
        now=NOW,
        window_days=14,
    )
    assert result["markets"] == []
    assert result["counts"] == {"no_upcoming_calendar": 1}


def test_write_watchlist_merges_dedupes_and_preserves_other_venue(tmp_path):
    """P2：把发现的阶梯市场写入 18 域 runtime watchlist，合并去重且不破坏其他 venue。"""
    p = tmp_path / "prediction_watchlist.json"
    p.write_text(json.dumps({"kalshi": ["k1", "k2"], "polymarket": ["existing1"]}))
    n = refresh.write_watchlist(
        p,
        [
            "polymarket:new1",
            "polymarket:existing1",
            "polymarket:new2",
            "kalshi:k3",
            "bad_uid_no_colon",
        ],
    )
    data = json.loads(p.read_text())
    assert n == 6  # polymarket 3 + kalshi 3
    assert data["polymarket"] == ["existing1", "new1", "new2"]  # 去重保序
    assert data["kalshi"] == ["k1", "k2", "k3"]  # 其他 venue 保留
    assert data["source"] == "pm_n6_market_refresh"
    assert "updated_at" in data


def test_write_watchlist_creates_new_file(tmp_path):
    p = tmp_path / "prediction_watchlist.json"
    n = refresh.write_watchlist(p, ["polymarket:cpi_nov_above_3", "kalshi:fed_cut"])
    data = json.loads(p.read_text())
    assert n == 2
    assert data["polymarket"] == ["cpi_nov_above_3"]
    assert data["kalshi"] == ["fed_cut"]
