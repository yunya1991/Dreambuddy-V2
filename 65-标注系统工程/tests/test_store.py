"""T1 RED — store 层验收用例（先红后绿）。

口径：SPEC-65 §7 台账七表 + C7 状态机 + audit_log 只追加。
"""

from __future__ import annotations

import sqlite3

import pytest


def _new(store_mod, tmp_path):
    return store_mod.Store(str(tmp_path / "annotation.db"))


def _sample_task(**over):
    task = {
        "task_id": "T-20261224-000001",
        "schema_id": "news_event_v1",
        "schema_version": "1.0.0",
        "item": {
            "item_id": "311248",
            "source": "29.event_samples",
            "text": "MakerDAO发布新提议",
            "context": {"symbol": "MACRO"},
        },
        "assignments": ["A", "B"],
        "blind": True,
        "status": "pending",
        "created_at": "2026-12-24T10:00:00+08:00",
    }
    task.update(over)
    return task


# ---------------------------------------------------------------- 建表与模式


def test_init_creates_seven_tables(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    assert set(store.table_names()) >= {
        "tasks",
        "assignments",
        "records",
        "agreements",
        "arbitrations",
        "sessions",
        "audit_log",
    }
    store.close()


def test_wal_mode_enabled(store_mod, tmp_path):
    """WAL 是多标注员并发读写的必要条件（SPEC §12 风险缓解）。"""
    store = _new(store_mod, tmp_path)
    assert store.journal_mode().lower() == "wal"
    store.close()


# ---------------------------------------------------------------- 任务 CRUD


def test_create_and_get_task_roundtrip(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    task_id = store.create_task(_sample_task())
    assert task_id == "T-20261224-000001"

    got = store.get_task(task_id)
    assert got["schema_id"] == "news_event_v1"
    assert got["item"]["text"] == "MakerDAO发布新提议"
    assert got["blind"] is True
    store.close()


def test_duplicate_task_id_rejected(store_mod, tmp_path):
    import sqlite3

    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task())
    with pytest.raises(sqlite3.IntegrityError):
        store.create_task(_sample_task())
    store.close()


def test_list_tasks_filters_by_annotator_and_status(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task())
    store.create_task(_sample_task(task_id="T-20261224-000002", assignments=["B", "C"]))
    store.assign("T-20261224-000001", "A")

    only_a = store.list_tasks(annotator="A")
    assert [t["task_id"] for t in only_a] == ["T-20261224-000001"]

    assigned = store.list_tasks(status="assigned")
    assert [t["task_id"] for t in assigned] == ["T-20261224-000001"]
    store.close()


# ---------------------------------------------------------------- 口径版本隔离


def _sample_record(task_id, annotator="A"):
    return {
        "record_id": f"R-{task_id}-{annotator}",
        "task_id": task_id,
        "annotator": annotator,
        "labels": {"event_type": "monetary_policy"},
        "rationale": {"event_type": "主体与工具的域归属"},
        "confidence": 0.8,
        "elapsed_ms": 1000,
        "label_source": "human_single",
    }


def test_count_tasks_filters_by_schema_version(store_mod, tmp_path):
    """G1：gen 的幂等判据必须按 schema_version 计数，不能"库里有任务就拒写"。"""
    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task())
    store.create_task(_sample_task(task_id="T-20261225-000001", schema_version="1.1.0"))

    assert store.count_tasks(schema_id="news_event_v1") == 2
    assert store.count_tasks(schema_id="news_event_v1", schema_version="1.0.0") == 1
    assert store.count_tasks(schema_id="news_event_v1", schema_version="1.1.0") == 1
    assert store.count_tasks(schema_id="news_event_v1", schema_version="9.9.9") == 0
    store.close()


