# -*- coding: utf-8 -*-
"""file_repo.py — 单机文件持久化 EvalRepo（无 PG 环境下的凭证链承载）
=====================================================================
存在原因：`evalctl value-gate --publish` 与 `deploy/preflight-eval-gate.sh`
是两次独立进程；仅用 InMemoryRepo 时报告在进程退出即丢失，部署卡点永远
取不到凭证（等于护栏可绕）。本实现把请求/执行/证据/报告落到单个 JSON 文件，
原子替换写入，供本地与未装配 PG 的云端沿用同一 EvalRepo 契约。

边界：
- 单机单写者假设（部署串行）；并发由进程内 RLock 保护，不做跨进程文件锁；
- 生产首选 PG（`EVAL_PG_DSN`），本实现只做降级承载，语义与 PgRepo 一致
  （报告经 `assemble_report` 还原，证据缺失即 LookupError）。
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from storage.repo import (
    EvalItemRecord,
    EvalRunRecord,
    EvidenceRow,
    assemble_report,
    parse_zulu,
    report_to_row,
    zulu,
)

DEFAULT_STORE_PATH = Path(__file__).resolve().parent.parent / "data" / "eval_store.json"

_SECTIONS = ("requests", "runs", "items", "evidence", "reports")


class FileRepo:
    """JSON 文件版 EvalRepo；每次写入落盘，读时按请求/报告重建契约对象。"""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path) if path else Path(os.environ.get("EVAL_STORE_PATH", DEFAULT_STORE_PATH))
        )
        self._lock = threading.RLock()
        self._data = self._load()

    # ---------- 存取 ----------

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {section: {} for section in _SECTIONS}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"eval 存储损坏（{self.path}）：{exc}") from exc
        data = {section: dict(raw.get(section) or {}) for section in _SECTIONS}
        return data

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.path)

    # ---------- 受理 ----------

    def insert_request(self, record: Any) -> None:
        from core.gateway import EvalRequestRecord

        if not isinstance(record, EvalRequestRecord):
            raise TypeError(f"需要 EvalRequestRecord，收到 {type(record).__name__}")
        with self._lock:
            if record.eval_id in self._data["requests"]:
                raise ValueError(f"eval_id 冲突: {record.eval_id}")
            if self.get_by_idempotency_key(record.idempotency_key) is not None:
                raise ValueError(f"幂等键冲突: {record.idempotency_key}")
            payload = {**asdict(record), "created_at": zulu(record.created_at)}
            self._data["requests"][record.eval_id] = payload
            self._flush()

    def get_by_idempotency_key(self, key: str) -> Any:
        for payload in self._data["requests"].values():
            if payload["idempotency_key"] == key:
                return _request_from(payload)
        return None

    def get_request(self, eval_id: str) -> Any:
        payload = self._data["requests"].get(eval_id)
        return _request_from(payload) if payload else None

    def count_for_day(self, day: str) -> int:
        prefix = f"EV-{day}-"
        return sum(1 for eval_id in self._data["requests"] if eval_id.startswith(prefix))

    def update_status(self, eval_id: str, status: str) -> bool:
        with self._lock:
            payload = self._data["requests"].get(eval_id)
            if payload is None:
                return False
            payload["status"] = status
            self._flush()
            return True

    def list_requests(
        self,
        submitter: str | None = None,
        category: str | None = None,
        verdict: str | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = []
        for eval_id, payload in self._data["requests"].items():
            created_at = parse_zulu(payload["created_at"])
            if submitter is not None and payload["submitter"] != submitter:
                continue
            if category is not None and payload["category"] != category:
                continue
            if from_dt is not None and created_at < from_dt:
                continue
            if to_dt is not None and created_at > to_dt:
                continue
            report = self._data["reports"].get(eval_id)
            if verdict is not None and (report or {}).get("verdict") != verdict:
                continue
            rows.append(
                {
                    "eval_id": eval_id,
                    "submitter": payload["submitter"],
                    "category": payload["category"],
                    "object_type": payload["object_type"],
                    "purpose": payload["purpose"],
                    "priority": payload["priority"],
                    "status": payload["status"],
                    "verdict": (report or {}).get("verdict"),
                    "created_at": created_at,
                    "decided_at": parse_zulu(report["decided_at"]) if report else None,
                }
            )
        rows.sort(key=lambda row: row["created_at"], reverse=True)
        return rows[: max(1, min(limit, 1000))]

    # ---------- Run ----------

    def insert_run(self, run: EvalRunRecord) -> None:
        with self._lock:
            if run.run_id in self._data["runs"]:
                raise ValueError(f"run_id 冲突: {run.run_id}")
            self._data["runs"][run.run_id] = _run_to_dict(run)
            self._flush()

    def get_run(self, run_id: str) -> EvalRunRecord | None:
        payload = self._data["runs"].get(run_id)
        return _run_from(payload) if payload else None

    def latest_run_for_eval(self, eval_id: str) -> EvalRunRecord | None:
        runs = [
            _run_from(payload)
            for payload in self._data["runs"].values()
            if payload["eval_id"] == eval_id
        ]
        return max(runs, key=lambda run: run.attempt, default=None)

    # ---------- 评测项 ----------

    def insert_items(self, items: list[EvalItemRecord]) -> None:
        with self._lock:
            for item in items:
                bucket = self._data["items"].setdefault(item.run_id, [])
                bucket.append({**asdict(item)})
            self._flush()

    def list_items(self, run_id: str) -> list[EvalItemRecord]:
        return sorted(
            (EvalItemRecord(**payload) for payload in self._data["items"].get(run_id, [])),
            key=lambda item: item.item_id,
        )

    # ---------- 证据链 ----------

    def insert_evidence(self, entry: EvidenceRow) -> None:
        with self._lock:
            bucket = self._data["evidence"].setdefault(entry.run_id, [])
            if any(payload["hash"] == entry.hash for payload in bucket):
                raise ValueError(f"证据哈希冲突: {entry.hash}")
            bucket.append({**asdict(entry), "created_at": zulu(entry.created_at)})
            self._flush()

    def list_evidence(self, run_id: str) -> list[EvidenceRow]:
        rows = [
            EvidenceRow(**{**payload, "created_at": parse_zulu(payload["created_at"])})
            for payload in self._data["evidence"].get(run_id, [])
        ]
        return sorted(rows, key=lambda row: (row.created_at, row.evidence_id))

    def count_evidence(self, run_id: str) -> int:
        return len(self._data["evidence"].get(run_id, []))

    def latest_evidence_hash(self, run_id: str) -> str | None:
        chain = self.list_evidence(run_id)
        return chain[-1].hash if chain else None

    # ---------- 报告 ----------

    def insert_report(self, report: dict[str, Any]) -> None:
        with self._lock:
            row = report_to_row(report)
            if row["eval_id"] in self._data["reports"]:
                raise ValueError(f"报告已存在: {row['eval_id']}")
            row["decided_at"] = zulu(row["decided_at"])
            self._data["reports"][row["eval_id"]] = row
            self._flush()

    def get_report(self, eval_id: str) -> dict[str, Any] | None:
        stored = self._data["reports"].get(eval_id)
        if stored is None:
            return None
        row = {**stored, "decided_at": parse_zulu(stored["decided_at"])}
        run = self._data["runs"].get(stored["run_id"])
        if run is None:
            raise LookupError(f"报告 {eval_id} 缺 run 记录")
        evidence = sorted(
            self._data["evidence"].get(stored["run_id"], []),
            key=lambda payload: (payload["created_at"], payload["evidence_id"]),
        )
        return assemble_report(
            report_row=row,
            run_row={
                "spec_hash": run["spec_hash"],
                "budget_ms": run["budget_ms"],
                "degraded": run["degraded"],
                "started_at": _parse_optional(run["started_at"]),
                "ended_at": _parse_optional(run["ended_at"]),
            },
            item_rows=self._data["items"].get(stored["run_id"], []),
            evidence_row=evidence[0] if evidence else None,
        )


def _request_from(payload: dict[str, Any]) -> Any:
    from core.gateway import EvalRequestRecord

    return EvalRequestRecord(**{**payload, "created_at": parse_zulu(payload["created_at"])})


def _run_to_dict(run: EvalRunRecord) -> dict[str, Any]:
    return {
        **asdict(run),
        "started_at": zulu(run.started_at) if run.started_at else None,
        "ended_at": zulu(run.ended_at) if run.ended_at else None,
    }


def _run_from(payload: dict[str, Any]) -> EvalRunRecord:
    return EvalRunRecord(
        **{
            **payload,
            "started_at": _parse_optional(payload["started_at"]),
            "ended_at": _parse_optional(payload["ended_at"]),
        }
    )


def _parse_optional(text: str | None) -> datetime | None:
    return parse_zulu(text) if text else None


__all__ = ["DEFAULT_STORE_PATH", "FileRepo", "replace"]
