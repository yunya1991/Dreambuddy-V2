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


# ---------------------------------------------------------------- ordinal（I-02）


def test_ordinal_perfect_agreement_is_one(agree_mod):
    """5 个标注者全给 3 → 无分歧，ordinal α = 1.0。"""
    units = {"t1": ["3", "3", "3", "3", "3"]}
    assert agree_mod.alpha_nominal(units, metric="ordinal") == pytest.approx(1.0)


def test_ordinal_beats_nominal_on_adjacent_disagreements(agree_mod):
    """手算对照：全部为相邻档分歧（1/2、2/3、3/4、4/5、1/2）。

    nominal：D_o=1.0，D_e=78/90=0.8667 → α=-0.1538
    ordinal：δ² 按档距加权，D_o=5.0，D_e=1580/90=17.5556 → α=1-5/17.5556=0.7152
    结论：同样是"分歧"，相邻档分歧在 ordinal 口径下应远高于 nominal。
    """
    units = {
        "t1": ["1", "2"],
        "t2": ["2", "3"],
        "t3": ["3", "4"],
        "t4": ["4", "5"],
        "t5": ["1", "2"],
    }
    nominal = agree_mod.alpha_nominal(units, metric="nominal")
    ordinal = agree_mod.alpha_nominal(units, metric="ordinal")
    assert nominal == pytest.approx(-0.1538, abs=1e-4)
    assert ordinal == pytest.approx(0.7152, abs=1e-3)
    assert ordinal > nominal


def test_unknown_metric_rejected(agree_mod):
    with pytest.raises(ValueError):
        agree_mod.alpha_nominal({"t1": ["a", "b"]}, metric="interval")


# ---------------------------------------------------------------- Cohen's κ（I-03）


def test_cohen_kappa_known_answer(agree_mod):
    """(a,a)(a,a)(b,b)(a,b)：p_o=0.75，p_e=0.5 → κ=0.5。"""
    pairs = [("a", "a"), ("a", "a"), ("b", "b"), ("a", "b")]
    assert agree_mod.cohen_kappa(pairs) == pytest.approx(0.5, abs=1e-9)


def test_cohen_kappa_perfect_agreement(agree_mod):
    pairs = [("a", "a"), ("b", "b"), ("a", "a")]
    assert agree_mod.cohen_kappa(pairs) == pytest.approx(1.0, abs=1e-9)


def test_cohen_kappa_insufficient_pairs_returns_none(agree_mod):
    """只有一对（或含 missing 后不足两对）时 κ 不可算。"""
    assert agree_mod.cohen_kappa([("a", "a")]) is None
    assert agree_mod.cohen_kappa([("a", None), ("b", None)]) is None


def test_summarize_uses_ordinal_for_importance(agree_mod, store_mod, tmp_path):
    """importance 传 ordinal 时 per_label_metric 必须回显，κ 在双标注者场景可算。"""
    store = store_mod.Store(str(tmp_path / "ord.db"))
    for idx, (a_imp, b_imp) in enumerate([("3", "4"), ("3", "3"), ("2", "2")], start=1):
        task_id = f"T-20261224-{idx:06d}"
        store.create_task(
            {
                "task_id": task_id,
                "schema_id": "news_event_v1",
                "schema_version": "1.1.0",
                "item": {
                    "item_id": f"e{idx}",
                    "source": "29.event_samples",
                    "text": "x",
                    "context": {},
                },
                "assignments": ["A", "B"],
                "blind": True,
                "status": "pending",
                "created_at": "2026-12-24T00:00:00+08:00",
            }
        )
        for annotator, imp in (("A", a_imp), ("B", b_imp)):
            store.add_record(
                {
                    "record_id": f"R-20261224-{idx}{'1' if annotator == 'A' else '2'}",
                    "task_id": task_id,
                    "annotator": annotator,
                    "labels": {
                        "event_type": "monetary_policy",
                        "direction": "positive",
                        "importance": imp,
                    },
                    "confidence": 0.8,
                    "elapsed_ms": 1000,
                    "label_source": "human_double",
                }
            )

    summary = agree_mod.summarize(
        store,
        ["event_type", "direction", "importance"],
        {"importance": "ordinal"},
    )
    assert summary["per_label_metric"]["importance"] == "ordinal"
    assert summary["per_label_metric"]["event_type"] == "nominal"
    assert summary["kappa"]["per_label"]["importance"] is not None
    assert summary["kappa"]["overall"] is not None
    store.close()


def test_summarize_filters_by_schema_version(agree_mod, store_mod, tmp_path):
    """G2：α 只统计生效口径的任务，旧版本任务的记录不得参与一致率。"""
    store = store_mod.Store(str(tmp_path / "ver.db"))
    for task_id, version in (("T-20261224-000001", "1.0.0"), ("T-20261225-000001", "1.1.0")):
        store.create_task(
            {
                "task_id": task_id,
                "schema_id": "news_event_v1",
                "schema_version": version,
                "item": {
                    "item_id": task_id,
                    "source": "29.event_samples",
                    "text": "x",
                    "context": {},
                },
                "assignments": ["A", "B"],
                "blind": True,
                "status": "pending",
                "created_at": "2026-12-24T00:00:00+08:00",
            }
        )
        for annotator in ("A", "B"):
            store.add_record(
                {
                    "record_id": f"R-{task_id}-{annotator}",
                    "task_id": task_id,
                    "annotator": annotator,
                    "labels": {"event_type": "monetary_policy"},
                    "confidence": 0.8,
                    "elapsed_ms": 1000,
                    "label_source": "human_double",
                }
            )

    scoped = agree_mod.summarize(store, ["event_type"], schema_version="1.1.0")
    assert scoped["n_records"] == 2
    assert scoped["n_units"] == 1
    assert scoped["per_label"]["event_type"] == pytest.approx(1.0)
    assert agree_mod.summarize(store, ["event_type"])["n_records"] == 4
    store.close()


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


# ---------------------------------------------------------------- 来源过滤（机器预标不进 α）


class _FakeStore:
    def __init__(self, records):
        self._records = records

    def list_all_records(self, schema_version=None):
        return self._records


def test_records_by_task_excludes_machine_sources(agree_mod):
    """llm_coldstart 必须排除：否则人工采纳预标后 α 虚高（同源偏差伪装成一致性）。"""
    store = _FakeStore(
        [
            {
                "task_id": "T1",
                "annotator": "A",
                "label_source": "human_double",
                "labels": {"x": "1"},
            },
            {
                "task_id": "T1",
                "annotator": "LLM",
                "label_source": "llm_coldstart",
                "labels": {"x": "1"},
            },
            {"task_id": "T1", "annotator": "R", "label_source": "rule", "labels": {"x": "1"}},
        ]
    )
    grouped = agree_mod.records_by_task(store)

    assert len(grouped["T1"]) == 1
    assert grouped["T1"][0]["annotator"] == "A"


def test_records_by_task_keeps_arbitrated(agree_mod):
    store = _FakeStore(
        [
            {
                "task_id": "T2",
                "annotator": "A",
                "label_source": "human_single",
                "labels": {"x": "1"},
            },
            {"task_id": "T2", "annotator": "C", "label_source": "arbitrated", "labels": {"x": "2"}},
        ]
    )
    grouped = agree_mod.records_by_task(store)

    assert len(grouped["T2"]) == 2