def test_list_all_records_filters_by_schema_version(store_mod, tmp_path):
    """G2：导出/α 只认生效口径的记录，旧版本任务上的记录必须隔离。"""
    store = _new(store_mod, tmp_path)
    old_id = store.create_task(_sample_task())
    new_id = store.create_task(_sample_task(task_id="T-20261225-000001", schema_version="1.1.0"))
    store.add_record(_sample_record(old_id))
    store.add_record(_sample_record(new_id))

    scoped = store.list_all_records(schema_version="1.1.0")
    assert [r["task_id"] for r in scoped] == [new_id]
    assert len(store.list_all_records()) == 2
    store.close()


# ---------------------------------------------------------------- 状态机


def test_state_machine_allows_legal_path(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task())
    store.update_status("T-20261224-000001", "assigned")
    store.update_status("T-20261224-000001", "labeled")
    store.update_status("T-20261224-000001", "exported")
    assert store.get_task("T-20261224-000001")["status"] == "exported"
    store.close()


def test_state_machine_rejects_illegal_jump(store_mod, tmp_path):
    """pending 直接跳到 exported 必须被拒绝（跳过标注等于伪造标签）。"""
    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task())
    with pytest.raises(store_mod.InvalidTransition):
        store.update_status("T-20261224-000001", "exported")
    store.close()


def test_exported_is_terminal(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task(status="exported"))
    with pytest.raises(store_mod.InvalidTransition):
        store.update_status("T-20261224-000001", "pending")
    store.close()


# ---------------------------------------------------------------- 外键与只追加


def test_record_requires_existing_task(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        store.add_record(
            {
                "record_id": "R-20261224-000001",
                "task_id": "T-20261224-999999",
                "annotator": "A",
                "labels": {"event_type": "fiscal_policy"},
                "confidence": 0.8,
                "elapsed_ms": 12000,
                "label_source": "human_double",
                "created_at": "2026-12-24T10:01:00+08:00",
            }
        )
    store.close()


def test_audit_log_is_append_only(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task())
    before = len(store.list_audit())
    store.audit("A", "create_task", {"task_id": "T-20261224-000001"})
    assert len(store.list_audit()) == before + 1

    with pytest.raises(sqlite3.DatabaseError):
        store._conn.execute("UPDATE audit_log SET action='tampered'")
    with pytest.raises(sqlite3.DatabaseError):
        store._conn.execute("DELETE FROM audit_log")
    store.close()


def test_status_change_is_audited(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task())
    store.update_status("T-20261224-000001", "assigned", actor="A")
    actions = [row["action"] for row in store.list_audit()]
    assert "update_status" in actions
    store.close()


# ---------------------------------------------------------------- rationale（I-01）


def test_rationale_roundtrip(store_mod, tmp_path):
    store = _new(store_mod, tmp_path)
    store.create_task(_sample_task())
    rationale = {"event_type": "主体为美联储", "importance": "50bp 属常规幅度"}
    store.add_record(
        {
            "record_id": "R-20261224-000001",
            "task_id": "T-20261224-000001",
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "4"},
            "rationale": rationale,
            "confidence": 0.9,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        }
    )
    records = store.list_records("T-20261224-000001")
    assert records[0]["rationale"] == rationale
    assert store.list_all_records()[0]["rationale"] == rationale
    store.close()


def test_rationale_column_migrated_for_old_db(store_mod, tmp_path):
    """旧库（records 无 rationale_json 列）打开时必须自动 ALTER 补列，不能报错。"""
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE tasks (task_id TEXT PRIMARY KEY, schema_id TEXT NOT NULL,
            schema_version TEXT NOT NULL, item_json TEXT NOT NULL,
            assignments_json TEXT NOT NULL, blind INTEGER NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE records (record_id TEXT PRIMARY KEY, task_id TEXT NOT NULL,
            annotator TEXT NOT NULL, labels_json TEXT NOT NULL, confidence REAL NOT NULL,
            elapsed_ms INTEGER NOT NULL, label_source TEXT NOT NULL, arbiter TEXT,
            reason TEXT, created_at TEXT NOT NULL);
        """)
    conn.commit()
    conn.close()

    store = store_mod.Store(str(db_path))
    columns = {row["name"] for row in store._conn.execute("PRAGMA table_info(records)").fetchall()}
    assert "rationale_json" in columns
    store.close()
