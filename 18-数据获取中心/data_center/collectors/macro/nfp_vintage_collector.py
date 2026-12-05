"""NFP 发布 vintage 采集 — ALFRED PAYEMS 免 Key ZIP CSV。

BLS 当前值接口与 FRED 最新序列都无法还原发布时前值。本采集器同时使用：
  * Initial Release Only：每个参考期的首次发布日期；
  * Observations by Vintage Date, All Observations：各发布日当时可见的水平值。

对每个发布日 D：
  actual           = PAYEMS(当月, D) - PAYEMS(上月, D)
  previous         = 上月在其首次发布日公布的环比变化
  previous_revised = PAYEMS(上月, D) - PAYEMS(前两月, D)
  revision         = previous_revised - previous

数值单位为千人次；不会用最新修订序列冒充历史发布值。
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

ALFRED_URL = "https://alfred.stlouisfed.org/series/downloaddata?seid=PAYEMS"
RAW_DIR = Path(__file__).resolve().parents[2] / "raw" / "nfp_vintage"
_VINTAGE_COLUMN = re.compile(r"^PAYEMS_(\d{8})$")


def _zip_csv_rows(payload: bytes) -> list[dict]:
    if not payload.startswith(b"PK"):
        raise ValueError("ALFRED 响应不是 ZIP")
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if not names:
                raise ValueError("ALFRED ZIP 缺少 CSV")
            with archive.open(names[0]) as source:
                return list(csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig")))
    except zipfile.BadZipFile as exc:
        raise ValueError("ALFRED 响应不是有效 ZIP") from exc


def _number(value) -> float | None:
    try:
        return float(str(value).strip()) if value not in (None, "", ".", "#NA") else None
    except (TypeError, ValueError):
        return None


def _previous_month(period: str) -> str:
    day = date.fromisoformat(period)
    return (day.replace(day=1) - timedelta(days=1)).replace(day=1).isoformat()


def records_from_archives(
    initial_zip: bytes,
    matrix_zip: bytes,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[DataRecord]:
    """从两份 ALFRED 原始 ZIP 重建发布记录；缺完整前值链时跳过而非估算。"""
    initial: dict[str, tuple[str, float]] = {}
    for row in _zip_csv_rows(initial_zip):
        period = (row.get("period_start_date") or "").strip()
        release = (row.get("realtime_start_date") or "").strip()
        value = _number(row.get("PAYEMS"))
        if period and release and value is not None:
            initial[period] = (release, value)

    matrix: dict[str, dict[str, float]] = {}
    for row in _zip_csv_rows(matrix_zip):
        period = (row.pop("observation_date", "") or "").strip()
        if not period:
            continue
        for column, raw_value in row.items():
            match = _VINTAGE_COLUMN.match(column or "")
            value = _number(raw_value)
            if not match or value is None:
                continue
            stamp = match.group(1)
            vintage = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
            matrix.setdefault(vintage, {})[period] = value

    # Initial Release Only 偶尔会只返回部分所选 vintage。矩阵中某参考期第一次
    # 出现的列就是其首次发布列，可恢复缺失映射；首个矩阵列之前的旧参考期只
    # 标记 seen，避免在后续发布日被误认成新数据。
    seen_periods: set[str] = set()
    for release in sorted(matrix):
        levels = matrix[release]
        new_periods = [period for period in levels if period not in seen_periods]
        if new_periods:
            current_period = max(new_periods)
            if current_period not in initial:
                initial[current_period] = (release, levels[current_period])
            seen_periods.update(new_periods)

    matrix_hash = hashlib.sha256(matrix_zip).hexdigest()
    initial_hash = hashlib.sha256(initial_zip).hexdigest()
    records: list[DataRecord] = []
    for period, (release, _) in sorted(initial.items()):
        if start_date and release < start_date:
            continue
        if end_date and release > end_date:
            continue
        previous_period = _previous_month(period)
        previous_previous_period = _previous_month(previous_period)
        previous_initial = initial.get(previous_period)
        if not previous_initial:
            continue
        previous_release = previous_initial[0]
        current_vintage = matrix.get(release, {})
        previous_vintage = matrix.get(previous_release, {})
        try:
            current_level = current_vintage[period]
            previous_level = current_vintage[previous_period]
            previous_previous_level = current_vintage[previous_previous_period]
            previous_at_old_release = previous_vintage[previous_period]
            previous_previous_at_old_release = previous_vintage[previous_previous_period]
        except KeyError:
            continue

        actual = current_level - previous_level
        previous = previous_at_old_release - previous_previous_at_old_release
        previous_revised = previous_level - previous_previous_level
        revision = previous_revised - previous
        timestamp = datetime.combine(date.fromisoformat(release), time.min, tzinfo=timezone.utc)
        rec = DataRecord(
            source="alfred",
            category="macro",
            sub_category="nfp_vintage",
            timestamp=timestamp.isoformat(),
            metrics={
                "value": actual,
                "actual": actual,
                "previous": previous,
                "previous_revised": previous_revised,
                "revised_previous": previous_revised,
                "revision": revision,
                "date": release,
                "vintage_date": release,
                "reference_period": period,
                "previous_period": previous_period,
                "series_id": "PAYEMS",
                "unit": "thousand_persons",
            },
            events=[],
            timeseries=[],
            raw={
                "series_id": "PAYEMS",
                "source_url": ALFRED_URL,
                "via": "alfred_keyless_zip_csv",
                "current_level": current_level,
                "previous_level_at_release": previous_level,
                "previous_previous_level_at_release": previous_previous_level,
                "previous_level_at_previous_release": previous_at_old_release,
                "previous_previous_level_at_previous_release": previous_previous_at_old_release,
                "previous_release": previous_release,
                "archive_sha256": matrix_hash,
                "initial_archive_sha256": initial_hash,
                "date_precision": "date",
            },
        )
        validate_record(rec)
        records.append(rec)
    records.sort(key=lambda item: item.metrics["vintage_date"])
    return records


def _persist_archive(payload: bytes, directory: Path) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(payload).hexdigest()
    target = directory / f"{digest}.zip"
    if not target.exists():
        target.write_bytes(payload)
    return digest


class NfpVintageCollector(BaseCollector):
    source = "alfred"
    category = "macro"

    @staticmethod
    def _download(
        session,
        *,
        file_type: str,
        vintage_dates: list[str],
        obs_start: str,
        obs_end: str,
    ) -> bytes:
        data = [
            ("form[units]", "lin"),
            ("form[obs_start_date]", obs_start),
            ("form[obs_end_date]", obs_end),
        ]
        data.extend(("form[selected_vintage_dates][]", value) for value in vintage_dates)
        data.extend(
            [
                ("form[file_type]", file_type),
                ("form[file_format]", "csv"),
                ("form[download_data]", ""),
            ]
        )
        response = session.post(
            ALFRED_URL,
            data=data,
            headers={"Referer": ALFRED_URL},
            timeout=90,
        )
        response.raise_for_status()
        return response.content

    def fetch(self, params: dict) -> list[DataRecord]:
        historical = bool(params.get("historical", False))
        today = datetime.now(timezone.utc).date()
        start = date.fromisoformat(
            params.get("start_date")
            or ("2015-01-01" if historical else (today - timedelta(days=150)).isoformat())
        )
        end = date.fromisoformat(params.get("end_date") or today.isoformat())
        if end < start:
            raise ValueError("end_date 不能早于 start_date")

        session = requests.Session()
        response = session.get(ALFRED_URL, timeout=60)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        available = [
            option.get("value", "").strip()
            for option in soup.select('select[name="form[selected_vintage_dates][]"] option')
        ]
        extended_start = (start - timedelta(days=150)).isoformat()
        vintage_dates = [
            value for value in available if value and extended_start <= value <= end.isoformat()
        ]
        if not vintage_dates:
            return []
        obs_end_input = soup.select_one('input[name="form[obs_end_date]"]')
        obs_end = (obs_end_input.get("value") if obs_end_input else "") or end.isoformat()
        obs_start = (start - timedelta(days=400)).replace(day=1).isoformat()

        initial_zip = self._download(
            session,
            file_type="4",
            vintage_dates=vintage_dates,
            obs_start=obs_start,
            obs_end=obs_end,
        )
        matrix_zip = self._download(
            session,
            file_type="2",
            vintage_dates=vintage_dates,
            obs_start=obs_start,
            obs_end=obs_end,
        )
        archive_dir = Path(params.get("archive_dir") or self.config.get("archive_dir") or RAW_DIR)
        _persist_archive(initial_zip, archive_dir)
        _persist_archive(matrix_zip, archive_dir)
        return records_from_archives(
            initial_zip,
            matrix_zip,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
        )
