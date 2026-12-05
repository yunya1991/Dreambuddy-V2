"""Treasury auction collector 测试 — mock TA_WS，验证尾差/投标倍数解析与过滤。"""

from __future__ import annotations

import pytest
from data_center.collectors.macro import treasury_auction_collector as auction_mod
from data_center.collectors.macro.treasury_auction_collector import TreasuryAuctionCollector


class _FakeResp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _item(**over):
    base = {
        "competitiveAuctionCloseDate": "2026-11-25T00:00:00",
        "cusip": "91282CRX1",
        "securityType": "Note",
        "securityTerm": "7-Year",
        "highYield": "4.708",
        "medianYield": "4.640",
        "bidToCoverRatio": "2.43",
        "offeringAmount": "44000000000",
    }
    base.update(over)
    return base


def test_note_tail_and_bid_to_cover_parsed(mocker):
    mocker.patch(
        "data_center.collectors.macro.treasury_auction_collector.requests.get",
        return_value=_FakeResp([_item()]),
    )
    recs = TreasuryAuctionCollector().fetch({})
    assert len(recs) == 1
    r = recs[0]
    assert r.source == "treasury"
    assert r.sub_category == "treasury_auction"
    # tail = (4.708 − 4.640) × 100 = 6.8 bp
    assert r.metrics["tail_bp"] == pytest.approx(6.8)
    assert r.metrics["bid_to_cover"] == pytest.approx(2.43)
    assert r.metrics["long_supply_bn"] == pytest.approx(44.0)
    assert r.metrics["date"] == "2026-11-25"


def test_bill_uses_high_rate_for_tail(mocker):
    mocker.patch(
        "data_center.collectors.macro.treasury_auction_collector.requests.get",
        return_value=_FakeResp(
            [
                _item(
                    securityType="Bill",
                    highYield="",
                    medianYield="",
                    highRate="5.200",
                    medianRate="5.120",
                )
            ]
        ),
    )
    recs = TreasuryAuctionCollector().fetch({})
    assert recs[0].metrics["tail_bp"] == pytest.approx(8.0)


def test_filters_items_without_close_date_or_yield(mocker):
    mocker.patch(
        "data_center.collectors.macro.treasury_auction_collector.requests.get",
        return_value=_FakeResp(
            [
                _item(competitiveAuctionCloseDate=""),  # 缺日期 → skip
                _item(highYield="", medianYield="", highRate=""),  # 缺尾差对 → skip
                _item(bidToCoverRatio=""),  # 缺投标倍数 → skip
                _item(),  # 有效
            ]
        ),
    )
    assert len(TreasuryAuctionCollector().fetch({})) == 1


def test_default_window_uses_90_day_date_range(mocker):
    spy = mocker.patch(
        "data_center.collectors.macro.treasury_auction_collector.requests.get",
        return_value=_FakeResp([]),
    )
    TreasuryAuctionCollector().fetch({})
    spy.assert_called_once()
    params = spy.call_args.kwargs.get("params") or spy.call_args.args[1]
    assert params["format"] == "json"
    assert "startDate" in params and "endDate" in params


def test_historical_skips_date_filter(mocker):
    spy = mocker.patch(
        "data_center.collectors.macro.treasury_auction_collector.requests.get",
        return_value=_FakeResp([_item()]),
    )
    TreasuryAuctionCollector().fetch({"historical": True})
    params = spy.call_args.kwargs.get("params") or spy.call_args.args[1]
    assert "startDate" not in params and "endDate" not in params


def test_non_list_response_returns_empty(mocker):
    mocker.patch(
        "data_center.collectors.macro.treasury_auction_collector.requests.get",
        return_value=_FakeResp({"error": "x"}),
    )
    assert TreasuryAuctionCollector().fetch({}) == []


def test_same_date_different_cusip_have_distinct_dedupe_key(mocker):
    """同日多场拍卖（不同 cusip）必须产生不同 dedupe_key，否则 QualityGate 会因
    DUPLICATE_DETECTED 拦截整批，导致定时增量写不进 mm_metrics。"""
    from data_center.storage.cache import dedupe_key

    mocker.patch(
        "data_center.collectors.macro.treasury_auction_collector.requests.get",
        return_value=_FakeResp(
            [
                _item(cusip="91282CRX1"),  # 7-Year Note
                _item(cusip="912797VT1"),  # 6-Week Bill（同日拍卖）
            ]
        ),
    )
    recs = TreasuryAuctionCollector().fetch({})
    assert len(recs) == 2
    # 两条记录都带 key=cusip 作为 stable_id 消歧字段
    assert recs[0].metrics.get("key") == "91282CRX1"
    assert recs[1].metrics.get("key") == "912797VT1"
    assert dedupe_key(recs[0]) != dedupe_key(recs[1])


def test_upcoming_events_are_scheduled_and_group_same_day_by_last_close():
    items = [
        _item(
            cusip="912797WK9",
            securityType="Bill",
            competitiveAuctionCloseDate="2026-12-07T00:00:00",
            competitiveAuctionCloseTime="11:30 AM",
            announcementDate="2026-12-03T00:00:00",
            bidToCoverRatio="",
            highYield="",
            medianYield="",
        ),
        _item(
            cusip="91282CAB7",
            securityType="Note",
            competitiveAuctionCloseDate="2026-12-07T00:00:00",
            competitiveAuctionCloseTime="1:00 PM",
            announcementDate="2026-12-04T00:00:00",
            bidToCoverRatio="",
            highYield="",
            medianYield="",
        ),
    ]

    events = auction_mod.upcoming_events(items)

    assert len(events) == 1
    event = events[0]
    assert event["event_id"] == "auction:2026-12-07"
    assert event["event_time"] == "2026-12-07T18:00:00Z"
    assert event["available_at"] == "2026-12-03T05:00:00Z"
    assert event["status"] == "scheduled"
    assert event["subtype"] == "upcoming"
    assert event["auction_count"] == 2
    assert event["cusips"] == ["912797WK9", "91282CAB7"]
    assert "actual" not in event and "forecast" not in event and "previous" not in event


def test_upcoming_events_skip_incomplete_rows_without_fabricating_time():
    assert (
        auction_mod.upcoming_events(
            [
                _item(competitiveAuctionCloseDate=""),
                _item(competitiveAuctionCloseTime="not-a-time"),
                _item(announcementDate=""),
            ]
        )
        == []
    )
