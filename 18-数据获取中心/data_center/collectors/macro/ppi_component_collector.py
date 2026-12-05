"""BLS PPI Final Demand 原始分项采集（Public API v2，免 Key）。

只保存官方季调指数及由相邻观测计算的 MoM/YoY，不构造 PPI→PCE 组合或权重。
API 是当前快照，不是发布 vintage；footnote P 仅表示四个月内可修订的初值。
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

BLS_API_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
RAW_DIR = Path(__file__).resolve().parents[2] / "raw" / "ppi_components"
PPI_SERIES = {
    "WPSFD4": "final_demand",
    "WPSFD41": "final_demand_goods",
    "WPSFD42": "final_demand_services",
    "WPSFD43": "final_demand_construction",
    "WPSFD411": "final_demand_foods",
    "WPSFD412": "final_demand_energy",
    "WPSFD423": "final_demand_trade_services",
    "WPSFD422": "final_demand_transportation_warehousing_services",
}


def _previous_month(period: str) -> str:
    day = date.fromisoformat(period)
    return (day - timedelta(days=1)).replace(day=1).isoformat()


def _pct(current: float, previous: float) -> float | None:
    if previous == 0:
        return None
    return round((current / previous - 1.0) * 100.0, 4)


def records_from_payloads(
    payloads: list[dict],
    *,
    retrieved_at: str | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    response_hashes: list[str] | None = None,
) -> list[DataRecord]:
    """合并多个年度响应后计算变化率，避免跨请求边界丢 MoM/YoY。"""
    retrieved_at = retrieved_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    hashes = response_hashes or [
        hashlib.sha256(json.dumps(payload).encode()).hexdigest() for payload in payloads
    ]
    levels: dict[str, dict[str, float]] = {}
    preliminary: dict[str, dict[str, int]] = {}
    source_hashes: dict[str, dict[str, str]] = {}
    for payload, payload_hash in zip(payloads, hashes, strict=True):
        if payload.get("status") != "REQUEST_SUCCEEDED":
            raise ValueError(f"BLS API 请求失败：{payload.get('message') or payload.get('status')}")
        for series in (payload.get("Results") or {}).get("series") or []:
            series_id = series.get("seriesID") or ""
            if series_id not in PPI_SERIES:
                continue
            for row in series.get("data") or []:
                period_code = str(row.get("period") or "")
                if not period_code.startswith("M"):
                    continue
                try:
                    month = int(period_code[1:])
                    year = int(row.get("year") or "")
                    if not 1 <= month <= 12:
                        continue
                    period = date(year, month, 1).isoformat()
                    value = float(row.get("value") or "")
                except (ValueError, TypeError):
                    continue
                levels.setdefault(series_id, {})[period] = value
                preliminary.setdefault(series_id, {})[period] = int(
                    any((note or {}).get("code") == "P" for note in row.get("footnotes") or [])
                )
                source_hashes.setdefault(series_id, {})[period] = payload_hash

    records: list[DataRecord] = []
    for series_id, observations in levels.items():
        for period in sorted(observations):
            year = int(period[:4])
            if start_year and year < start_year:
                continue
            if end_year and year > end_year:
                continue
            level = observations[period]
            previous = observations.get(_previous_month(period))
            try:
                prior_year_period = date.fromisoformat(period).replace(year=year - 1).isoformat()
            except ValueError:
                prior_year_period = ""
            prior_year = observations.get(prior_year_period)
            metrics = {
                "value": level,
                "index_level": level,
                "series_id": series_id,
                "component": PPI_SERIES[series_id],
                "date": period,
                "key": series_id,
                "reference_period": period,
                "base_date": "2009-11=100",
                "unit": "index_points",
                "seasonal": "SA",
                "seasonal_adjusted": 1,
                "preliminary": preliminary[series_id][period],
                "retrieved_at": retrieved_at,
            }
            mom = _pct(level, previous) if previous is not None else None
            yoy = _pct(level, prior_year) if prior_year is not None else None
            if mom is not None:
                metrics["mom_pct"] = mom
            if yoy is not None:
                metrics["yoy_pct"] = yoy
            record = DataRecord(
                source="bls",
                category="macro",
                sub_category="ppi_component",
                timestamp=f"{period}T00:00:00+00:00",
                metrics=metrics,
                events=[],
                timeseries=[],
                raw={
                    "source_url": BLS_API_URL,
                    "via": "bls_public_api_v2",
                    "response_sha256": source_hashes[series_id][period],
                    "vintage": "latest_api_snapshot_not_release_vintage",
                    "timestamp_basis": "observation_month_not_release_date",
                },
            )
            validate_record(record)
            records.append(record)
    records.sort(
        key=lambda record: (record.metrics["reference_period"], record.metrics["series_id"])
    )
    return records


class PpiComponentCollector(BaseCollector):
    source = "bls"
    category = "macro"

    def is_available(self) -> bool:
        return True

    def fetch(self, params: dict) -> list[DataRecord]:
        current_year = datetime.now(timezone.utc).year
        historical = bool(params.get("historical", False))
        start_year = int(params.get("start_year") or (2015 if historical else current_year - 1))
        end_year = int(params.get("end_year") or current_year)
        if start_year > end_year:
            raise ValueError("start_year 不能晚于 end_year")

        archive_dir = Path(params.get("archive_dir") or self.config.get("archive_dir") or RAW_DIR)
        archive_dir.mkdir(parents=True, exist_ok=True)
        session = requests.Session()
        session.headers.update({"User-Agent": "Mozilla/5.0"})
        payloads: list[dict] = []
        hashes: list[str] = []
        query_start = start_year - 1  # 为起始年的 MoM/YoY 提供前一年基期
        while query_start <= end_year:
            query_end = min(query_start + 9, end_year)  # 免 Key API 每次最多 10 年
            body = {
                "seriesid": list(PPI_SERIES),
                "startyear": str(query_start),
                "endyear": str(query_end),
            }
            response = session.post(BLS_API_URL, json=body, timeout=90)
            response.raise_for_status()
            raw = response.content
            digest = hashlib.sha256(raw).hexdigest()
            target = archive_dir / f"{digest}.json"
            if not target.exists():
                target.write_bytes(raw)
            payloads.append(response.json())
            hashes.append(digest)
            query_start = query_end + 1
        return records_from_payloads(
            payloads,
            start_year=start_year,
            end_year=end_year,
            response_hashes=hashes,
        )
