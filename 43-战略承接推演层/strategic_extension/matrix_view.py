# -*- coding: utf-8 -*-
"""43 → 54 点阵图适配（P1+，只读）。

把逐币 JSONL 的五维评分投影为 54 `matrix` 图契约（`spec_version=1.0`）：
- 行=资产，列=道/天/地/将/法；`values` 只放 0-1 归一分数；
- 缺失分数写 None + state=unavailable，绝不补 0；
- 单元格标注原始分、状态、是否默认来源（按证据契约的 submetric→domain 映射）；
- 纯函数、不读库、不写信号、不改发布门禁。

产物默认落 `runtime/strategic_extension_matrix.json`，供 54/前端直接消费。
本适配器不声称 D-E19 能力（source_capability=43-strategic），不改 54 任何契约。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from strategic_extension.evidence_provider import load_sources

SPEC_VERSION = "1.0"
SOURCE_CAPABILITY = "43-strategic"
DEFAULT_JSONL = (
    Path(__file__).resolve().parents[1] / "runtime" / "strategic_extension_signals.jsonl"
)
DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "runtime" / "strategic_extension_matrix.json"

DOMAIN_COLUMNS: Tuple[Tuple[str, str], ...] = (
    ("dao", "道"),
    ("tian", "天"),
    ("di", "地"),
    ("jiang", "将"),
    ("fa", "法"),
)

_STATE_LIT = 70.0
_STATE_WARM = 55.0
_STATE_COOL = 40.0

_CACHE: Dict[str, Dict[str, str]] = {}


def _submetric_domain_map() -> Dict[str, str]:
    if "map" not in _CACHE:
        mapping: Dict[str, str] = {}
        for item in load_sources()["submetrics"]:
            for key in item["keys"]:
                mapping[key] = item["domain"]
        _CACHE["map"] = mapping
    return _CACHE["map"]


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _state(score: Optional[float]) -> str:
    if score is None:
        return "unavailable"
    if score >= _STATE_LIT:
        return "lit"
    if score >= _STATE_WARM:
        return "warm"
    if score >= _STATE_COOL:
        return "cool"
    return "cold"


def _symbol_of(record: Mapping[str, Any]) -> str:
    raw = str(record.get("symbol") or "")
    return raw.split("/")[0].strip().upper()


def load_signals(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """读取逐币 JSONL（跳过坏行；原样返回，由 build_matrix 取每币最新）。"""
    jsonl = Path(path or DEFAULT_JSONL)
    records: List[Dict[str, Any]] = []
    if not jsonl.exists():
        return records
    with open(jsonl, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                records.append(item)
    return records


def build_matrix(
    records: Iterable[Mapping[str, Any]],
    *,
    as_of: Optional[str] = None,
    params_version: str = "43-matrix-v1",
) -> Dict[str, Any]:
    """五维点阵图 spec（缺失不补值；同一资产后写覆盖先写）。"""
    latest: Dict[str, Mapping[str, Any]] = {}
    for record in records:
        symbol = _symbol_of(record)
        if symbol:
            latest[symbol] = record

    mapping = _submetric_domain_map()
    row_labels: List[str] = []
    values: List[List[Optional[float]]] = []
    cells: Dict[str, Dict[str, Any]] = {}
    rows: Dict[str, Dict[str, Any]] = {}
    unavailable = 0

    for symbol in sorted(latest):
        payload = latest[symbol].get("payload")
        payload = payload if isinstance(payload, Mapping) else {}
        scores = payload.get("five_scores")
        scores = scores if isinstance(scores, Mapping) else {}
        defaulted = payload.get("defaulted_submetrics")
        defaulted = defaulted if isinstance(defaulted, list) else []

        row_labels.append(symbol)
        line: List[Optional[float]] = []
        for key, _label in DOMAIN_COLUMNS:
            raw = _num(scores.get(key))
            line.append(round(raw / 100.0, 4) if raw is not None else None)
            state = _state(raw)
            if state == "unavailable":
                unavailable += 1
            cells[f"{symbol}|{key}"] = {
                "score": raw,
                "state": state,
                "defaulted": any(mapping.get(item) == key for item in defaulted),
            }
        values.append(line)
        rows[symbol] = {
            "asset_class": payload.get("asset_class"),
            "default_ratio": payload.get("default_ratio"),
            "direction": payload.get("direction"),
            "as_of": latest[symbol].get("ts"),
        }

    if not row_labels:
        quality = {
            "status": "empty",
            "sample_n": 0,
            "as_of": as_of or datetime.now(timezone.utc).isoformat(),
            "degraded_reason": "no_signals",
            "params_version": params_version,
        }
    else:
        degraded_reason = "cell_unavailable" if unavailable else None
        quality = {
            "status": "degraded" if degraded_reason else "good",
            "sample_n": len(row_labels),
            "as_of": as_of or datetime.now(timezone.utc).isoformat(),
            "degraded_reason": degraded_reason,
            "params_version": params_version,
        }

    return {
        "kind": "matrix",
        "spec_version": SPEC_VERSION,
        "title": "43 五维点阵（资产 × 道天地将法）"[:60],
        "source_capability": SOURCE_CAPABILITY,
        "n_scope": "per_cell",
        "dataset": {
            "row_labels": row_labels,
            "col_labels": [label for _key, label in DOMAIN_COLUMNS],
            "values": values,
        },
        "encodings": {
            "row": "symbol",
            "col": "domain",
            "value": "score/100",
            "state": "state",
            "defaulted": "defaulted",
        },
        "annotations": {
            "columns": [{"key": key, "label": label} for key, label in DOMAIN_COLUMNS],
            "cells": cells,
            "rows": rows,
        },
        "quality_ref": "quality",
        "quality": quality,
        "params_version": params_version,
        "caveat": "43 五维分位评分（历史统计），不构成交易建议",
        "truncated": False,
    }


def export_matrix(
    records: Optional[Sequence[Mapping[str, Any]]] = None,
    *,
    output_path: Optional[Path] = None,
    as_of: Optional[str] = None,
) -> Path:
    """生成并落盘点阵图 spec；返回实际写入路径。"""
    doc = build_matrix(
        records if records is not None else load_signals(),
        as_of=as_of,
    )
    path = Path(output_path or DEFAULT_OUTPUT)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="43 五维点阵图导出（matrix spec）")
    parser.add_argument("--input", default=str(DEFAULT_JSONL))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(argv)
    path = export_matrix(load_signals(Path(args.input)), output_path=Path(args.output))
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
