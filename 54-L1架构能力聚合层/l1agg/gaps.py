# -*- coding: utf-8 -*-
"""SPEC-54e §4.8.4：L1 能力缺口回流（写入 48-涌现架构 gap 流）。

与 `48-涌现架构/registry/capability_gaps.py` 共用同一事实源文件
（`48-涌现架构/registry/capability_gaps.jsonl`），字段为 SPEC 口径超集，
满足 `D2EmergenceLoop._load_open_gaps()` 对 `gap_id/gap_type/evidence/expected_value/status` 的读取。

纪律：
  * append-only 语义 + 同缺口聚合（count+=1，不新增行；count>=2 → promote=true）；
  * 聚合需要重写文件 → 先写临时文件再 os.replace，避免半行；
  * 任何 IO/解析异常 FAIL-OPEN（返回 False），绝不影响 L1 答案与建议展示。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GAPS_PATH = _REPO_ROOT / "48-涌现架构" / "registry" / "capability_gaps.jsonl"

GAP_TYPE = "missing_capability"
SOURCE = "l1_suggest"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def gaps_path() -> Path:
    """允许用环境变量覆盖（测试/灰度），默认写 48-涌现架构 注册表。"""
    override = os.environ.get("L1_SUGGEST_GAPS_PATH")
    return Path(override) if override else DEFAULT_GAPS_PATH


def question_hash(question: str) -> str:
    return hashlib.sha256((question or "").encode("utf-8")).hexdigest()[:16]


def _gap_id(question: str, intent_guess: str) -> str:
    digest = hashlib.sha1(
        ((question or "") + "|" + (intent_guess or "")).encode("utf-8")
    ).hexdigest()[:8]
    return f"gap:{SOURCE}:{digest}"


def build_gap(
    *,
    question: str,
    l1_reason: str,
    intent_guess: str = "",
    entity: str = "",
    expected_value: str = "L1 可直接回答同类问题",
) -> Dict[str, Any]:
    """构造一张 SPEC §4.8.4 口径的缺口单（不落盘）。"""
    return {
        "gap_id": _gap_id(question, intent_guess),
        "gap_type": GAP_TYPE,
        "ts": _now_iso(),
        "question_hash": question_hash(question),
        "question": (question or "")[:500],
        "intent_guess": intent_guess or "unsupported_query",
        "l1_reason": l1_reason or "unknown",
        "entity": (entity or "").upper(),
        # evidence 用 dict：D2B generator 以 evidence.get(...) 消费，字符串会触发降级 keep_open
        "evidence": {
            "source": f"route_signal:{l1_reason or 'unknown'}",
            "issue": f"L1 无确定性能力承接（{l1_reason or 'unknown'}）",
            "question": (question or "")[:200],
        },
        "evidence_ref": f"route_signal:{l1_reason or 'unknown'}",
        "expected_value": expected_value,
        "source": SOURCE,
        "status": "open",
        "count": 1,
        "promote": False,
    }


def _read_rows(path: Path):
    rows = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _write_rows(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".gaps-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def record_escalation_gap(
    *,
    question: str,
    l1_reason: str,
    intent_guess: str = "",
    entity: str = "",
    expected_value: str = "L1 可直接回答同类问题",
    path: Optional[Path] = None,
) -> bool:
    """记录一次升级缺口：同 (question_hash, intent_guess) 聚合 count，不新增行。FAIL-OPEN。"""
    if os.environ.get("L1_SUGGEST_GAP_ENABLED", "1").strip().lower() in (
        "0",
        "false",
        "off",
        "no",
    ):
        return False
    target = Path(path) if path else gaps_path()
    try:
        rows = _read_rows(target)
        qhash = question_hash(question)
        guess = intent_guess or "unsupported_query"
        for row in rows:
            if (
                row.get("status") == "open"
                and row.get("question_hash") == qhash
                and (row.get("intent_guess") or "unsupported_query") == guess
            ):
                row["count"] = int(row.get("count") or 1) + 1
                row["promote"] = row["count"] >= 2
                row["ts"] = _now_iso()
                _write_rows(target, rows)
                return True
        rows.append(
            build_gap(
                question=question,
                l1_reason=l1_reason,
                intent_guess=intent_guess,
                entity=entity,
                expected_value=expected_value,
            )
        )
        _write_rows(target, rows)
        return True
    except Exception:  # noqa: BLE001 — FAIL-OPEN：缺口写入失败不影响主链路
        return False
