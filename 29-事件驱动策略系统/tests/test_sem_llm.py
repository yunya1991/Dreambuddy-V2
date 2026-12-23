"""sem_llm 单测：输出契约校验与方向映射（不加载模型）。"""

from __future__ import annotations

from event_driven.sem_llm import directions_from_results, parse_output, prompt_hash

BUCKETS = ["crypto_l1l2", "us_index"]


def test_parse_output_accepts_valid_and_strips_code_fence():
    raw = """```json
    {"stance":"hawkish","confidence":0.7,
     "assets":{"crypto_l1l2":{"direction":"down","reason":"加息预期"},
               "us_index":{"direction":"down","reason":"估值受压"}},
     "reason":"偏紧缩"}
    ```"""
    parsed = parse_output(raw, BUCKETS)
    assert parsed is not None
    assert parsed["stance"] == "hawkish"
    assert parsed["assets"]["crypto_l1l2"]["direction"] == "down"


def test_parse_output_rejects_bad_payloads():
    assert parse_output("完全不是 JSON", BUCKETS) is None
    assert (
        parse_output(
            '{"stance":"??","confidence":0.5,"assets":{"crypto_l1l2":{"direction":"up"}}}', BUCKETS
        )
        is None
    )
    assert (
        parse_output(
            '{"stance":"na","confidence":1.4,"assets":{"crypto_l1l2":{"direction":"up"}}}', BUCKETS
        )
        is None
    )
    # bucket 不在清单里 → 清洗后为空 → 判不合规
    assert (
        parse_output(
            '{"stance":"na","confidence":0.5,"assets":{"energy":{"direction":"up"}}}', BUCKETS
        )
        is None
    )
    # 方向枚举越界 → 该 bucket 被丢弃，其余保留
    parsed = parse_output(
        '{"stance":"na","confidence":0.5,"assets":{"crypto_l1l2":{"direction":"sideways"},'
        '"us_index":{"direction":"up"}}}',
        BUCKETS,
    )
    assert parsed is not None and list(parsed["assets"]) == ["us_index"]


def test_directions_from_results_maps_sign_and_abstains():
    results = {
        "e1": {
            "ok": True,
            "confidence": 0.8,
            "assets": {"crypto_l1l2": {"direction": "down"}, "us_index": {"direction": "neutral"}},
        },
        "e2": {"ok": False, "assets": {}},
    }
    direction_of = directions_from_results(results)
    assert direction_of({"event_id": "e1", "bucket": "crypto_l1l2"}) == (-1, 0.8)
    assert direction_of({"event_id": "e1", "bucket": "us_index"}) == (0, 0.0)
    assert direction_of({"event_id": "e2", "bucket": "crypto_l1l2"}) == (0, 0.0)
    assert direction_of({"event_id": "missing", "bucket": "crypto_l1l2"}) == (0, 0.0)


def test_prompt_hash_changes_with_bucket_set():
    assert prompt_hash(BUCKETS) != prompt_hash(["crypto_l1l2"])
