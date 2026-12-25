"""LLM 预标注器验收用例（不加载真实模型，用 FakeClient）。"""

from __future__ import annotations

import json

GOOD = {
    "category": "macro_policy",
    "event_type": "monetary_policy",
    "direction": "positive",
    "importance": 4,
    "rationale": {
        "category": "央行货币政策",
        "event_type": "主体美联储，工具利率",
        "direction": "降息改善流动性预期",
        "importance": "多资产类显著",
    },
    "confidence": {"category": 0.9, "event_type": 0.9, "direction": 0.7, "importance": 0.6},
}


def _make_client(llm_labeler_mod, text=None, exc=None):
    payload = text if text is not None else json.dumps(GOOD, ensure_ascii=False)

    def _client(system, user):
        if exc is not None:
            raise exc
        return payload

    return _client


def test_parse_plain_json(llm_labeler_mod):
    parsed = llm_labeler_mod.parse_label_json(json.dumps(GOOD, ensure_ascii=False))

    assert parsed["ok"] is True
    assert parsed["labels"]["importance"] == "4"  # 数字转字符串，对齐契约
    assert parsed["confidence"]["event_type"] == 0.9


def test_parse_with_markdown_fence(llm_labeler_mod):
    raw = "```json\n" + json.dumps(GOOD, ensure_ascii=False) + "\n```"
    assert llm_labeler_mod.parse_label_json(raw)["ok"] is True


def test_parse_with_leading_prose(llm_labeler_mod):
    raw = "好的，标注结果如下：\n" + json.dumps(GOOD, ensure_ascii=False) + "\n以上。"
    assert llm_labeler_mod.parse_label_json(raw)["ok"] is True


def test_parse_rejects_illegal_value(llm_labeler_mod):
    """direction/importance 仍严格；event_type 允许自行分类（见 test_claims.py）。"""
    bad = {**GOOD, "direction": "maybe"}
    parsed = llm_labeler_mod.parse_label_json(json.dumps(bad, ensure_ascii=False))

    assert parsed["ok"] is False
    assert "非法" in parsed["reason"]


def test_parse_accepts_novel_event_type(llm_labeler_mod):
    raw = {**GOOD, "event_type": "rate_decision"}
    parsed = llm_labeler_mod.parse_label_json(json.dumps(raw, ensure_ascii=False))

    assert parsed["ok"] is True
    assert parsed["event_type_novel"] is True


def test_parse_rejects_missing_label(llm_labeler_mod):
    bad = {key: value for key, value in GOOD.items() if key != "direction"}
    parsed = llm_labeler_mod.parse_label_json(json.dumps(bad, ensure_ascii=False))

    assert parsed["ok"] is False
    assert "direction" in parsed["reason"]


def test_parse_truncates_long_rationale(llm_labeler_mod):
    long_text = "很" * 300
    payload = {
        **GOOD,
        "rationale": {"event_type": long_text, "direction": long_text, "importance": long_text},
    }
    parsed = llm_labeler_mod.parse_label_json(json.dumps(payload, ensure_ascii=False))

    assert all(len(value) <= 120 for value in parsed["rationale"].values())


def test_parse_empty_output(llm_labeler_mod):
    assert llm_labeler_mod.parse_label_json("   ")["ok"] is False


def test_prompt_has_no_leak(llm_labeler_mod):
    prompt = llm_labeler_mod.build_user_prompt(
        "美联储降息 50 个基点",
        {"as_of": "2024-05-01T00:00:00", "event_type_hint": "monetary_policy", "p_mag_oof": 0.3},
    )

    assert "event_type_hint" not in prompt
    assert "p_mag_oof" not in prompt
    assert "0.3" not in prompt
    assert "2024-05-01" in prompt


def test_label_one_swallows_client_exception(llm_labeler_mod):
    client = _make_client(llm_labeler_mod, exc=RuntimeError("model crashed"))
    parsed = llm_labeler_mod.label_one(client, "美联储降息")

    assert parsed["ok"] is False
    assert "调用异常" in parsed["reason"]


def test_label_many_counts_ok_and_fail(llm_labeler_mod):
    good = _make_client(llm_labeler_mod)
    rows = [
        {"task_id": "CAL-0001", "text": "美联储降息"},
        {"task_id": "CAL-0002", "text": "财政部发布预算"},
    ]
    result = llm_labeler_mod.label_many(good, rows)

    assert result["n_ok"] == 2 and result["n_fail"] == 0
    assert all(row["label_source"] == "llm_coldstart" for row in result["rows"])
    # category 是归档维度，必须提到顶层；混进 labels 会被契约判「未定义的标签」整条作废
    first = result["rows"][0]
    assert "category" not in first["labels"]
    assert first["category"] == "macro_policy"


def test_label_many_records_failure_without_aborting(llm_labeler_mod):
    bad = _make_client(llm_labeler_mod, text="无法判断")
    rows = [{"task_id": "CAL-0001", "text": "x"}, {"task_id": "CAL-0002", "text": "y"}]
    result = llm_labeler_mod.label_many(bad, rows)

    assert result["n_ok"] == 0 and result["n_fail"] == 2
    assert len(result["failures"]) == 2


def test_label_many_breaks_on_duplicate_answer(llm_labeler_mod):
    """串写熔断：两条不同事件拿到字字相同的推理链，说明第二题实际回答了上一题。"""
    payload = json.dumps(
        {**GOOD, "reasoning": "美联储降息 → 实际利率下行 → 风险资产估值抬升 → 1-3 日"},
        ensure_ascii=False,
    )
    client = lambda system, user: payload  # noqa: E731 — 模拟网页千问重复吐同一答案
    rows = [{"task_id": "T-1", "text": "美联储降息"}, {"task_id": "T-2", "text": "财政部发债"}]

    result = llm_labeler_mod.label_many(client, rows)

    assert result["n_ok"] == 1 and result["n_fail"] == 1
    assert "duplicate_answer" in result["failures"][0]["reason"]
    assert [row["task_id"] for row in result["rows"]] == ["T-1"], "重复答案不得落盘/回填"


def test_label_many_allows_same_labels_with_different_reasoning(llm_labeler_mod):
    """同标签不同推理是真答案：不能因为标签相同就误杀。"""

    def _client(system, user):
        subject = "财政部" if "事件标题：财政部发债" in user else "美联储"
        return json.dumps(
            {
                **GOOD,
                "reasoning": f"{subject}出手 → 流动性预期变化 → 风险资产重定价 → 1-3 日",
            },
            ensure_ascii=False,
        )

    rows = [{"task_id": "T-1", "text": "美联储降息"}, {"task_id": "T-2", "text": "财政部发债"}]
    result = llm_labeler_mod.label_many(_client, rows)

    assert result["n_ok"] == 2 and result["n_fail"] == 0


def test_label_one_retries_with_correction_hint(llm_labeler_mod):
    """首次回自然语言、重试时带纠错提示才回 JSON —— 网页千问的主要失败模式。"""
    calls: list[str] = []

    def _client(system, user):
        calls.append(user)
        if len(calls) == 1:
            return "我觉得这条新闻影响不大"
        return json.dumps(GOOD, ensure_ascii=False)

    parsed = llm_labeler_mod.label_one(_client, "美联储降息")

    assert len(calls) == 2
    assert "上次输出无法使用" in calls[1]
    assert "category" in calls[1]
    assert parsed["ok"] is True
    assert parsed["labels"]["category"] == "macro_policy"
