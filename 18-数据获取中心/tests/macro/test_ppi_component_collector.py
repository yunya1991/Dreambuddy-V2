"""BLS PPI 原始分项采集测试。"""

from __future__ import annotations

import hashlib
import json

import pytest
from data_center.collectors.macro.ppi_component_collector import (
    PPI_SERIES,
    PpiComponentCollector,
    records_from_payloads,
)


def _payload(series_id="WPSFD4", rows=None, status="REQUEST_SUCCEEDED"):
    return {
        "status": status,
        "message": [] if status == "REQUEST_SUCCEEDED" else ["bad request"],
        "Results": {"series": [{"seriesID": series_id, "data": rows or []}]},
    }


def _row(year, month, value, *, preliminary=False):
    return {
        "year": str(year),
        "period": f"M{month:02d}",
        "periodName": "Month",
        "value": str(value),
        "footnotes": [{"code": "P", "text": "Preliminary"}] if preliminary else [],
    }


def test_reconstructs_index_mom_yoy_across_payload_year_boundary():
    older = _payload(rows=[_row(2024, 1, 90), _row(2024, 12, 100)])
    newer = _payload(rows=[_row(2025, 1, 101, preliminary=True)])

    records = records_from_payloads(
        [older, newer], retrieved_at="2026-12-05T00:00:00Z", start_year=2025, end_year=2025
    )

    assert len(records) == 1
    record = records[0]
    assert record.source == "bls"
    assert record.sub_category == "ppi_component"
    assert record.metrics["series_id"] == "WPSFD4"
    assert record.metrics["component"] == "final_demand"
    assert record.metrics["reference_period"] == "2025-01-01"
    assert record.metrics["value"] == pytest.approx(101)
    assert record.metrics["index_level"] == pytest.approx(101)
    assert record.metrics["mom_pct"] == pytest.approx(1.0)
    assert record.metrics["yoy_pct"] == pytest.approx(12.2222)
    assert record.metrics["preliminary"] == 1
    assert record.metrics["base_date"] == "2009-11=100"
    assert record.metrics["unit"] == "index_points"
    assert not any("pce" in key.lower() or "weight" in key.lower() for key in record.metrics)
    assert record.raw["vintage"] == "latest_api_snapshot_not_release_vintage"


def test_skips_m13_and_rejects_failed_api_status():
    with pytest.raises(ValueError, match="BLS API"):
        records_from_payloads([_payload(status="REQUEST_FAILED")])
    records = records_from_payloads([_payload(rows=[_row(2025, 1, 100), _row(2025, 13, 999)])])
    assert [r.metrics["reference_period"] for r in records] == ["2025-01-01"]


class _Response:
    def __init__(self, payload):
        self._payload = payload
        self.content = json.dumps(payload).encode()

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_fetch_chunks_ten_year_limit_and_persists_raw_responses(mocker, tmp_path):
    session = mocker.Mock()
    session.post.side_effect = [
        _Response(_payload(rows=[_row(2015, 1, 100)])),
        _Response(_payload(rows=[_row(2026, 10, 160.254, preliminary=True)])),
    ]
    mocker.patch(
        "data_center.collectors.macro.ppi_component_collector.requests.Session",
        return_value=session,
    )

    records = PpiComponentCollector().fetch(
        {"historical": True, "start_year": 2015, "end_year": 2026, "archive_dir": str(tmp_path)}
    )

    assert [r.metrics["reference_period"] for r in records] == ["2015-01-01", "2026-10-01"]
    calls = session.post.call_args_list
    assert len(calls) == 2
    first = calls[0].kwargs["json"]
    second = calls[1].kwargs["json"]
    assert (first["startyear"], first["endyear"]) == ("2014", "2023")
    assert (second["startyear"], second["endyear"]) == ("2024", "2026")
    assert first["seriesid"] == list(PPI_SERIES)
    assert all("api_key" not in call.kwargs["json"] for call in calls)
    assert len(list(tmp_path.glob("*.json"))) == 2
    payloads = [call.kwargs["json"] for call in calls]
    assert all(len(payload["seriesid"]) <= 25 for payload in payloads)


def test_raw_response_hash_matches_persisted_source(mocker, tmp_path):
    payload = _payload(rows=[_row(2025, 1, 100)])
    session = mocker.Mock()
    session.post.return_value = _Response(payload)
    mocker.patch(
        "data_center.collectors.macro.ppi_component_collector.requests.Session",
        return_value=session,
    )
    records = PpiComponentCollector().fetch(
        {"start_year": 2025, "end_year": 2025, "archive_dir": str(tmp_path)}
    )
    expected = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
    assert records[0].raw["response_sha256"] == expected
