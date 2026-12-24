"""65 标注系统 · SQLite 台账（7 表 + 状态机 + 只追加审计）。

口径来源：SPEC-65 §7（七表）、§6（状态机）、§14 C2/C7。
设计原则：
- 只写本域 runtime 下的库，不碰 19 生产库；
- 状态机非法跃迁一律抛 InvalidTransition，禁止"直接 export"绕过标注；
- audit_log 用 trigger 实现只追加，任何 UPDATE/DELETE 都被数据库拒绝。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id         TEXT PRIMARY KEY,
    schema_id       TEXT NOT NULL,
    schema_version  TEXT NOT NULL,
    item_json       TEXT NOT NULL,
    assignments_json TEXT NOT NULL,
    blind           INTEGER NOT NULL,
    status          TEXT NOT NULL,
    suggestions_json TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assignments (
    task_id     TEXT NOT NULL,
    annotator   TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    blind       INTEGER NOT NULL,
    PRIMARY KEY (task_id, annotator),
    FOREIGN KEY (task_id) REFERENCES tasks(task_id)
);

CREATE TABLE IF NOT EXISTS records (
    record_id    TEXT PRIMARY KEY,
    task_id      TEXT NOT NULL,
    annotator    TEXT NOT NULL,
    labels_json  TEXT NOT NULL,
    confidence   REAL NOT NULL,
    elapsed_ms   INTEGER NOT NULL,
    label_source TEXT NOT NULL,
    arbiter      TEXT,
    reason       TEXT,
    rationale_json TEXT NOT NULL DEFAULT '{}',
    provenance_json TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id)
);

CREATE TABLE IF NOT EXISTS agreements (
    task_id     TEXT PRIMARY KEY,
    alpha_item  REAL NOT NULL,
    agree_bool  INTEGER NOT NULL,
    decided_at  TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id)
);

CREATE TABLE IF NOT EXISTS arbitrations (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id            TEXT NOT NULL,
    arbiter            TEXT NOT NULL,
    final_labels_json  TEXT NOT NULL,
    reason             TEXT NOT NULL,
    decided_at         TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id)
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id  TEXT PRIMARY KEY,
    annotator   TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    ended_at    TEXT,
    item_count  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS audit_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL,
    actor        TEXT NOT NULL,
    action       TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
"""

# 状态机：pending → assigned → labeled → arbitrated/exported；blocked/skipped 可回 pending
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"assigned", "blocked", "skipped"},
    "assigned": {"labeled", "skipped", "blocked"},
    "labeled": {"arbitrated", "exported"},
    "arbitrated": {"exported"},
    "blocked": {"pending"},
    "skipped": {"pending"},
    "exported": set(),
}


