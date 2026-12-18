#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出 45 评测判定 → runtime/verdicts.jsonl（供 15 监控采集）。

职责与边界：
- 只读评测库（经 EvalRepo 接口），不写业务表、不触发评测；
- 输出单文件快照（原子替换），可重复执行（幂等）；
- 生产 DSN 与 api/server.py 同源：环境变量 EVAL_PG_DSN；
- 本地无库可 --dry-run 只打印统计，不落盘。

用法：
    EVAL_PG_DSN=... python3 scripts/export_verdicts.py
    python3 scripts/export_verdicts.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DEFAULT_OUT = BASE / "runtime" / "verdicts.jsonl"


def _json_default(obj: object) -> str:
    if isinstance(obj, datetime):
        return obj.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(obj)


def summarize(rows: list[dict]) -> dict:
    by_verdict: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for row in rows:
        verdict = str(row.get("verdict") or "pending")
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        status = str(row.get("status") or "unknown")
        by_status[status] = by_status.get(status, 0) + 1
    return {"total": len(rows), "by_verdict": by_verdict, "by_status": by_status}


def export_verdicts(repo, out: Path = DEFAULT_OUT, limit: int = 1000) -> dict:
    """把 repo.list_requests() 的结果写成 JSONL 快照，返回统计。"""
    rows = repo.list_requests(limit=limit)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, default=_json_default) + "\n")
    tmp.replace(out)
    summary = summarize(rows)
    summary["out"] = str(out)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 45 评测判定快照")
    parser.add_argument("--dsn", default=os.getenv("EVAL_PG_DSN", ""))
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if not args.dsn:
        print("[export-verdicts] 缺少 EVAL_PG_DSN（或 --dsn）", file=sys.stderr)
        return 1

    sys.path.insert(0, str(BASE))
    try:
        from storage.repo import PgRepo
    except ImportError as exc:  # psycopg 未安装
        print(f"[export-verdicts] 无法加载 PgRepo: {exc}", file=sys.stderr)
        return 2

    repo = PgRepo(args.dsn)
    if args.dry_run:
        rows = repo.list_requests(limit=args.limit)
        print(json.dumps(summarize(rows), ensure_ascii=False))
        return 0

    summary = export_verdicts(repo, out=args.out, limit=args.limit)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
