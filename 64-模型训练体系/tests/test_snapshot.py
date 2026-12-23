"""S1 数据快照测试（SPEC §6 S1、C7：空样本/无标签一律拒绝，禁止造数据）。"""

from __future__ import annotations

import pytest


def _records():
    return [
        {"as_of": "2026-12-01T00:00:00+08:00", "label": 1, "f1": 0.3},
        {"as_of": "2026-12-02T00:00:00+08:00", "label": 0, "f1": 0.1},
        {"as_of": "2026-12-03T00:00:00+08:00", "label": 1, "f1": 0.7},
    ]


def test_build_snapshot_basic(snapshot_mod):
    snap = snapshot_mod.build_snapshot(_records(), dataset_id="29-events")
    assert snap["sample_count"] == 3
    assert snap["labeled_count"] == 3
    assert snap["snapshot_hash"].startswith("sha256:")
    assert snap["time_range"] == ["2026-11-30T16:00:00+00:00", "2026-12-02T16:00:00+00:00"]
    assert snapshot_mod.is_hash(snap["snapshot_hash"])


def test_empty_records_rejected(snapshot_mod):
    with pytest.raises(ValueError, match="C7"):
        snapshot_mod.build_snapshot([], dataset_id="x")


def test_missing_label_rejected(snapshot_mod):
    rows = [{"as_of": "2026-12-01T00:00:00+08:00", "label": None}]
    with pytest.raises(ValueError, match="C7"):
        snapshot_mod.build_snapshot(rows, dataset_id="x")


def test_missing_timestamp_rejected(snapshot_mod):
    with pytest.raises(ValueError, match="时间字段"):
        snapshot_mod.build_snapshot([{"label": 1}], dataset_id="x")


def test_bad_policy_rejected(snapshot_mod):
    with pytest.raises(ValueError):
        snapshot_mod.build_snapshot(_records(), dataset_id="x", as_of_policy="loose")


def test_strict_rejects_lookahead(snapshot_mod):
    rows = [
        {
            "as_of": "2026-12-01T00:00:00+08:00",
            "available_at": "2026-11-30T00:00:00+08:00",
            "label": 1,
        }
    ]
    with pytest.raises(ValueError, match="strict"):
        snapshot_mod.build_snapshot(rows, dataset_id="x")

    relaxed = snapshot_mod.build_snapshot(rows, dataset_id="x", as_of_policy="relaxed")
    assert relaxed["as_of_policy"] == "relaxed"


def test_hash_is_order_independent(snapshot_mod):
    forward = snapshot_mod.content_hash(_records())
    backward = snapshot_mod.content_hash(list(reversed(_records())))
    assert forward == backward


def test_hash_changes_with_content(snapshot_mod):
    rows = _records()
    before = snapshot_mod.content_hash(rows)
    rows[0]["f1"] = 0.35
    assert snapshot_mod.content_hash(rows) != before


def test_hash_from_rows_roundtrip(snapshot_mod):
    rows = [["as_of", "label"], ["2026-12-01T00:00:00+08:00", 1]]
    digest = snapshot_mod.content_hash_from_rows(rows)
    records = [{"as_of": "2026-12-01T00:00:00+08:00", "label": 1}]
    assert digest == snapshot_mod.content_hash(records)


def test_hash_from_rows_rejects_duplicate_header(snapshot_mod):
    with pytest.raises(ValueError):
        snapshot_mod.content_hash_from_rows([["a", "a"], [1, 2]])


def test_assert_matches_spec_ok(snapshot_mod):
    snap = snapshot_mod.build_snapshot(_records(), dataset_id="29-events")
    spec = {
        "dataset": {
            key: snap[key] for key in ("dataset_id", "snapshot_hash", "sample_count", "time_range")
        }
    }
    snapshot_mod.assert_matches_spec(snap, spec)


@pytest.mark.parametrize("field", ["dataset_id", "snapshot_hash", "sample_count", "time_range"])
def test_assert_matches_spec_detects_drift(snapshot_mod, field):
    snap = snapshot_mod.build_snapshot(_records(), dataset_id="29-events")
    dataset = {
        key: snap[key] for key in ("dataset_id", "snapshot_hash", "sample_count", "time_range")
    }
    dataset[field] = (
        ["changed"]
        if field == "time_range"
        else ("other" if isinstance(dataset[field], str) else 999)
    )
    with pytest.raises(ValueError, match="不匹配"):
        snapshot_mod.assert_matches_spec(snap, {"dataset": dataset})


def test_is_hash_rejects_bad_shape(snapshot_mod):
    assert not snapshot_mod.is_hash("sha256:abc")
    assert not snapshot_mod.is_hash("md5:" + "a" * 64)
    assert not snapshot_mod.is_hash(None)
