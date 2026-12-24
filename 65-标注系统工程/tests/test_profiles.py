"""N6 验收用例：标注员 × 标签 多数票偏离率画像。"""

from __future__ import annotations


def _task(store, idx):
    task_id = f"T-20261224-{idx:06d}"
    store.create_task(
        {
            "task_id": task_id,
            "schema_id": "news_event_v1",
            "schema_version": "1.1.0",
            "item": {
                "item_id": f"e{idx}",
                "source": "29.event_samples",
                "text": f"事件{idx}",
                "context": {"split": "train", "as_of": "2024-05-01T00:00:00"},
            },
            "assignments": ["A", "B", "C"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T00:00:00+08:00",
        }
    )
    return task_id


def _record(store, task_id, annotator, importance):
    store.add_record(
        {
            "record_id": f"R-{task_id[-6:]}-{annotator}",
            "task_id": task_id,
            "annotator": annotator,
            "labels": {
                "event_type": "monetary_policy",
                "direction": "positive",
                "importance": importance,
            },
            "confidence": 0.8,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        }
    )


def test_off_rate_flags_systematic_low_rater(agree_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "n6.db"))
    labels = ["event_type", "direction", "importance"]
    for idx in (1, 2, 3):
        task_id = _task(store, idx)
        _record(store, task_id, "A", "4")
        _record(store, task_id, "B", "4")
        _record(store, task_id, "C", "1")  # C 始终低两档

    profiles = {item["annotator"]: item for item in agree_mod.annotator_profiles(store, labels)}

    assert profiles["C"]["per_label"]["importance"] == {"n": 3, "off": 3, "off_rate": 1.0}
    assert profiles["A"]["per_label"]["importance"]["off"] == 0
    assert profiles["C"]["n_off"] == 3
    assert profiles["A"]["n_off"] == 0
    store.close()


def test_unanimous_units_are_not_scored(agree_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "n6b.db"))
    task_id = _task(store, 1)
    for annotator in ("A", "B", "C"):
        _record(store, task_id, annotator, "4")

    profiles = agree_mod.annotator_profiles(store, ["importance"])
    assert profiles[0]["n_judged"] == 0
    assert profiles[0]["off_rate"] == 0.0
    store.close()


def test_single_annotator_units_count_records_but_not_judged(agree_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "n6c.db"))
    task_id = _task(store, 1)
    _record(store, task_id, "A", "4")

    profiles = agree_mod.annotator_profiles(store, ["importance"])
    assert len(profiles) == 1
    assert profiles[0]["n_records"] == 1
    assert profiles[0]["n_multi_records"] == 0
    assert profiles[0]["n_judged"] == 0
    store.close()


def test_empty_store_returns_empty_list(agree_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "n6d.db"))
    assert agree_mod.annotator_profiles(store, ["importance"]) == []
    store.close()
