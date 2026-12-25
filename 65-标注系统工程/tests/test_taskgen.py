"""T3 RED — 事件级聚合与配额生成验收用例（先红后绿）。

口径来源：SPEC-65 §9 配额算式（2026-12-24 实测重算）+ C7（配额不足不造数据）。
关键约束：标注单位是**事件**（title 聚合），不是「事件 × 资产」样本。
"""

from __future__ import annotations

import json
from collections import Counter

import pytest


def _rec(title, event_type, ts, asset="crypto_l1l2", event_id="311248", ret24=0.01):
    return {
        "event_id": event_id,
        "title": title,
        "event_type": event_type,
        "sub_type": "easing",
        "ts": ts,
        "asset_class": asset,
        "forward_return_24h": ret24,
        "market_direction": 0,
    }


@pytest.fixture()
def mini_jsonl(tmp_path):
    rows = [
        _rec("A事件", "monetary_policy", "2024-01-01T00:00:00", "crypto_l1l2", "e1"),
        _rec("A事件", "monetary_policy", "2024-01-01T00:00:00", "us_index", "e1"),
        _rec("A事件", "monetary_policy", "2024-01-02T00:00:00", "fx", "e1"),
        _rec("B事件", "macro_data", "2025-08-01T00:00:00", "crypto_l1l2", "e2"),
        _rec("C事件", "fiscal_policy", "2024-03-01T00:00:00", "energy", "e3"),
    ]
    path = tmp_path / "samples.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return path


# ---------------------------------------------------------------- 事件级聚合


def test_aggregate_merges_same_title(sampler_mod, mini_jsonl):
    events = sampler_mod.aggregate(mini_jsonl)
    assert len(events) == 3, "同 title 的三条样本必须合并为一个事件"
    a = next(e for e in events if e.title == "A事件")
    assert set(a.asset_classes) == {"crypto_l1l2", "us_index", "fx"}
    assert a.sample_count == 3


def test_aggregate_keeps_earliest_ts(sampler_mod, mini_jsonl):
    events = sampler_mod.aggregate(mini_jsonl)
    a = next(e for e in events if e.title == "A事件")
    assert a.ts == "2024-01-01T00:00:00", "跨期事件必须以最早 ts 归属，否则泄漏到 test"


def test_split_boundary(sampler_mod, mini_jsonl):
    events = sampler_mod.aggregate(mini_jsonl)
    a = next(e for e in events if e.title == "A事件")
    b = next(e for e in events if e.title == "B事件")
    assert sampler_mod.split_of(a) == "train"
    assert sampler_mod.split_of(b) == "test"


# ---------------------------------------------------------------- 配额生成


def test_tasks_match_contract(taskgen_mod, sampler_mod, mini_jsonl, schema_guard_mod):
    from pathlib import Path

    from jsonschema import Draft202012Validator

    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(mini_jsonl)
    result = taskgen_mod.build_tasks(
        events, schema, quota_total=2, today="20261224", min_per_value=1
    )

    contract_path = Path(__file__).resolve().parents[1] / "contracts" / "annotation_task.v1.json"
    validator = Draft202012Validator(json.loads(contract_path.read_text(encoding="utf-8")))
    for task in result["tasks"]:
        validator.validate(task)


def test_total_equals_quota(taskgen_mod, sampler_mod, mini_jsonl, schema_guard_mod):
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(mini_jsonl)
    result = taskgen_mod.build_tasks(
        events, schema, quota_total=2, today="20261224", min_per_value=1
    )
    assert len(result["tasks"]) == 2
    assert result["blocked"] is False


def test_only_train_split_selected(taskgen_mod, sampler_mod, mini_jsonl, schema_guard_mod):
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(mini_jsonl)
    result = taskgen_mod.build_tasks(
        events, schema, quota_total=2, today="20261224", min_per_value=1
    )
    titles = {t["item"]["text"] for t in result["tasks"]}
    assert "B事件" not in titles, "test 集事件不得进入 P0 任务"


def test_blocked_when_pool_below_min_per_value(
    taskgen_mod, sampler_mod, mini_jsonl, schema_guard_mod
):
    """fiscal_policy train 只有 1 条 < 50，必须 blocked 且不造数据。"""
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(mini_jsonl)
    result = taskgen_mod.build_tasks(
        events, schema, quota_total=2, today="20261224", min_per_value=50
    )
    assert result["blocked"] is True
    assert result["tasks"] == []
    assert any("fiscal_policy" in item for item in result["reasons"])