class InvalidTransition(Exception):
    """非法状态跃迁。"""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: str):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(SCHEMA_SQL)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """兼容旧库：缺列就地 ALTER 补齐（不重建库、不丢历史记录）。

        v0.2 增 records.rationale_json / records.provenance_json；
        I-06 增 tasks.suggestions_json。
        """
        wanted = {
            "records": {
                "rationale_json": "TEXT NOT NULL DEFAULT '{}'",
                "provenance_json": "TEXT NOT NULL DEFAULT '{}'",
            },
            "tasks": {"suggestions_json": "TEXT NOT NULL DEFAULT '{}'"},
        }
        for table, columns in wanted.items():
            present = {
                row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
            if not present:
                continue
            for name, ddl in columns.items():
                if name not in present:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

    # ------------------------------------------------------------ 元信息

    def table_names(self) -> list[str]:
        rows = self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return [row["name"] for row in rows]

    def journal_mode(self) -> str:
        return self._conn.execute("PRAGMA journal_mode").fetchone()[0]

    # ------------------------------------------------------------ 审计

    def audit(self, actor: str, action: str, payload: dict[str, Any] | None = None) -> None:
        self._conn.execute(
            "INSERT INTO audit_log (ts, actor, action, payload_json) VALUES (?, ?, ?, ?)",
            (_now(), actor, action, json.dumps(payload or {}, ensure_ascii=False)),
        )
        self._conn.commit()

    def list_audit(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT id, ts, actor, action, payload_json FROM audit_log ORDER BY id ASC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "ts": row["ts"],
                "actor": row["actor"],
                "action": row["action"],
                "payload": json.loads(row["payload_json"]),
            }
            for row in rows
        ]

    # ------------------------------------------------------------ 任务

    def create_task(self, task: dict[str, Any]) -> str:
        self._conn.execute(
            """INSERT INTO tasks
               (task_id, schema_id, schema_version, item_json, assignments_json, blind,
                status, suggestions_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task["task_id"],
                task["schema_id"],
                task["schema_version"],
                json.dumps(task["item"], ensure_ascii=False),
                json.dumps(task["assignments"], ensure_ascii=False),
                1 if task.get("blind", True) else 0,
                task.get("status", "pending"),
                json.dumps(task.get("suggestions") or {}, ensure_ascii=False),
                task.get("created_at", _now()),
            ),
        )
        for annotator in task["assignments"]:
            self._conn.execute(
                "INSERT INTO assignments (task_id, annotator, assigned_at, blind) VALUES (?, ?, ?, ?)",
                (task["task_id"], annotator, _now(), 1 if task.get("blind", True) else 0),
            )
        self._conn.commit()
        self.audit("system", "create_task", {"task_id": task["task_id"]})
        return task["task_id"]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        return {
            "task_id": row["task_id"],
            "schema_id": row["schema_id"],
            "schema_version": row["schema_version"],
            "item": json.loads(row["item_json"]),
            "assignments": json.loads(row["assignments_json"]),
            "blind": bool(row["blind"]),
            "status": row["status"],
            "suggestions": json.loads(row["suggestions_json"] or "{}"),
            "created_at": row["created_at"],
        }

    def list_tasks(
        self,
        status: str | None = None,
        annotator: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        sql = "SELECT t.* FROM tasks t"
        clauses: list[str] = []
        params: list[Any] = []
        if annotator:
            sql += " JOIN assignments a ON a.task_id = t.task_id"
            clauses.append("a.annotator = ?")
            params.append(annotator)
        if status:
            clauses.append("t.status = ?")
            params.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY t.created_at ASC, t.task_id ASC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [self.get_task(row["task_id"]) for row in rows]

    def update_status(self, task_id: str, new_status: str, actor: str = "system") -> None:
        row = self._conn.execute(
            "SELECT status FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"任务不存在: {task_id}")
        current = row["status"]
        if new_status not in ALLOWED_TRANSITIONS.get(current, set()):
            raise InvalidTransition(f"{current} → {new_status} 不被允许（task={task_id}）")
        self._conn.execute("UPDATE tasks SET status = ? WHERE task_id = ?", (new_status, task_id))
        self._conn.commit()
        self.audit(actor, "update_status", {"task_id": task_id, "from": current, "to": new_status})

    def assign(self, task_id: str, annotator: str, blind: bool = True) -> None:
        task = self.get_task(task_id)
        if task is None:
            raise KeyError(f"任务不存在: {task_id}")
        self._conn.execute(
            "INSERT OR IGNORE INTO assignments (task_id, annotator, assigned_at, blind) VALUES (?, ?, ?, ?)",
            (task_id, annotator, _now(), 1 if blind else 0),
        )
        self._conn.commit()
        if task["status"] == "pending":
            self.update_status(task_id, "assigned", actor="system")
        self.audit("system", "assign", {"task_id": task_id, "annotator": annotator})

    # ------------------------------------------------------------ 标注结果

    def add_record(self, record: dict[str, Any]) -> str:
        self._conn.execute(
            """INSERT INTO records
               (record_id, task_id, annotator, labels_json, confidence, elapsed_ms,
                label_source, arbiter, reason, rationale_json, provenance_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record["record_id"],
                record["task_id"],
                record["annotator"],
                json.dumps(record["labels"], ensure_ascii=False),
                float(record["confidence"]),
                int(record["elapsed_ms"]),
                record["label_source"],
                record.get("arbiter"),
                record.get("reason"),
                json.dumps(record.get("rationale") or {}, ensure_ascii=False),
                json.dumps(record.get("provenance") or {}, ensure_ascii=False),
                record.get("created_at", _now()),
            ),
        )
        self._conn.commit()
        self.audit(record["annotator"], "add_record", {"record_id": record["record_id"]})
        return record["record_id"]

    def list_records(self, task_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM records WHERE task_id = ? ORDER BY created_at ASC", (task_id,)
        ).fetchall()
        return [self._row_to_record(row) for row in rows]

    @staticmethod
    def _row_to_record(row: Any) -> dict[str, Any]:
        return {
            "record_id": row["record_id"],
            "task_id": row["task_id"],
            "annotator": row["annotator"],
            "labels": json.loads(row["labels_json"]),
            "rationale": json.loads(row["rationale_json"] or "{}"),
            "provenance": json.loads(row["provenance_json"] or "{}"),
            "confidence": row["confidence"],
            "elapsed_ms": row["elapsed_ms"],
            "label_source": row["label_source"],
            "arbiter": row["arbiter"],
            "reason": row["reason"],
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------ 一致性与仲裁

    def upsert_agreement(self, task_id: str, alpha_item: float, agree: bool) -> None:
        self._conn.execute(
            """INSERT INTO agreements (task_id, alpha_item, agree_bool, decided_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(task_id) DO UPDATE SET
                 alpha_item=excluded.alpha_item,
                 agree_bool=excluded.agree_bool,
                 decided_at=excluded.decided_at""",
            (task_id, float(alpha_item), 1 if agree else 0, _now()),
        )
        self._conn.commit()
        self.audit("system", "upsert_agreement", {"task_id": task_id, "alpha_item": alpha_item})

    def add_arbitration(
        self, task_id: str, arbiter: str, final_labels: dict[str, Any], reason: str
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO arbitrations (task_id, arbiter, final_labels_json, reason, decided_at)
               VALUES (?, ?, ?, ?, ?)""",
            (task_id, arbiter, json.dumps(final_labels, ensure_ascii=False), reason, _now()),
        )
        self._conn.commit()
        self.audit(arbiter, "add_arbitration", {"task_id": task_id})
        return int(cur.lastrowid)

    # ------------------------------------------------------------ 会话

    def list_all_records(self) -> list[dict[str, Any]]:
        """全量记录，供 α 计算与分歧扫描使用（按 task 归组在调用侧完成）。"""
        rows = self._conn.execute(
            "SELECT * FROM records ORDER BY task_id ASC, created_at ASC"
        ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def next_record_id(self, day: str) -> str:
        """按当日累计数生成 R-YYYYMMDD-NNNNNN，保证同日唯一。"""
        row = self._conn.execute(
            "SELECT COUNT(*) AS c FROM records WHERE record_id LIKE ?", (f"R-{day}-%",)
        ).fetchone()
        return f"R-{day}-{int(row['c']) + 1:06d}"

    def stats_for_annotator(self, annotator: str) -> dict[str, Any]:
        total = self._conn.execute(
            "SELECT COUNT(*) AS c FROM assignments WHERE annotator = ?", (annotator,)
        ).fetchone()["c"]
        row = self._conn.execute(
            """SELECT COUNT(DISTINCT task_id) AS done, AVG(elapsed_ms) AS avg_ms
               FROM records WHERE annotator = ?""",
            (annotator,),
        ).fetchone()
        return {
            "annotator": annotator,
            "total": int(total),
            "done": int(row["done"] or 0),
            "avg_elapsed_ms": float(row["avg_ms"] or 0.0),
        }

    def start_session(self, annotator: str) -> str:
        session_id = f"S-{datetime.now().strftime('%Y%m%d%H%M%S')}-{annotator}"
        self._conn.execute(
            "INSERT INTO sessions (session_id, annotator, started_at, item_count) VALUES (?, ?, ?, 0)",
            (session_id, annotator, _now()),
        )
        self._conn.commit()
        return session_id

    def end_session(self, session_id: str, item_count: int = 0) -> None:
        self._conn.execute(
            "UPDATE sessions SET ended_at = ?, item_count = ? WHERE session_id = ?",
            (_now(), int(item_count), session_id),
        )
        self._conn.commit()

    def close(self) -> None:
        # 关闭前把 WAL 合回主库，避免残留 -wal/-shm 被外部清理后引发数据疑问
        try:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.DatabaseError:
            pass
        self._conn.close()
