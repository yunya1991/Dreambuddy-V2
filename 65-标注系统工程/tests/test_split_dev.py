"""N2 验收用例：四桶切分（train / embargo / dev / test）与 dev-test 隔离。

原则：dev 用于 prompt 调优、test 用于最终评测，二者之间必须再留一个 embargo 窗口，
否则 dev 尾部的 24h 前瞻窗口会与 test 头部重叠（与 train/test 同一泄漏机制）。
"""

from __future__ import annotations

from datetime import datetime, timedelta

BOUNDARY = "2025-07-01"


def _event(sampler_mod, ts, title=None):
    return sampler_mod.Event(
        title=title or f"事件{ts}", ts=ts, event_type="monetary_policy", sub_type="rate_decision"
    )


def _events(sampler_mod):
    rows = []
    for day in ("2025-06-01", "2025-06-10", "2025-06-20", "2025-06-28"):
        rows.append(_event(sampler_mod, f"{day}T00:00:00"))
    rows.append(_event(sampler_mod, "2025-06-30T00:00:00"))  # boundary 前 48h 内 → embargo
    for index in range(20):
        moment = datetime.fromisoformat(f"{BOUNDARY}T00:00:00") + timedelta(days=index)
        rows.append(_event(sampler_mod, moment.isoformat()))
    return rows


def test_split_events_returns_four_buckets(sampler_mod):
    buckets = sampler_mod.split_events(_events(sampler_mod), boundary=BOUNDARY)

    assert set(buckets) == {"train", "embargo", "dev", "test"}
    assert len(buckets["train"]) == 4
    assert len(buckets["dev"]) == 2  # int(20 * 0.10)
    assert buckets["dev"] and buckets["test"]


def test_dev_and_test_are_separated_by_embargo(sampler_mod):
    buckets = sampler_mod.split_events(_events(sampler_mod), boundary=BOUNDARY)

    dev_end = datetime.fromisoformat(buckets["dev"][-1].ts)
    test_start = datetime.fromisoformat(buckets["test"][0].ts)
    assert (test_start - dev_end) >= timedelta(hours=48)


def test_train_and_dev_do_not_overlap(sampler_mod):
    buckets = sampler_mod.split_events(_events(sampler_mod), boundary=BOUNDARY)

    train_end = max(datetime.fromisoformat(event.ts) for event in buckets["train"])
    dev_start = min(datetime.fromisoformat(event.ts) for event in buckets["dev"])
    assert (dev_start - train_end) >= timedelta(hours=48)


def test_events_inside_dev_test_gap_go_to_embargo(sampler_mod):
    buckets = sampler_mod.split_events(_events(sampler_mod), boundary=BOUNDARY)

    held = {event.ts[:10] for event in buckets["embargo"]}
    assert "2025-07-03" in held  # dev[-1]=07-02，+48h 内
    assert "2025-07-04" not in held


def test_dev_ratio_zero_keeps_old_behaviour(sampler_mod):
    buckets = sampler_mod.split_events(_events(sampler_mod), boundary=BOUNDARY, dev_ratio=0.0)

    assert buckets["dev"] == []
    assert len(buckets["test"]) == 20


def test_split_of_still_returns_three_values(sampler_mod):
    event = _event(sampler_mod, "2025-08-01T00:00:00")
    assert sampler_mod.split_of(event, BOUNDARY) == "test"
    assert sampler_mod.split_of(_event(sampler_mod, "2025-06-30T00:00:00"), BOUNDARY) == "embargo"
    assert sampler_mod.split_of(_event(sampler_mod, "2025-06-01T00:00:00"), BOUNDARY) == "train"