def test_allocation_is_deterministic(taskgen_mod, sampler_mod, tmp_path, schema_guard_mod):
    rows = [
        _rec(
            f"事件{i}",
            "monetary_policy",
            f"2024-01-{(i % 28) + 1:02d}T00:00:00",
            "crypto_l1l2",
            f"e{i}",
        )
        for i in range(120)
    ]
    path = tmp_path / "many.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(path)
    r1 = taskgen_mod.build_tasks(events, schema, quota_total=60, today="20261224", min_per_value=1)
    r2 = taskgen_mod.build_tasks(events, schema, quota_total=60, today="20261224", min_per_value=1)
    assert r1["blocked"] is False
    assert [t["item"]["text"] for t in r1["tasks"]] == [t["item"]["text"] for t in r2["tasks"]]


def test_quota_never_exceeds_pool(taskgen_mod, sampler_mod, tmp_path, schema_guard_mod):
    rows = [
        _rec(
            f"事件{i}",
            "monetary_policy",
            f"2024-01-{(i % 28) + 1:02d}T00:00:00",
            "crypto_l1l2",
            f"e{i}",
        )
        for i in range(80)
    ]
    path = tmp_path / "eighty.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(path)
    result = taskgen_mod.build_tasks(
        events, schema, quota_total=500, today="20261224", min_per_value=1
    )
    assert result["blocked"] is False
    assert len(result["tasks"]) == 80, "池只有 80 时不得虚报 500 条任务"
    assert result["shortfall"] == 420


def test_objective_hint_uses_ratio_unit(taskgen_mod, sampler_mod, mini_jsonl, schema_guard_mod):
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(mini_jsonl)
    result = taskgen_mod.build_tasks(
        events, schema, quota_total=2, today="20261224", min_per_value=1
    )
    hint = result["tasks"][0]["item"]["objective_hint"]
    assert hint["unit"] == "ratio"
    assert "forward_return_24h" in hint


# ---------------------------------------------------------------- T4：p_mag / 分层 / frame


def _p_mag_file(tmp_path, mapping):
    path = tmp_path / "pmag.jsonl"
    path.write_text(
        "\n".join(
            json.dumps({"event_id": key, "p_mag_oof": value, "label": 1})
            for key, value in mapping.items()
        ),
        encoding="utf-8",
    )
    return path


def test_aggregate_joins_p_mag_by_event_id(sampler_mod, mini_jsonl, tmp_path):
    """T4：p_mag 按 event_id 事件级 join；join 不上必须 None（不填 0）。"""
    pmag = _p_mag_file(tmp_path, {"e1": 0.9, "e3": 0.1})
    events = sampler_mod.aggregate(mini_jsonl, p_mag_path=pmag)
    a = next(e for e in events if e.title == "A事件")
    b = next(e for e in events if e.title == "B事件")
    assert a.p_mag_oof == 0.9
    assert b.p_mag_oof is None


def test_strata_allocation_hits_requested_counts(
    taskgen_mod, sampler_mod, tmp_path, schema_guard_mod
):
    """T4：strata={"hit":30,"rest":20} 必须精确产出 30/20，并在 context 留下分层与 p_mag。"""
    rows = [
        _rec(
            f"分层事件{i}",
            "monetary_policy",
            f"2024-01-{(i % 28) + 1:02d}T00:00:00",
            "crypto_l1l2",
            f"s{i}",
        )
        for i in range(120)
    ]
    path = tmp_path / "strata.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    pmag = _p_mag_file(tmp_path, {f"s{i}": (0.9 if i % 2 == 0 else 0.1) for i in range(120)})
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(path, p_mag_path=pmag)
    result = taskgen_mod.build_tasks(
        events,
        schema,
        today="20261224",
        min_per_value=1,
        strata={"hit": 30, "rest": 20},
        tau_hi=0.5,
    )
    assert result["blocked"] is False
    assert len(result["tasks"]) == 50
    strata = Counter(task["item"]["context"]["strata"] for task in result["tasks"])
    assert strata == {"hit": 30, "rest": 20}
    assert all("p_mag_oof" in task["item"]["context"] for task in result["tasks"])


