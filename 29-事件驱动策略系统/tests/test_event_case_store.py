"""案例库 schema / 幂等 upsert / 查询测试（event_driven/event_case_store.py）。"""

from __future__ import annotations

from event_driven import event_case_store as store


def _case(**overrides):
    payload = {
        "event_type": "cpi",
        "release_at": "2024-01-11T13:30:00+00:00",
        "bucket": "us_index",
        "actual": 3.4,
        "as_of": "2026-12-07T00:00:00+00:00",
        "features": {"price": 4800.0, "ma200_dev_pct": 0.08},
        "features_as_of": "2024-01-10",
        "price_days": 3000,
    }
    payload.update(overrides)
    return store.new_case(**payload)


def test_case_id_deterministic_and_bucket_sensitive():
    a = store.make_case_id("cpi", "2024-01-11T13:30:00+00:00", "us_index")
    assert a == store.make_case_id("cpi", "2024-01-11T13:30:00+00:00", "us_index")
    assert a != store.make_case_id("cpi", "2024-01-11T13:30:00+00:00", "crypto_l1l2")


def test_new_case_validates_clean():
    case = _case()
    assert store.validate_case(case) == []
    assert case["meta"]["schema_version"] == store.SCHEMA_VERSION
    assert case["available_at"] == case["release_at"]


def test_validate_rejects_future_features():
    case = _case(features_as_of="2024-01-11T14:00:00+00:00")  # 晚于发布时刻
    assert "future_feature" in store.validate_case(case)
    assert store.check_no_future([case]) == [case["case_id"]]


def test_validate_rejects_tampered_case_id():
    case = _case()
    case["case_id"] = "0" * 40
    assert "case_id_mismatch" in store.validate_case(case)


def test_upsert_idempotent_and_never_drops_outcome():
    with_outcome = _case(outcome={"car_20d": -0.02, "label": "down"})
    without = _case()
    merged = store.upsert_cases([with_outcome], [without])
    assert len(merged) == 1
    assert merged[0]["outcome"]["label"] == "down"
    # 重复执行结果一致（幂等）
    again = store.upsert_cases(merged, [without])
    assert again == merged


def test_upsert_replaces_with_newer_outcome():
    old = _case(outcome={"car_20d": -0.02, "label": "down"})
    new = _case(outcome={"car_20d": 0.01, "label": "up"})
    merged = store.upsert_cases([old], [new])
    assert merged[0]["outcome"]["label"] == "up"


def test_query_filters_and_orders():
    cases = [
        _case(),
        _case(release_at="2024-02-13T13:30:00+00:00", features_as_of="2024-02-12"),
        _case(bucket="crypto_l1l2"),
    ]
    merged = store.upsert_cases([], cases)
    cpi_us = store.query_cases(merged, event_type="cpi", bucket="us_index")
    assert len(cpi_us) == 2
    assert cpi_us[0]["release_at"] > cpi_us[1]["release_at"]
    assert len(store.query_cases(merged, limit=1)) == 1
    assert len(store.query_cases(merged, bucket="crypto_l1l2")) == 1


def test_write_load_roundtrip(tmp_path):
    path = tmp_path / "cases.jsonl"
    store.write_cases(path, [_case()])
    loaded = store.load_cases(path)
    assert len(loaded) == 1
    assert store.validate_case(loaded[0]) == []
