"""I-05 — 事件级 purge + embargo 切分验收用例（先红后绿）。

口径：事件按最早 ts 归属切分，train 与 test 之间必须留出 embargo 窗口（默认 48h），
覆盖 24h 前瞻收益，避免标签窗口跨切分边界泄漏。窗口内事件既不进 train 也不进 test。
"""

from __future__ import annotations

from datetime import datetime, timedelta

BOUNDARY = "2025-07-01"
EMBARGO_HOURS = 48


def _event(sampler_mod, title, ts):
    return sampler_mod.Event(
        title=title,
        ts=ts,
        event_type="macro_data",
        sub_type="cpi_up",
    )


def test_split_of_marks_embargo_window(sampler_mod):
    """boundary 前 48h 内的事件必须落 embargo，不能悄悄进 train。"""
    train = _event(sampler_mod, "train", "2025-06-28T00:00:00")
    early_embargo = _event(sampler_mod, "emb1", "2025-06-30T00:00:00")
    late_embargo = _event(sampler_mod, "emb2", "2025-06-30T23:00:00")
    test = _event(sampler_mod, "test", "2025-07-01T00:00:00")

    assert sampler_mod.split_of(train) == "train"
    assert sampler_mod.split_of(early_embargo) == "embargo"
    assert sampler_mod.split_of(late_embargo) == "embargo"
    assert sampler_mod.split_of(test) == "test"


def test_embargo_gap_between_train_and_test_at_least_48h(sampler_mod):
    events = [
        _event(sampler_mod, "train_last", "2025-06-28T22:00:00"),
        _event(sampler_mod, "emb", "2025-06-30T12:00:00"),
        _event(sampler_mod, "test_first", "2025-07-01T00:00:00"),
    ]
    train = sampler_mod.filter_split(events, "train")
    test = sampler_mod.filter_split(events, "test")
    assert [event.title for event in train] == ["train_last"]
    assert [event.title for event in test] == ["test_first"]

    train_max = max(datetime.fromisoformat(event.ts) for event in train)
    test_min = min(datetime.fromisoformat(event.ts) for event in test)
    assert test_min - train_max >= timedelta(hours=EMBARGO_HOURS)


def test_filter_split_embargo_is_not_train_nor_test(sampler_mod):
    events = [_event(sampler_mod, "emb", "2025-06-30T06:00:00")]
    assert sampler_mod.filter_split(events, "train") == []
    assert sampler_mod.filter_split(events, "test") == []
    assert [event.title for event in sampler_mod.filter_split(events, "embargo")] == ["emb"]


def test_unparsable_ts_falls_back_to_date_compare(sampler_mod):
    """ts 非法时降级为日期字符串比较，禁止抛异常导致整批任务生成失败。"""
    broken = _event(sampler_mod, "broken", "not-a-time")
    assert sampler_mod.split_of(broken) in {"train", "test"}


def test_embargo_hours_configurable(sampler_mod):
    event = _event(sampler_mod, "x", "2025-06-28T00:00:00")
    assert sampler_mod.split_of(event, embargo_hours=0) == "train"
    assert sampler_mod.split_of(event, embargo_hours=120) == "embargo"
