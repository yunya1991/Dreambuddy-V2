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
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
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

CREATE INDEX IF NOT EXISTS records_task_annotator ON records (task_id, annotator);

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

CREATE TABLE IF NOT EXISTS prelabel_verdicts (
    task_id            TEXT PRIMARY KEY,
    annotator          TEXT NOT NULL,
    verdict            TEXT NOT NULL,
    note               TEXT NOT NULL DEFAULT '',
    prelabel_record_id TEXT,
    created_at         TEXT NOT NULL,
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


class SubmissionConflict(Exception):
    """任务或标注员当前不可提交。"""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: str):
        self._db_path = db_path
        self._submission_lock = Lock()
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
        self._insert_audit(self._conn, actor, action, payload)
        self._conn.commit()

    @staticmethod
    def _insert_audit(
        conn: sqlite3.Connection, actor: str, action: str, payload: dict[str, Any] | None
    ) -> None:
        conn.execute(
            "INSERT INTO audit_log (ts, actor, action, payload_json) VALUES (?, ?, ?, ?)",
            (_now(), actor, action, json.dumps(payload or {}, ensure_ascii=False)),
        )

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
        return None if row is None else self._row_to_task(row)

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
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
        *,
        include_personal_completion: bool = False,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        sql = "SELECT t.*"
        if include_personal_completion:
            sql += """, EXISTS (SELECT 1 FROM records r
                                 WHERE r.task_id = t.task_id AND r.annotator = ?) AS my_labels_done"""
            params.append(annotator)
        sql += " FROM tasks t"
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
        tasks = [self._row_to_task(row) for row in rows]
        if include_personal_completion:
            for task, row in zip(tasks, rows, strict=True):
                task["my_labels_done"] = bool(row["my_labels_done"])
        return tasks

    def count_tasks(self, schema_id: str | None = None, schema_version: str | None = None) -> int:
        """按口径统计任务数，供 gen 的版本级幂等判据使用（不按 limit 截断）。"""
        clauses: list[str] = []
        params: list[Any] = []
        if schema_id:
            clauses.append("schema_id = ?")
            params.append(schema_id)
        if schema_version:
            clauses.append("schema_version = ?")
            params.append(schema_version)
        sql = "SELECT COUNT(*) AS c FROM tasks"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        return int(self._conn.execute(sql, params).fetchone()["c"])

    def existing_item_ids(self, schema_id: str | None = None) -> set[str]:
        """已建任务覆盖的 item_id 集合，供增量生成做事件级去重。

        tasks 表没有 (schema_id, item_id) 唯一约束，只能回读 item_json 判断；
        这里解析 JSON 而不依赖 SQLite JSON1 编译选项（不同机器不一定带）。
        """
        sql = "SELECT item_json FROM tasks"
        params: list[Any] = []
        if schema_id:
            sql += " WHERE schema_id = ?"
            params.append(schema_id)
        ids: set[str] = set()
        for row in self._conn.execute(sql, params):
            try:
                item = json.loads(row["item_json"] or "{}")
            except ValueError:
                continue
            item_id = item.get("item_id")
            if item_id:
                ids.add(str(item_id))
        return ids

    def next_task_index(self, today: str) -> int:
        """当天下一个可用序号（T-YYYYMMDD-000001 起），避免同日增量撞 task_id 主键。"""
        row = self._conn.execute(
            "SELECT task_id FROM tasks WHERE task_id LIKE ? ORDER BY task_id DESC LIMIT 1",
            (f"T-{today}-%",),
        ).fetchone()
        if row is None:
            return 1
        try:
            return int(str(row["task_id"]).rsplit("-", 1)[1]) + 1
        except (IndexError, ValueError):
            return 1

    def prelabeled_task_ids(self, label_source: str = "llm_coldstart") -> set[str]:
        """已有机器预标的 task_id 集合（增量标注要跳过，避免重复烧 4 分钟/条）。"""
        rows = self._conn.execute(
            "SELECT DISTINCT task_id FROM records WHERE label_source = ?", (label_source,)
        ).fetchall()
        return {str(row["task_id"]) for row in rows}

    def update_status(self, task_id: str, new_status: str, actor: str = "system") -> None:
        row = self._conn.execute(
            "SELECT status FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"任务不存在: {task_id}")
        self._transition(self._conn, task_id, row["status"], new_status, actor)
        self._conn.commit()

    def _transition(
        self, conn: sqlite3.Connection, task_id: str, current: str, new_status: str, actor: str
    ) -> None:
        if new_status not in ALLOWED_TRANSITIONS.get(current, set()):
            raise InvalidTransition(f"{current} → {new_status} 不被允许（task={task_id}）")
        conn.execute("UPDATE tasks SET status = ? WHERE task_id = ?", (new_status, task_id))
        self._insert_audit(
            conn, actor, "update_status", {"task_id": task_id, "from": current, "to": new_status}
        )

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

    def submit_record(
        self, day: str, record: dict[str, Any], *, expected_schema: tuple[str, str]
    ) -> dict[str, Any]:
        task_id, annotator = record["task_id"], record["annotator"]
        # A separate connection keeps unrelated requests from committing this transaction.
        with self._submission_lock:
            db = (
                nullcontext(self._conn)
                if self._db_path == ":memory:"
                else closing(sqlite3.connect(self._db_path))
            )
            with db as conn, conn:
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("BEGIN IMMEDIATE")
                task = conn.execute(
                    "SELECT status, schema_id, schema_version FROM tasks WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                if task is None:
                    raise KeyError(task_id)
                if (task[1], task[2]) != expected_schema:
                    raise SubmissionConflict(
                        f"任务契约 {task[1]}@{task[2]} 与当前 "
                        f"{expected_schema[0]}@{expected_schema[1]} 不一致，请联系管理员"
                    )
                done = {
                    row[0]
                    for row in conn.execute(
                        "SELECT annotator FROM records WHERE task_id = ?", (task_id,)
                    )
                }
                if annotator in done:
                    raise SubmissionConflict("你已提交该任务，请刷新待标列表")
                current = task[0]
                if current not in {"pending", "assigned"}:
                    raise SubmissionConflict(f"当前状态 {current} 不可提交")
                assigned = {
                    row[0]
                    for row in conn.execute(
                        "SELECT annotator FROM assignments WHERE task_id = ?", (task_id,)
                    )
                }
                record_id = self._next_record_id(conn, day)
                self._insert_record(conn, {**record, "record_id": record_id})
                self._insert_audit(conn, annotator, "add_record", {"record_id": record_id})
                done.add(annotator)
                transitions = []
                if current == "pending":
                    transitions.append("assigned")
                if assigned <= done:
                    transitions.append("labeled")
                for status in transitions:
                    self._transition(conn, task_id, current, status, annotator)
                    current = status
                return {
                    "record_id": record_id,
                    "task_status": current,
                    "done_annotators": sorted(done),
                }

    def add_record(self, record: dict[str, Any]) -> str:
        self._insert_record(self._conn, record)
        self._conn.commit()
        self.audit(record["annotator"], "add_record", {"record_id": record["record_id"]})
        return record["record_id"]

    @staticmethod
    def _insert_record(conn: sqlite3.Connection, record: dict[str, Any]) -> None:
        conn.execute(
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

    # ------------------------------------------------------------ 预标人工裁决

    #: 受控删除：只允许清理**机器来源**的坏数据。人工/仲裁记录是审计事实（gold、α 都从
    #: records 派生），删掉等于改口径，必须走纠正流程而不是 DELETE。
    PROTECTED_SOURCES = ("human_single", "human_double", "arbitrated")

    def delete_records(
        self, task_ids: list[str], *, label_source: str, actor: str, reason: str
    ) -> dict[str, Any]:
        """按 task_id 精确删除某来源的记录，删除前把整行快照写进 audit_log。

        为什么必须走这里：records 没有 append-only trigger，裸 SQL DELETE 会静默改口径；
        快照落库后，误删可用 audit 复原，也让「为什么删」可复盘。
        """
        if label_source in self.PROTECTED_SOURCES:
            raise PermissionError(f"人工/仲裁记录不允许删除: {label_source}")
        if not str(reason).strip():
            raise ValueError("删除必须给出 reason（写入 audit，供复盘）")
        deleted: list[str] = []
        skipped: list[str] = []
        with self._submission_lock:
            for task_id in task_ids:
                rows = self._conn.execute(
                    "SELECT * FROM records WHERE task_id = ? AND label_source = ?",
                    (task_id, label_source),
                ).fetchall()
                if not rows:
                    skipped.append(task_id)
                    continue
                for row in rows:
                    self._conn.execute(
                        "DELETE FROM records WHERE record_id = ?", (row["record_id"],)
                    )
                    self._insert_audit(
                        self._conn,
                        actor,
                        "delete_record",
                        {
                            "record_id": row["record_id"],
                            "task_id": task_id,
                            "label_source": label_source,
                            "labels": json.loads(row["labels_json"]),
                            "provenance": json.loads(row["provenance_json"] or "{}"),
                            "created_at": row["created_at"],
                            "reason": reason,
                        },
                    )
                    deleted.append(row["record_id"])
            self._conn.commit()
        return {"deleted": deleted, "skipped": skipped}

    #: 人工对千问预标的三种裁决。采纳写人工记录（human_single），改判由标注台提交后补记，
    #: 驳回只记台账——让「千问预标质量」有可量化口径（采纳率/改判率/驳回率）。
    PRELABEL_VERDICTS = ("adopted", "edited", "rejected")

    def set_prelabel_verdict(
        self,
        task_id: str,
        annotator: str,
        verdict: str,
        note: str = "",
        prelabel_record_id: str | None = None,
    ) -> dict[str, Any]:
        if verdict not in self.PRELABEL_VERDICTS:
            raise ValueError(f"非法裁决: {verdict}（可选 {self.PRELABEL_VERDICTS}）")
        if self.get_task(task_id) is None:
            raise KeyError(f"任务不存在: {task_id}")
        self._conn.execute(
            """INSERT INTO prelabel_verdicts
               (task_id, annotator, verdict, note, prelabel_record_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(task_id) DO UPDATE SET
                 annotator=excluded.annotator,
                 verdict=excluded.verdict,
                 note=excluded.note,
                 prelabel_record_id=excluded.prelabel_record_id,
                 created_at=excluded.created_at""",
            (task_id, annotator, verdict, note, prelabel_record_id, _now()),
        )
        self._insert_audit(
            self._conn,
            annotator,
            "prelabel_verdict",
            {"task_id": task_id, "verdict": verdict, "note": note},
        )
        self._conn.commit()
        return {
            "task_id": task_id,
            "annotator": annotator,
            "verdict": verdict,
            "note": note,
            "prelabel_record_id": prelabel_record_id,
        }

    def prelabel_verdicts(self) -> dict[str, dict[str, Any]]:
        """task_id → 裁决台账行（供待裁决队列与采纳率统计）。"""
        rows = self._conn.execute("SELECT * FROM prelabel_verdicts").fetchall()
        return {row["task_id"]: dict(row) for row in rows}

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

    def reporting_snapshot(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        def read(conn):
            tasks = [self._row_to_task(row) for row in conn.execute("SELECT * FROM tasks")]
            by_id = {task["task_id"]: task for task in tasks}
            for task in tasks:
                task["assignments"] = []
            for task_id, annotator in conn.execute("SELECT task_id, annotator FROM assignments"):
                by_id[task_id]["assignments"].append(annotator)
            records = [
                self._row_to_record(row)
                for row in conn.execute(
                    "SELECT * FROM records ORDER BY task_id, created_at, record_id"
                )
            ]
            return tasks, records

        if self._db_path == ":memory:":
            with self._submission_lock:
                return read(self._conn)
        uri = Path(self._db_path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            return read(conn)

    def list_all_records(self, schema_version: str | None = None) -> list[dict[str, Any]]:
        """全量记录，供 α 计算与分歧扫描使用（按 task 归组在调用侧完成）。

        schema_version 非空时只返回该口径版本任务上的记录——训练数据按口径隔离，
        旧版本记录不得参与 α 与导出。
        """
        if schema_version is None:
            rows = self._conn.execute(
                "SELECT * FROM records ORDER BY task_id, created_at, record_id"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT r.* FROM records r JOIN tasks t ON t.task_id = r.task_id"
                " WHERE t.schema_version = ? ORDER BY r.task_id, r.created_at, r.record_id",
                (schema_version,),
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def next_record_id(self, day: str) -> str:
        """按当日累计数生成 R-YYYYMMDD-NNNNNN，保证同日唯一。"""
        return self._next_record_id(self._conn, day)

    @staticmethod
    def _next_record_id(conn: sqlite3.Connection, day: str) -> str:
        # 必须用「当日已用最大序号 + 1」而不是 COUNT(*)+1：records 允许受控删除后会有空洞，
        # 按行数推算会撞上仍然存在的更大序号（UNIQUE 冲突）。
        prefix = f"R-{day}-"
        row = conn.execute(
            "SELECT MAX(CAST(SUBSTR(record_id, ?) AS INTEGER)) AS m FROM records "
            "WHERE record_id LIKE ?",
            (len(prefix) + 1, f"{prefix}%"),
        ).fetchone()
        # 注意：submit_record 内部用的是原生连接（无 row_factory），这里必须按下标取值。
        return f"{prefix}{int(row[0] or 0) + 1:06d}"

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
