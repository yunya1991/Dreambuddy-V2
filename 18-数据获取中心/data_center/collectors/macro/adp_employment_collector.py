"""ADP National Employment Report 官方历史 ZIP 采集（非商业研究用途）。

官网前端通过 ner_production.json 发布当前 reportDownloadLink；本采集器跟随该
链接而非硬编码日期目录。ZIP 中的 license.txt 必须保留，原始文件按 SHA256 快照。

CSV 的 NER/NER_SA 是就业水平（人），不是新闻稿中的净增人数。本采集器只取
National / U.S. / Monthly，按 NER_SA 相邻月差分并换算为千人，避免把周频、行业、
地区或未经季调水平混入全国月度就业变化。
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from datetime import date, datetime, time, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

METADATA_URL = "https://adpemploymentreport.com/ner_production.json"
RAW_DIR = Path(__file__).resolve().parents[2] / "raw" / "adp_employment"
_ARCHIVE_PATH = re.compile(r"/artifacts/us_ner/(\d{8})/ADP_NER_history\.zip")


def discover_archive_url(metadata: dict) -> str:
    """读取官网当前元数据中的历史 ZIP 链接，并限制为 ADP 官方 HTTPS 路径。"""
    url = str(metadata.get("reportDownloadLink") or "").strip()
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "adpemploymentreport.com"
        or not _ARCHIVE_PATH.fullmatch(parsed.path)
    ):
        raise ValueError("ADP reportDownloadLink 不是认可的官方历史 ZIP 地址")
    return url


def _snapshot_date(source_url: str) -> str:
    match = _ARCHIVE_PATH.fullmatch(urlsplit(source_url).path)
    if not match:
        raise ValueError("ADP ZIP URL 缺少快照日期")
    stamp = match.group(1)
    return date.fromisoformat(f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}").isoformat()


def records_from_archive(
    payload: bytes,
    *,
    source_url: str,
    metadata: dict | None = None,
) -> list[DataRecord]:
    """解析 ADP ZIP，返回全部可差分的全国月度记录。"""
    if not payload.startswith(b"PK"):
        raise ValueError("ADP 响应不是 ZIP")
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            if "license.txt" not in archive.namelist():
                raise ValueError("ADP ZIP 缺少 license.txt，不能确认使用条款")
            license_bytes = archive.read("license.txt")
            with archive.open("ADP_NER_history.csv") as source:
                rows = list(csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig")))
    except zipfile.BadZipFile as exc:
        raise ValueError("ADP 响应不是有效 ZIP") from exc
    except KeyError as exc:
        raise ValueError("ADP ZIP 缺少 ADP_NER_history.csv") from exc

    national_monthly = sorted(
        (
            row
            for row in rows
            if row.get("timestep") == "M"
            and row.get("agg_RIS") == "National"
            and row.get("category") == "U.S."
        ),
        key=lambda row: row.get("date") or "",
    )
    snapshot = _snapshot_date(source_url)
    archive_hash = hashlib.sha256(payload).hexdigest()
    license_hash = hashlib.sha256(license_bytes).hexdigest()
    records: list[DataRecord] = []
    previous_level: float | None = None
    for row in national_monthly:
        period = (row.get("date") or "").strip()
        try:
            level = float(row.get("NER_SA") or "")
        except ValueError:
            continue
        if previous_level is None:
            previous_level = level
            continue
        actual = (level - previous_level) / 1000.0
        timestamp = datetime.combine(date.fromisoformat(period), time.min, tzinfo=timezone.utc)
        rec = DataRecord(
            source="adp",
            category="macro",
            sub_category="adp_ner",
            timestamp=timestamp.isoformat(),
            metrics={
                "value": actual,
                "actual": actual,
                "date": period,
                "reference_period": period,
                "snapshot_date": snapshot,
                # 同一参考期的新官方快照须产生新 dedupe_key，旧快照仍能保留。
                "key": snapshot,
                "employment_level_sa": level,
                "series_id": "ADP_NER_NATIONAL_SA",
                "unit": "thousand_persons",
            },
            events=[],
            timeseries=[],
            raw={
                "source_url": source_url,
                "metadata_url": METADATA_URL,
                "via": "adp_official_history_zip",
                "archive_sha256": archive_hash,
                "license_sha256": license_hash,
                "employment_level_sa": level,
                "previous_employment_level_sa": previous_level,
                "report_name": (metadata or {}).get("reportName") or "National Employment Report",
                "usage": "noncommercial_research",
                "vintage": "current_snapshot_not_release_vintage",
            },
        )
        validate_record(rec)
        records.append(rec)
        previous_level = level
    return records


def _persist_archive(payload: bytes, directory: Path) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(payload).hexdigest()
    target = directory / f"{digest}.zip"
    if not target.exists():
        target.write_bytes(payload)
    return digest


class AdpEmploymentCollector(BaseCollector):
    source = "adp"
    category = "macro"

    def fetch(self, params: dict) -> list[DataRecord]:
        session = requests.Session()
        metadata_response = session.get(METADATA_URL, timeout=60)
        metadata_response.raise_for_status()
        metadata = metadata_response.json()
        archive_url = discover_archive_url(metadata)
        archive_response = session.get(archive_url, timeout=60)
        archive_response.raise_for_status()
        payload = archive_response.content
        archive_dir = Path(params.get("archive_dir") or self.config.get("archive_dir") or RAW_DIR)
        _persist_archive(payload, archive_dir)
        records = records_from_archive(payload, source_url=archive_url, metadata=metadata)
        if not params.get("historical", False):
            return records[-1:]
        return records
