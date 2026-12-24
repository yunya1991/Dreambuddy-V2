"""I-05 — 事件级 purge + embargo 切分验收用例（先红后绿）。

口径：事件按最早 ts 归属切分，train 与 test 之间必须留出 embargo 窗口（默认 48h），
覆盖 24h 前瞻收益，避免标签窗口跨切分边界泄漏。窗口内事件既不进 train 也不进 test。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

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


# ---------------------------------------------------------------- I-07 MinHash 近重复


def _row(title, ts, event_id, asset_class="crypto_l1l2"):
    return {
        "title": title,
        "ts": ts,
        "event_type": "macro_data",
        "sub_type": "cpi_up",
        "asset_class": asset_class,
        "event_id": event_id,
    }


def _write(tmp_path, rows, name="near.jsonl"):
    path = tmp_path / name
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8"
    )
    return path


def test_near_duplicate_titles_cluster_into_three_events(sampler_mod, tmp_path):
    """5 条近似标题（两组转载差异 + 一条独立）应聚成 3 个事件。"""
    path = _write(
        tmp_path,
        [
            _row("美联储宣布降息50个基点", "2024-01-01T00:00:00", "e1"),
            _row("美联储宣布降息 50 个基点。", "2024-01-01T01:00:00", "e2"),
            _row("非农就业数据大超预期", "2024-02-01T00:00:00", "e3"),
            _row("非农就业数据大超预期！", "2024-02-01T02:00:00", "e4"),
            _row("比特币现货ETF获批上市", "2024-03-01T00:00:00", "e5"),
        ],
    )
    events = sampler_mod.aggregate(path, p_mag_path=None)

    assert len(events) == 3
    assert [event.title for event in events] == [
        "美联储宣布降息50个基点",
        "非农就业数据大超预期",
        "比特币现货ETF获批上市",
    ]
    assert events[0].sample_count == 2
    assert events[0].event_ids == {"e1", "e2"}


def test_representative_is_earliest_ts(sampler_mod, tmp_path):
    """簇内保留最早一条——即使它首次出现的顺序更靠后。"""
    path = _write(
        tmp_path,
        [
            _row("美联储宣布降息50个基点。", "2024-01-03T00:00:00", "late"),
            _row("美联储宣布降息50个基点", "2024-01-01T00:00:00", "early"),
        ],
    )
    events = sampler_mod.aggregate(path, p_mag_path=None)

    assert len(events) == 1
    assert events[0].ts == "2024-01-01T00:00:00"
    assert events[0].main_event_id == "early"
    assert events[0].sample_count == 2


def test_unrelated_titles_are_not_merged(sampler_mod, tmp_path):
    path = _write(
        tmp_path,
        [
            _row("美联储宣布降息50个基点", "2024-01-01T00:00:00", "e1"),
            _row("SEC 起诉某交易所违反证券法", "2024-01-02T00:00:00", "e2"),
        ],
    )
    assert len(sampler_mod.aggregate(path, p_mag_path=None)) == 2


def test_minhash_signature_is_deterministic(sampler_mod):
    """签名必须与 PYTHONHASHSEED 无关，同一标题两次计算结果完全一致。"""
    shingles = sampler_mod.title_shingles("美联储宣布降息50个基点")
    first = sampler_mod.minhash_signature(shingles)
    second = sampler_mod.minhash_signature(sampler_mod.title_shingles("美联储宣布降息50个基点"))

    assert first == second
    assert len(first) == sampler_mod.MINHASH_PERMUTATIONS
    assert sampler_mod.jaccard_estimate(first, second) == 1.0


def test_chinese_shingles_are_two_grams(sampler_mod):
    """中文标题不能按空格分词，必须是字符 2-gram。"""
    assert sampler_mod.title_shingles("美联储") == {"美联", "联储"}


def test_invalid_threshold_rejected(sampler_mod):
    with pytest.raises(ValueError):
        sampler_mod.dedupe_near_duplicates([], threshold=1.5)


def test_merged_event_accumulates_asset_classes(sampler_mod, tmp_path):
    path = _write(
        tmp_path,
        [
            _row("美联储宣布降息50个基点", "2024-01-01T00:00:00", "e1", "crypto_l1l2"),
            _row("美联储宣布降息50个基点。", "2024-01-01T01:00:00", "e2", "us_equity"),
        ],
    )
    events = sampler_mod.aggregate(path, p_mag_path=None)
    assert len(events) == 1
    assert events[0].asset_classes == {"crypto_l1l2", "us_equity"}
