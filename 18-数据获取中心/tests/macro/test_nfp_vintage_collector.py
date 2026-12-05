"""ALFRED PAYEMS vintage 采集器测试。"""

from __future__ import annotations

import csv
import hashlib
import io
import zipfile

import pytest
from data_center.collectors.macro.nfp_vintage_collector import (
    NfpVintageCollector,
    records_from_archives,
)


def _zip_csv(filename: str, rows: list[dict], fieldnames: list[str]) -> bytes:
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("README.txt", "synthetic test fixture")
        zf.writestr(filename, text.getvalue())
    return buf.getvalue()


def _fixtures() -> tuple[bytes, bytes]:
    initial = _zip_csv(
        "obs.,_initial_release_only.csv",
        [
            {
                "period_start_date": "2026-01-01",
                "PAYEMS": "130000",
                "realtime_start_date": "2026-02-06",
            },
            {
                "period_start_date": "2026-02-01",
                "PAYEMS": "130150",
                "realtime_start_date": "2026-03-06",
            },
            {
                "period_start_date": "2026-03-01",
                "PAYEMS": "130270",
                "realtime_start_date": "2026-04-03",
            },
        ],
        ["period_start_date", "PAYEMS", "realtime_start_date"],
    )
    matrix = _zip_csv(
        "vintages_starting_2026-02-06.csv",
        [
            {
                "observation_date": "2025-12-01",
                "PAYEMS_20260206": "129900",
                "PAYEMS_20260306": "129900",
                "PAYEMS_20260403": "129900",
            },
            {
                "observation_date": "2026-01-01",
                "PAYEMS_20260206": "130000",
                "PAYEMS_20260306": "130050",
                "PAYEMS_20260403": "130070",
            },
            {
                "observation_date": "2026-02-01",
                "PAYEMS_20260206": "",
                "PAYEMS_20260306": "130150",
                "PAYEMS_20260403": "130150",
            },
            {
                "observation_date": "2026-03-01",
                "PAYEMS_20260206": "",
                "PAYEMS_20260306": "",
                "PAYEMS_20260403": "130270",
            },
        ],
        ["observation_date", "PAYEMS_20260206", "PAYEMS_20260306", "PAYEMS_20260403"],
    )
    return initial, matrix


def test_reconstructs_release_time_previous_revision():
    initial, matrix = _fixtures()

    records = records_from_archives(initial, matrix, start_date="2026-04-01")

    assert len(records) == 1
    rec = records[0]
    assert rec.source == "alfred"
    assert rec.sub_category == "nfp_vintage"
    assert rec.metrics["reference_period"] == "2026-03-01"
    assert rec.metrics["vintage_date"] == "2026-04-03"
    assert rec.metrics["actual"] == pytest.approx(120)
    assert rec.metrics["previous"] == pytest.approx(100)
    assert rec.metrics["previous_revised"] == pytest.approx(80)
    assert rec.metrics["revised_previous"] == pytest.approx(80)
    assert rec.metrics["revision"] == pytest.approx(-20)
    assert rec.metrics["unit"] == "thousand_persons"
    assert rec.raw["current_level"] == pytest.approx(130270)
    assert rec.raw["previous_level_at_release"] == pytest.approx(130150)
    assert rec.raw["previous_level_at_previous_release"] == pytest.approx(130150)
    assert rec.raw["archive_sha256"] == hashlib.sha256(matrix).hexdigest()


def test_skips_incomplete_previous_release_instead_of_using_latest_values():
    initial, matrix = _fixtures()

    records = records_from_archives(initial, matrix, start_date="2026-02-01")

    # 2026-02 发布缺少上一期首次发布列；2026-03/04 均有完整前值链。
    assert [r.metrics["vintage_date"] for r in records] == ["2026-03-06", "2026-04-03"]


def test_recovers_initial_release_from_first_vintage_when_initial_archive_is_truncated():
    initial, matrix = _fixtures()
    truncated_initial = _zip_csv(
        "obs.,_initial_release_only.csv",
        [
            {
                "period_start_date": "2026-03-01",
                "PAYEMS": "130270",
                "realtime_start_date": "2026-04-03",
            },
        ],
        ["period_start_date", "PAYEMS", "realtime_start_date"],
    )

    records = records_from_archives(truncated_initial, matrix, start_date="2026-04-01")

    assert len(records) == 1
    assert records[0].metrics["actual"] == pytest.approx(120)
    assert records[0].metrics["revision"] == pytest.approx(-20)


class _Response:
    def __init__(self, *, text: str = "", content: bytes = b""):
        self.text = text
        self.content = content

    def raise_for_status(self):
        return None


def test_fetch_uses_keyless_alfred_form_and_persists_raw_archives(mocker, tmp_path):
    initial, matrix = _fixtures()
    form = """
    <form method="post">
      <input name="form[obs_end_date]" value="2026-03-01">
      <select name="form[selected_vintage_dates][]">
        <option value="2026-02-06">2026-02-06</option>
        <option value="2026-03-06">2026-03-06</option>
        <option value="2026-04-03">2026-04-03</option>
      </select>
    </form>
    """
    session = mocker.Mock()
    session.get.return_value = _Response(text=form)
    session.post.side_effect = [_Response(content=initial), _Response(content=matrix)]
    session_cls = mocker.patch(
        "data_center.collectors.macro.nfp_vintage_collector.requests.Session",
        return_value=session,
    )

    records = NfpVintageCollector().fetch(
        {
            "start_date": "2026-04-01",
            "end_date": "2026-04-30",
            "archive_dir": str(tmp_path),
        }
    )

    assert len(records) == 1
    assert session_cls.call_count == 1
    file_types = [call.kwargs["data"] for call in session.post.call_args_list]
    assert [dict(x)["form[file_type]"] for x in file_types] == ["4", "2"]
    # Initial Release Only 只返回所选 vintage 对应的初值；必须选全部发布日，
    # 不能只选最后一天，否则矩阵有历史列而 initial 映射仅剩最新一行。
    assert [v for k, v in file_types[0] if k == "form[selected_vintage_dates][]"] == [
        "2026-02-06",
        "2026-03-06",
        "2026-04-03",
    ]
    assert all("api_key" not in dict(x) for x in file_types)
    assert len(list(tmp_path.glob("*.zip"))) == 2


def test_rejects_non_zip_payload():
    with pytest.raises(ValueError, match="ZIP"):
        records_from_archives(b"not-a-zip", b"also-not-a-zip")
