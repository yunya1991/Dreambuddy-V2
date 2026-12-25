"""千问预标入库（一条一条过契约）：批导入与「标一条回填一条」必须同一套口径。

为什么单独成模块：预标入库有两处调用方——
① `annotate.py import-llm` 批量导入历史 jsonl；② `calibrate.py label --import-db`
在网页千问每产出一条就立刻回填，人工裁决队列才能实时看到。
两处各写一份必然漂移（direction 过滤、扩展枚举注册、confidence 归一），所以只留一份。

预标口径（不变）：`label_source=llm_coldstart` 不进 gold、不进 α；契约 v1.2.0 起
direction 是派生标签，机器只把「允许人工出现」的标签写进 labels，完整三标签放 provenance 供展示。
"""

from __future__ import annotations

from typing import Any


def import_item(
    store: Any,
    guard: Any,
    enum_reg: Any,
    schema: dict[str, Any],
    item: dict[str, Any],
    *,
    annotator: str = "LLM",
    today: str = "20261225",
    extensions: str | None = None,
    source_file: str = "",
) -> tuple[str | None, str | None]:
    """把一条千问结果落成预标记录。返回 (record_id, skip_reason)，二者恰有一个非空。"""
    task_id = str(item.get("task_id") or "")
    labels_all = item.get("labels") or {}
    human = guard.human_label_names(schema)
    labels = {key: value for key, value in labels_all.items() if key in human}
    # 千问自建分类 → 自动注册进扩展枚举（pending_review），**不降级**为 unknown
    et_values = next(
        (set(label["values"]) for label in schema["labels"] if label["name"] == "event_type"),
        set(),
    )
    event_type = labels.get("event_type")
    if event_type and event_type not in et_values:
        enum_reg.ensure_types(
            [event_type],
            schema_id=schema["schema_id"],
            task_id=task_id,
            path=extensions,
        )
    rationale_all = dict(item.get("rationale") or {})
    rationale = {key: value for key, value in rationale_all.items() if key in human}
    errors = guard.validate_labels(
        schema, labels, {"event_type": enum_reg.usable_values(extensions)}
    )
    errors += guard.validate_rationale(schema, labels, rationale)
    if errors:
        return None, f"{task_id}: {errors}"

    raw_confidence = item.get("confidence")
    if isinstance(raw_confidence, dict):
        values = [
            float(value) for value in raw_confidence.values() if isinstance(value, (int, float))
        ]
        confidence = sum(values) / len(values) if values else 0.6
    else:
        try:
            confidence = float(raw_confidence)
        except (TypeError, ValueError):
            confidence = 0.6

    try:
        record = store.submit_record(
            today,
            {
                "task_id": task_id,
                "annotator": annotator,
                "labels": labels,
                "rationale": rationale,
                "confidence": max(0.0, min(1.0, confidence)),
                "elapsed_ms": 0,
                "label_source": "llm_coldstart",
                "provenance": {
                    "category": item.get("category"),
                    "impact": item.get("impact"),
                    "reasoning": item.get("reasoning"),
                    "claims": item.get("claims"),
                    "claims_verdict": item.get("claims_verdict"),
                    "event_type_novel": item.get("event_type_novel"),
                    "labels_all": labels_all,
                    "rationale_all": rationale_all,
                    "source_file": source_file,
                },
            },
            expected_schema=(schema["schema_id"], schema["schema_version"]),
        )
    except Exception as exc:  # noqa: BLE001 — 单条失败不影响其余（重复、任务不存在等）
        return None, f"{task_id}: {type(exc).__name__}: {exc}"
    return str(record["record_id"]), None
