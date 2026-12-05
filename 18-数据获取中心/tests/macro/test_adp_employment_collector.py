"""ADP 官方历史 ZIP 采集器测试。"""

from __future__ import annotations

import hashlib
import io
import zipfile

import pytest
from data_center.collectors.macro.adp_employment_collector import (
    AdpEmploymentCollector,
    discover_archive_url,
    records_from_archive,
)

ARCHIVE_URL = "https://adpemploymentreport.com/artifacts/us_ner/" "20990102/ADP_NER_history.zip"
LICENSE = "No commercial reproduction, use or re-use without prior written consent of ADP."


def _archive(*, include_license: bool = True) -> bytes:
    csv_text = """timestep,agg_RIS,category,date,NER,NER_SA
M,National,U.S.,2026-01-01,100000000.0,100000000.0
M,National,U.S.,2026-02-01,100040000.0,100050000.0
M,National,U.S.,2026-03-01,100020000.0,100030000.0
W,National,U.S.,2026-03-07,100020000.0,100030000.0
M,Industry,Manufacturing,2026-03-01,12000000.0,12000000.0
"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        if include_license:
            zf.writestr("license.txt", LICENSE)
        zf.writestr("ADP_NER_history.csv", csv_text)
    return buf.getvalue()


def test_discovers_only_official_adp_archive_url():
    assert discover_archive_url({"reportDownloadLink": ARCHIVE_URL}) == ARCHIVE_URL
    with pytest.raises(ValueError, match="官方"):
        discover_archive_url(
            {
                "reportDownloadLink": "https://example.com/artifacts/us_ner/20990102/ADP_NER_history.zip"
            }
        )


def test_parses_national_monthly_seasonally_adjusted_changes():
    payload = _archive()

    records = records_from_archive(payload, source_url=ARCHIVE_URL)

    assert len(records) == 2
    assert [r.metrics["reference_period"] for r in records] == ["2026-02-01", "2026-03-01"]
    assert records[0].metrics["actual"] == pytest.approx(50)
    assert records[1].metrics["actual"] == pytest.approx(-20)
    assert records[1].metrics["employment_level_sa"] == pytest.approx(100030000)
    assert records[1].metrics["snapshot_date"] == "2099-01-02"
    assert records[1].metrics["unit"] == "thousand_persons"
    assert records[1].raw["archive_sha256"] == hashlib.sha256(payload).hexdigest()
    assert records[1].raw["usage"] == "noncommercial_research"


def test_rejects_archive_when_license_is_missing():
    with pytest.raises(ValueError, match="license"):
        records_from_archive(_archive(include_license=False), source_url=ARCHIVE_URL)


class _Response:
    def __init__(self, *, payload=None, content: bytes = b""):
        self._payload = payload
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_fetch_follows_current_metadata_and_persists_snapshot(mocker, tmp_path):
    payload = _archive()
    session = mocker.Mock()
    session.get.side_effect = [
        _Response(
            payload={"reportDownloadLink": ARCHIVE_URL, "reportName": "National Employment Report"}
        ),
        _Response(content=payload),
    ]
    mocker.patch(
        "data_center.collectors.macro.adp_employment_collector.requests.Session",
        return_value=session,
    )

    records = AdpEmploymentCollector().fetch({"historical": True, "archive_dir": str(tmp_path)})

    assert len(records) == 2
    assert (
        session.get.call_args_list[0].args[0]
        == "https://adpemploymentreport.com/ner_production.json"
    )
    assert session.get.call_args_list[1].args[0] == ARCHIVE_URL
    assert len(list(tmp_path.glob("*.zip"))) == 1


def test_default_fetch_returns_only_latest_period(mocker, tmp_path):
    payload = _archive()
    session = mocker.Mock()
    session.get.side_effect = [
        _Response(payload={"reportDownloadLink": ARCHIVE_URL}),
        _Response(content=payload),
    ]
    mocker.patch(
        "data_center.collectors.macro.adp_employment_collector.requests.Session",
        return_value=session,
    )

    records = AdpEmploymentCollector().fetch({"archive_dir": str(tmp_path)})

    assert len(records) == 1
    assert records[0].metrics["reference_period"] == "2026-03-01"
