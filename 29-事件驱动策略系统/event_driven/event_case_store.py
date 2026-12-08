"""event_case_store — 历史案例库 schema v1.0 + 幂等 upsert + 查询（M1 / SPEC §4.2）。

存储：P0 为 ``runtime/event_cases.jsonl``（一行一 case）；P1 迁 19 DAL 时
``schema_version`` 不变、按 ``case_id`` 对账。

硬约束：
    * ``case_id = sha1(event_type|release_at|bucket|source)``，重建幂等；
    * as-of 不变式：``meta.features_as_of < release_at``（特征只能用发布前已闭合数据）；
    * upsert 不允许把已有 ``outcome/prediction`` 用 null 覆盖（不回退）；
    * 缺数据字段保持 None + ``meta.degraded``，禁止编造。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

SCHEMA_VERSION = "1.0"
DEFAULT_PATH = Path(__file__).resolve().parents[1] / "runtime" / "event_cases.jsonl"

_REQUIRED = (
    "case_id",
    "event_type",
    "release_at",
    "available_at",
    "phase",
    "bucket",
    "features",
    "regime",
    "prediction",
    "outcome",
    "meta",
)
_LABELS = {"up", "down", "neutral", None}


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def make_case_id(
    event_type: str, release_at: str, bucket: str, source: str = "29.event_case"
) -> str:
    raw = f"{event_type}|{release_at}|{bucket}|{source}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def new_case(
    *,
    event_type: str,
    release_at: str,
    bucket: str,
    available_at: str | None = None,
    event_subtype: str | None = None,
    phase: str = "post",
    consensus: float | None = None,
    actual: float | None = None,
    surprise: float | None = None,
    surprise_z: float | None = None,
    pm_implied_bps: float | None = None,
    features: Mapping[str, Any] | None = None,
    regime: Mapping[str, Any] | None = None,
    prediction: Mapping[str, Any] | None = None,
    outcome: Mapping[str, Any] | None = None,
    as_of: str,
    revised: bool = False,
    price_days: int = 0,
    features_as_of: str | None = None,
    degraded: Iterable[str] = (),
    data_version: str = "dal-local",
    source: str = "29.event_case",
) -> dict[str, Any]:
    return {
        "case_id": make_case_id(event_type, release_at, bucket, source),
        "event_type": event_type,
        "event_subtype": event_subtype,
        "release_at": release_at,
        "available_at": available_at or release_at,
        "phase": phase,
        "bucket": bucket,
        "consensus": consensus,
        "actual": actual,
        "surprise": surprise,
        "surprise_z": surprise_z,
        "pm_implied_bps": pm_implied_bps,
        "regime": dict(regime) if regime else None,
        "features": dict(features or {}),
        "prediction": dict(prediction) if prediction else None,
        "outcome": dict(outcome) if outcome else None,
        "meta": {
            "as_of": as_of,
            "schema_version": SCHEMA_VERSION,
            "data_version": data_version,
            "revised": bool(revised),
            "features_as_of": features_as_of,
            "degraded": sorted(set(degraded)),
            "coverage": {"price_days": int(price_days), "macro_vintage": False},
            "source": source,
        },
    }


def validate_case(case: Mapping[str, Any]) -> list[str]:
    """返回错误列表（空 = 通过）。机器可判定的 G1/G2 门。"""
    errors: list[str] = []
    for key in _REQUIRED:
        if key not in case:
            errors.append(f"missing_field:{key}")
    if errors:
        return errors
    release = _parse(case["release_at"])
    if release is None:
        errors.append("bad_release_at")
    if _parse(case["available_at"]) is None:
        errors.append("bad_available_at")
    meta = case.get("meta") or {}
    if meta.get("schema_version") != SCHEMA_VERSION:
        errors.append("bad_schema_version")
    expected_id = make_case_id(
        str(case["event_type"]),
        str(case["release_at"]),
        str(case["bucket"]),
        str(meta.get("source") or "29.event_case"),
    )
    if case["case_id"] != expected_id:
        errors.append("case_id_mismatch")
    features_as_of = _parse(meta.get("features_as_of"))
    if meta.get("features_as_of") and features_as_of is None:
        errors.append("bad_features_as_of")
    if release is not None and features_as_of is not None and features_as_of >= release:
        errors.append("future_feature")
    outcome = case.get("outcome")
    if outcome and outcome.get("label") not in _LABELS:
        errors.append("bad_outcome_label")
    return errors


def check_no_future(cases: Iterable[Mapping[str, Any]]) -> list[str]:
    """G1 重放门：返回所有 case_id 违反 as-of 不变式的清单。"""
    violations = []
    for case in cases:
        errors = validate_case(case)
        if "future_feature" in errors or "bad_features_as_of" in errors:
            violations.append(str(case.get("case_id")))
    return violations


def upsert_cases(
    existing: Iterable[Mapping[str, Any]], incoming: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """按 case_id 合并；incoming 的 null outcome/prediction 不得覆盖已有值。"""
    by_id: dict[str, dict[str, Any]] = {str(c["case_id"]): dict(c) for c in existing}
    for case in incoming:
        case_id = str(case["case_id"])
        previous = by_id.get(case_id)
        merged = dict(case)
        if previous:
            for key in ("outcome", "prediction"):
                if merged.get(key) is None and previous.get(key) is not None:
                    merged[key] = previous[key]
        by_id[case_id] = merged
    return sorted(
        by_id.values(),
        key=lambda c: (
            str(c.get("release_at") or ""),
            str(c.get("bucket") or ""),
            str(c["case_id"]),
        ),
    )


def load_cases(path: str | Path = DEFAULT_PATH) -> list[dict[str, Any]]:
    file_path = Path(path)
    if not file_path.is_file():
        return []
    cases: list[dict[str, Any]] = []
    for line in file_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            cases.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return cases


def write_cases(path: str | Path, cases: Iterable[Mapping[str, Any]]) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = file_path.with_suffix(file_path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for case in cases:
            handle.write(json.dumps(case, ensure_ascii=False) + "\n")
    tmp.replace(file_path)


def query_cases(
    cases: Iterable[Mapping[str, Any]],
    *,
    event_type: str | None = None,
    bucket: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """只读查询：按事件类型/资产桶过滤，发布时间倒序。"""
    rows = [
        dict(case)
        for case in cases
        if (event_type is None or case.get("event_type") == event_type)
        and (bucket is None or case.get("bucket") == bucket)
    ]
    rows.sort(key=lambda c: str(c.get("release_at") or ""), reverse=True)
    return rows[:limit] if limit else rows