def test_strata_ratio_out_of_range_is_reported(
    taskgen_mod, sampler_mod, tmp_path, schema_guard_mod
):
    """AC-8：命中子集占比必须 ∈[0.55,0.65]，越界要显式报出（不静默）。"""
    rows = [
        _rec(
            f"比例事件{i}",
            "monetary_policy",
            f"2024-01-{(i % 28) + 1:02d}T00:00:00",
            "crypto_l1l2",
            f"r{i}",
        )
        for i in range(80)
    ]
    path = tmp_path / "ratio.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    pmag = _p_mag_file(tmp_path, {f"r{i}": (0.9 if i % 2 == 0 else 0.1) for i in range(80)})
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(path, p_mag_path=pmag)
    result = taskgen_mod.build_tasks(
        events,
        schema,
        today="20261224",
        min_per_value=1,
        strata={"hit": 10, "rest": 40},
        tau_hi=0.5,
    )
    assert result["blocked"] is False
    assert any(reason.startswith("hit_ratio_out_of_range") for reason in result["reasons"])


def test_strata_shortfall_does_not_fabricate(taskgen_mod, sampler_mod, tmp_path, schema_guard_mod):
    """命中池不足时只能短交，不许拿 rest 顶替或补假任务。"""
    rows = [
        _rec(
            f"短交事件{i}",
            "monetary_policy",
            f"2024-01-{(i % 28) + 1:02d}T00:00:00",
            "crypto_l1l2",
            f"t{i}",
        )
        for i in range(40)
    ]
    path = tmp_path / "short.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    pmag = _p_mag_file(tmp_path, {f"t{i}": 0.1 for i in range(40)})
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(path, p_mag_path=pmag)
    result = taskgen_mod.build_tasks(
        events,
        schema,
        today="20261224",
        min_per_value=1,
        strata={"hit": 20, "rest": 10},
        tau_hi=0.5,
    )
    assert result["blocked"] is False
    assert len(result["tasks"]) == 10
    assert any(reason.startswith("stratum_hit_shortfall") for reason in result["reasons"])


def test_frame_id_injected_into_context(taskgen_mod, sampler_mod, mini_jsonl, schema_guard_mod):
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(mini_jsonl)
    result = taskgen_mod.build_tasks(
        events,
        schema,
        quota_total=2,
        today="20261224",
        min_per_value=1,
        frames={"e1": "BTC@2026-12-10", "e2": "SPY@2026-12-10", "e3": "XAU@2026-12-10"},
    )
    task = next(t for t in result["tasks"] if t["item"]["item_id"] == "e1")
    assert task["item"]["context"]["frame_id"] == "BTC@2026-12-10"
    other = next(t for t in result["tasks"] if t["item"]["item_id"] != "e1")
    assert "frame_id" in other["item"]["context"]


def test_one_task_three_labels_single_frame_id(
    taskgen_mod, sampler_mod, mini_jsonl, schema_guard_mod
):
    """AC-5：一事件一任务、一任务一个 frame_id；v1.2.0 口径 5 个标签（3 人工 + 2 派生 target）。"""
    schema, _ = schema_guard_mod.load_label_schema()
    assert len(schema["labels"]) == 5
    mapping = {"e1": "BTC@2026-12-10", "e2": "SPY@2026-12-10", "e3": "XAU@2026-12-10"}
    events = sampler_mod.aggregate(mini_jsonl)
    result = taskgen_mod.build_tasks(
        events, schema, quota_total=3, today="20261224", min_per_value=1, frames=mapping
    )
    item_ids = [task["item"]["item_id"] for task in result["tasks"]]
    assert len(item_ids) == len(set(item_ids)), "同一事件不得拆成多个任务"
    for task in result["tasks"]:
        expected = mapping.get(task["item"]["item_id"], "unknown")
        assert task["item"]["context"]["frame_id"] == expected


# ---------------------------------------------------------------- I-05 embargo


def test_embargo_events_never_enter_tasks(taskgen_mod, sampler_mod, tmp_path, schema_guard_mod):
    """boundary 前 48h 内的事件属 embargo：既不进 train 池，也不生成标注任务。"""
    rows = [
        _rec("train事件", "monetary_policy", "2025-06-28T00:00:00", "crypto_l1l2", "e1"),
        _rec("embargo事件", "monetary_policy", "2025-06-30T12:00:00", "crypto_l1l2", "e2"),
        _rec("test事件", "monetary_policy", "2025-07-02T00:00:00", "crypto_l1l2", "e3"),
    ]
    path = tmp_path / "embargo.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(path, p_mag_path=None)
    result = taskgen_mod.build_tasks(events, schema, quota_total=5, min_per_value=1)

    assert result["blocked"] is False
    assert [task["item"]["text"] for task in result["tasks"]] == ["train事件"]


# ---------------------------------------------------------------- I-06 suggestion


