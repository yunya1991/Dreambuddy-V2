"""65 标注系统 · 标注一致性（Krippendorff's α，nominal）。

为什么是 α 而不是 Cohen's κ（REVIEW P0-1）：
- 支持任意数量的标注者（κ 只支持 2 人）；
- 支持 missing（某标注者未标某些题）；
- 支持同一人重标（不区分身份），这是单人标注场景下唯一可用的一致性度量。

α = 1 - D_o / D_e
- D_o：观测到的不一致（按 unit 内对偶计算）
- D_e：按边际分布期望的不一致
- 无对偶（每个 unit 只有 1 个标注）时不可算，返回 None——不能把"没数据"当成"完全一致"。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable


def alpha_nominal(units: dict[str, list[Any]]) -> float | None:
    """计算名义型 Krippendorff's α。units: {unit_id: [标注值, ...]}，None 视为 missing。"""
    total_values = 0
    observed_disagreement = 0.0
    marginal: Counter = Counter()

    for values in units.values():
        present = [value for value in values if value is not None]
        m = len(present)
        if m < 2:
            # 单个标注不构成对偶，既不贡献 D_o 也不贡献边际
            continue
        counts = Counter(present)
        squared = sum(count * count for count in counts.values())
        observed_disagreement += (m * m - squared) / (m - 1)
        total_values += m
        marginal.update(present)

    if total_values < 2:
        return None

    d_observed = observed_disagreement / total_values
    squared_marginal = sum(count * count for count in marginal.values())
    d_expected = (total_values * total_values - squared_marginal) / (
        total_values * (total_values - 1)
    )

    if d_expected == 0:
        # 边际退化（所有取值相同）：严格定义下 α 无定义（0/0）。
        # 工程约定：无分歧时记 1.0（如只有一题且两人答案相同），
        # 这是可用性取舍，会在 manifest 的 degraded 字段注明样本量不足。
        return 1.0 if d_observed == 0 else None

    return 1.0 - d_observed / d_expected


def records_by_task(store) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in store.list_all_records():
        grouped.setdefault(record["task_id"], []).append(record)
    return grouped


def summarize(store, label_names: Iterable[str]) -> dict[str, Any]:
    """按标签分别计算 α，并给出可算标签的整体均值。

    只统计有 ≥2 条记录的 task；单标注 task 计入 n_units 但不贡献对偶，
    其对应标签会进入 insufficient（因为 α 不可算）。
    """
    grouped = records_by_task(store)
    labels = list(label_names)

    units: dict[str, dict[str, list[Any]]] = {label: {} for label in labels}
    multi_annotator_units = 0
    for task_id, records in grouped.items():
        if len(records) < 2:
            continue
        multi_annotator_units += 1
        for label in labels:
            units[label][task_id] = [record["labels"].get(label) for record in records]

    per_label: dict[str, float | None] = {}
    insufficient: list[str] = []
    for label in labels:
        value = alpha_nominal(units[label]) if units[label] else None
        per_label[label] = value
        if value is None:
            insufficient.append(label)

    computable = [value for value in per_label.values() if value is not None]
    overall = sum(computable) / len(computable) if computable else None

    return {
        "n_units": len(grouped),
        "n_multi_annotator_units": multi_annotator_units,
        "n_records": sum(len(records) for records in grouped.values()),
        "per_label": per_label,
        "overall": overall,
        "insufficient": insufficient,
    }


def list_disagreements(store) -> list[dict[str, Any]]:
    """列出存在标签分歧的 task，供仲裁台使用。"""
    results: list[dict[str, Any]] = []
    for task_id, records in records_by_task(store).items():
        if len(records) < 2:
            continue
        label_names: set[str] = set()
        for record in records:
            label_names.update(record["labels"].keys())

        conflict_labels: list[str] = []
        detail: dict[str, dict[str, Any]] = {}
        for label in sorted(label_names):
            values = {record["annotator"]: record["labels"].get(label) for record in records}
            present = [value for value in values.values() if value is not None]
            if len(set(map(str, present))) > 1:
                conflict_labels.append(label)
                detail[label] = values

        if conflict_labels:
            results.append(
                {
                    "task_id": task_id,
                    "conflict_labels": conflict_labels,
                    "values": detail,
                    "n_records": len(records),
                    "records": [
                        {
                            "annotator": record["annotator"],
                            "labels": record["labels"],
                            "confidence": record["confidence"],
                            "label_source": record["label_source"],
                        }
                        for record in records
                    ],
                }
            )
    return sorted(results, key=lambda item: item["task_id"])
