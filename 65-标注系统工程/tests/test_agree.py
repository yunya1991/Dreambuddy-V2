"""T5 RED — Krippendorff's α 验收用例（先红后绿）。

口径：REVIEW P0-1 已把统计量定为 Krippendorff's α（nominal），非 Cohen's κ。
要求：支持多标注者、支持 missing、支持同一人重标（不区分标注者身份）。
"""

from __future__ import annotations

import pytest

# ---------------------------------------------------------------- known-answer


def test_perfect_agreement_is_one(agree_mod):
    units = {"t1": ["a", "a"], "t2": ["b", "b"], "t3": ["a", "a"]}
    assert agree_mod.alpha_nominal(units) == pytest.approx(1.0)


def test_known_counterexample(agree_mod):
    """两 unit 两标注者：unit1 全 a，unit2 一个 a 一个 b。

    n=4, n_a=3, n_b=1 → D_e=(16-10)/12=0.5
    disagree: u1=0, u2=(4-2)/(2-1)=2 → D_o=2/4=0.5
    α = 1 - 0.5/0.5 = 0
    """
    units = {"t1": ["a", "a"], "t2": ["a", "b"]}
    assert agree_mod.alpha_nominal(units) == pytest.approx(0.0, abs=1e-9)


def test_three_annotators_with_missing(agree_mod):
    units = {"t1": ["a", "a", "a"], "t2": ["b", "b", None], "t3": ["a", None, "a"]}
    assert agree_mod.alpha_nominal(units) == pytest.approx(1.0)


def test_single_annotator_returns_none(agree_mod):
    """每人只标一次（m=1）时无对偶，α 不可算，必须返回 None 而不是 0 或 1。"""
    units = {"t1": ["a"], "t2": ["b"]}
    assert agree_mod.alpha_nominal(units) is None


def test_unequal_counts_across_units(agree_mod):
    """不同 unit 的标注人数不同（3 人 / 2 人 / 2 人）时仍可计算。"""
    units = {
        "t1": ["a", "a", "a"],
        "t2": ["a", "a"],
        "t3": ["b", "b"],
    }
    value = agree_mod.alpha_nominal(units)
    assert value is not None
    assert -1.0 <= value <= 1.0


def test_negative_alpha_possible(agree_mod):
    """系统性反向一致（总是互补）时 α 应为负值，不能被截断成 0。"""
    units = {"t1": ["a", "b"], "t2": ["b", "a"], "t3": ["a", "b"], "t4": ["b", "a"]}
    value = agree_mod.alpha_nominal(units)
    assert value is not None
    assert value < 0


# ---------------------------------------------------------------- 从 records 汇总


def test_summarize_per_label(agree_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "a.db"))
    store.create_task(
        {
            "task_id": "T-20261224-000001",
            "schema_id": "news_event_v1",
            "schema_version": "1.0.0",
            "item": {"item_id": "e1", "source": "29.event_samples", "text": "x", "context": {}},
            "assignments": ["A", "B"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T00:00:00+08:00",
        }
    )
    for annotator in ("A", "B"):
        store.add_record(
            {
                "record_id": f"R-20261224-00000{1 if annotator == 'A' else 2}",
                "task_id": "T-20261224-000001",
                "annotator": annotator,
                "labels": {
                    "event_type": "monetary_policy",
                    "direction": "positive",
                    "importance": "3",
                },
                "confidence": 0.8,
                "elapsed_ms": 1000,
                "label_source": "human_double",
            }
        )

    summary = agree_mod.summarize(store, ["event_type", "direction", "importance"])
    assert summary["n_units"] == 1
    assert summary["per_label"]["event_type"] == pytest.approx(1.0)
    assert summary["insufficient"] == []
    store.close()


def test_summarize_flags_insufficient(agree_mod, store_mod, tmp_path):
    """只有一人标过时，所有标签都应进 insufficient，且 overall 为 None。"""
    store = store_mod.Store(str(tmp_path / "b.db"))
    store.create_task(
        {
            "task_id": "T-20261224-000002",
            "schema_id": "news_event_v1",
            "schema_version": "1.0.0",
            "item": {"item_id": "e2", "source": "29.event_samples", "text": "y", "context": {}},
            "assignments": ["A"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T00:00:00+08:00",
        }
    )
    store.add_record(
        {
            "record_id": "R-20261224-000003",
            "task_id": "T-20261224-000002",
            "annotator": "A",
            "labels": {"event_type": "macro_data", "direction": "neutral", "importance": "2"},
            "confidence": 0.7,
            "elapsed_ms": 900,
            "label_source": "human_single",
        }
    )
    summary = agree_mod.summarize(store, ["event_type", "direction", "importance"])
    assert summary["n_units"] == 1
    assert set(summary["insufficient"]) == {"event_type", "direction", "importance"}
    assert summary["overall"] is None
    store.close()


def test_summarize_lists_disagreements(agree_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "c.db"))
    for i, (lbl_a, lbl_b) in enumerate(
        [("monetary_policy", "monetary_policy"), ("macro_data", "fiscal_policy")], start=1
    ):
        task_id = f"T-20261224-{i:06d}"
        store.create_task(
            {
                "task_id": task_id,
                "schema_id": "news_event_v1",
                "schema_version": "1.0.0",
                "item": {
                    "item_id": f"e{i}",
                    "source": "29.event_samples",
                    "text": f"t{i}",
                    "context": {},
                },
                "assignments": ["A", "B"],
                "blind": True,
                "status": "pending",
                "created_at": "2026-12-24T00:00:00+08:00",
            }
        )
        for annotator, value in (("A", lbl_a), ("B", lbl_b)):
            store.add_record(
                {
                    "record_id": f"R-20261224-{i}{'1' if annotator == 'A' else '2'}",
                    "task_id": task_id,
                    "annotator": annotator,
                    "labels": {"event_type": value, "direction": "positive", "importance": "3"},
                    "confidence": 0.8,
                    "elapsed_ms": 1000,
                    "label_source": "human_double",
                }
            )

    disagreements = agree_mod.list_disagreements(store)
    assert len(disagreements) == 1
    assert disagreements[0]["task_id"] == "T-20261224-000002"
    assert set(disagreements[0]["conflict_labels"]) == {"event_type"}
    store.close()