def test_tasks_carry_rule_suggestion(taskgen_mod, sampler_mod, tmp_path, schema_guard_mod):
    """预标注建议只作界面提示：由 29 的 event_type_hint（rule 来源）生成，带 by 与 confidence。"""
    rows = [_rec("建议事件", "fiscal_policy", "2024-05-01T00:00:00", "crypto_l1l2", "e1")]
    path = tmp_path / "sug.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(path, p_mag_path=None)
    result = taskgen_mod.build_tasks(events, schema, quota_total=1, min_per_value=1)

    suggestion = result["tasks"][0]["suggestions"]["event_type"]
    assert suggestion["value"] == "fiscal_policy"
    assert suggestion["by"].startswith("rule:")
    assert 0.0 <= float(suggestion["confidence"]) <= 1.0


def test_suggestion_does_not_change_label_source(
    taskgen_mod, sampler_mod, tmp_path, schema_guard_mod
):
    """建议写进任务，但任务本身仍是 pending + blind，不产生任何 record。"""
    rows = [_rec("建议事件2", "monetary_policy", "2024-05-02T00:00:00", "crypto_l1l2", "e1")]
    path = tmp_path / "sug2.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(path, p_mag_path=None)
    task = taskgen_mod.build_tasks(events, schema, quota_total=1, min_per_value=1)["tasks"][0]
    assert task["status"] == "pending"
    assert task["blind"] is True
    assert "label_source" not in task


# ---------------------------------------------------------------- 写入守卫（G1）


def test_gen_guard_skips_when_same_version_exists(cli_mod):
    """G1：同口径任务已存在时 gen 必须幂等跳过（SPEC §8），不得改写成追加。"""
    action, message = cli_mod._write_decision(same_version=1500, other_version=0, force=False)
    assert action == "skip"
    assert "1500" in message


def test_gen_guard_writes_when_only_other_version_exists(cli_mod):
    """G1：库里只有旧口径任务时必须允许写入新口径，并提示旧任务已隔离。"""
    action, message = cli_mod._write_decision(same_version=0, other_version=1500, force=False)
    assert action == "write"
    assert "隔离" in message


def test_gen_guard_refuses_mixed_append_without_force(cli_mod):
    """G1：同口径已存在 + 另有旧口径时，默认跳过，避免重复追加。"""
    action, message = cli_mod._write_decision(same_version=1500, other_version=1500, force=False)
    assert action == "skip"
    assert "隔离" in message


def test_gen_guard_force_appends(cli_mod):
    action, _ = cli_mod._write_decision(same_version=1500, other_version=0, force=True)
    assert action == "write"


# ---------------------------------------------------------------- 增量生成（持续 loop）


def _events_file(tmp_path, count):
    rows = [
        _rec(f"事件{i}", "monetary_policy", "2024-01-01T00:00:00", "crypto_l1l2", f"e{i}")
        for i in range(count)
    ]
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return path


def test_incremental_skips_existing_items(taskgen_mod, sampler_mod, tmp_path, schema_guard_mod):
    """事件级去重：库里已有的 item_id 不得再建任务（tasks 无唯一约束，靠调用方传入）。"""
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(_events_file(tmp_path, 3))

    result = taskgen_mod.build_tasks(
        events,
        schema,
        quota_total=10,
        today="20261226",
        min_per_value=1,
        skip_item_ids={"e0", "e1"},
    )
    assert result["blocked"] is False
    assert [task["item"]["item_id"] for task in result["tasks"]] == ["e2"]
    assert result["skipped_existing"] == 2


def test_incremental_empty_is_not_blocked(taskgen_mod, sampler_mod, tmp_path, schema_guard_mod):
    """全部事件都已建任务属正常空跑：不造任务，但也不能判门禁失败。"""
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(_events_file(tmp_path, 1))

    result = taskgen_mod.build_tasks(
        events, schema, quota_total=10, today="20261226", min_per_value=1, skip_item_ids={"e0"}
    )
    assert result["blocked"] is False
    assert result["tasks"] == []
    assert result["skipped_existing"] == 1


def test_incremental_task_index_start_continues_numbering(
    taskgen_mod, sampler_mod, tmp_path, schema_guard_mod
):
    """同日二次增量必须续号，否则 task_id 与已有任务撞主键而整批丢失。"""
    schema, _ = schema_guard_mod.load_label_schema()
    events = sampler_mod.aggregate(_events_file(tmp_path, 2))

    result = taskgen_mod.build_tasks(
        events, schema, quota_total=2, today="20261226", min_per_value=1, task_index_start=7
    )
    assert [task["task_id"] for task in result["tasks"]] == [
        "T-20261226-000007",
        "T-20261226-000008",
    ]
