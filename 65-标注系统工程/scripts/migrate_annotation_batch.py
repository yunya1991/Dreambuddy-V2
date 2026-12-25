"""Preview or migrate an untouched news_event_v1 SQLite batch."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = "news_event_v1"
OLD = "1.0.0"
NEW = "1.1.0"
REVIEWED_SHA256 = "b019993e726211a5881648e62482e5d10f9836539ad8e61ac437fdbf55767d90"
REGISTRY = Path(__file__).resolve().parents[2] / "64-模型训练体系/registry/label_schema_active.json"


def migrate(db: Path, apply: bool, expected: int | None) -> dict:
    if hashlib.sha256(REGISTRY.read_bytes()).hexdigest() != REVIEWED_SHA256:
        raise ValueError("当前契约不等于已审查的 v1.1.0，停止迁移")
    mode = "rw" if apply else "ro"
    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode={mode}", uri=True)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        total, eligible = conn.execute(
            """SELECT COUNT(*), COUNT(CASE WHEN t.schema_version = ? AND t.status = 'pending'
                   AND NOT EXISTS (SELECT 1 FROM records r WHERE r.task_id = t.task_id)
                   AND NOT EXISTS (SELECT 1 FROM arbitrations a WHERE a.task_id = t.task_id)
                   AND NOT EXISTS (SELECT 1 FROM agreements g WHERE g.task_id = t.task_id)
                   THEN 1 END)
               FROM tasks t WHERE t.schema_id = ?""",
            (OLD, SCHEMA),
        ).fetchone()
        report = {
            "schema_id": SCHEMA,
            "from": OLD,
            "to": NEW,
            "total": total,
            "eligible": eligible,
            "blocked": total - eligible,
            "applied": 0,
            "changes": [
                "rationale_required",
                "importance ordinal",
                "min_alpha 0.75 → 0.67",
                "report_kappa",
            ],
        }
        if apply:
            if not total or total != eligible or total != expected:
                raise ValueError(f"整批迁移条件不满足: {report}")
            updated = conn.execute(
                "UPDATE tasks SET schema_version = ? WHERE schema_id = ? AND schema_version = ?",
                (NEW, SCHEMA, OLD),
            ).rowcount
            if updated != total:
                raise ValueError("更新计数不一致，已回滚")
            report["applied"] = updated
            conn.execute(
                "INSERT INTO audit_log(ts,actor,action,payload_json) VALUES(datetime('now'),?,?,?)",
                ("operator", "migrate_annotation_batch", json.dumps(report, ensure_ascii=False)),
            )
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path, help="SQLite 副本路径")
    parser.add_argument("--apply", action="store_true", help="实际写入；默认只读预检")
    parser.add_argument("--expect-count", type=int)
    args = parser.parse_args()
    if args.apply and not args.expect_count:
        parser.error("--apply 必须显式指定正数 --expect-count")
    try:
        result = migrate(args.db, args.apply, args.expect_count)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
