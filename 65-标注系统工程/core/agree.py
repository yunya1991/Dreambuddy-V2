"""65 标注系统 · 标注一致性（Krippendorff's α，nominal / ordinal）。

为什么是 α 而不是只用 Cohen's κ（REVIEW P0-1）：
- 支持任意数量的标注者（κ 只支持 2 人）；
- 支持 missing（某标注者未标某些题）；
- 支持同一人重标（不区分身份），这是单人标注场景下唯一可用的一致性度量。

v0.2 起（I-02 / I-03）：
- 增加 ordinal 度量：1–5 这类有序标签按档位距离加权，不能用 nominal 的"3 vs 4 等同 1 vs 5"；
- 增加 `cohen_kappa`，仅在双标注者场景可算，作为参考值输出（**非门禁项**）；
- α 阈值由 64 契约 min_alpha 决定（v1.1.0 = 0.67），本模块不硬编码阈值。

α = 1 - D_o / D_e，用 coincidence 矩阵（Krippendorff 2011）统一实现：
- o_ck = Σ_u (unit u 内 c、k 共现对数) / (m_u - 1)
- n_c = Σ_k o_ck（等于该取值在全体标注中出现的次数）
- D_o = (1/n) Σ_c Σ_k o_ck · δ²(c,k)
- D_e = (1/(n(n-1))) Σ_c Σ_k n_c n_k · δ²(c,k)
- nominal: δ² = 0(c=k) / 1(c≠k)
- ordinal:  δ²(c,k) = (Σ_{g=c..k} n_g − (n_c+n_k)/2)²，c≤k

无对偶（每个 unit 只有 1 个标注）时不可算，返回 None——不能把"没数据"当成"完全一致"。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Callable, Iterable

# 一致性与 κ 都只在"同一题被 ≥2 人标过"时才有意义


#: 参与 α/κ 的来源白名单：只有人工标注才构成「独立标注者」。
#: llm_coldstart（机器预标）、rule、market_outcome 一律排除，否则同源偏差会让 α 虚高。
HUMAN_SOURCES = frozenset({"human_double", "human_single", "arbitrated"})


def _ordered_categories(values: Iterable[Any]) -> list[Any]:
    """给出有序标签的档位顺序。

    优先按数值排序（"1".."5" 与 1..5 都能正确排序），否则按字符串排序。
    只在 ordinal 度量下使用；排序规则必须确定，否则 α 不可复算。
    """
    unique = list({str(value) for value in values})
    try:
        return sorted(unique, key=lambda item: (0, float(item)))
    except ValueError:
        return sorted(unique, key=lambda item: (1, str(item)))


def _coincidence(
    units: dict[str, list[Any]],
) -> tuple[dict[tuple[str, str], float], Counter, float]:
    """构造 coincidence 矩阵，返回 (o, marginals, n)。None 视为 missing。

    取值统一规范化成字符串键：α 只依赖"是否相等"与（ordinal 时）档位顺序，
    字符串化不改变语义，但保证 int 1 与 str "1" 不会算成两个类别。
    """
    o: dict[tuple[str, str], float] = {}
    marginal: Counter = Counter()
    total = 0.0

    for values in units.values():
        present = [str(value) for value in values if value is not None]
        m = len(present)
        if m < 2:
            continue
        total += m
        counts = Counter(present)
        for c, count_c in counts.items():
            o[(c, c)] = o.get((c, c), 0.0) + count_c * (count_c - 1) / (m - 1)
            for k, count_k in counts.items():
                if c == k:
                    continue
                o[(c, k)] = o.get((c, k), 0.0) + count_c * count_k / (m - 1)
        marginal.update(present)

    return o, marginal, total


def _delta_ordinal(marginals: Counter) -> Callable[[str, str], float]:
    categories = _ordered_categories(marginals.keys())
    index = {category: position for position, category in enumerate(categories)}
    # prefix[i] = Σ_{g< i} n_g，便于 O(1) 求区间和
    prefix = [0.0]
    for category in categories:
        prefix.append(prefix[-1] + marginals[category])

    def delta(c: str, k: str) -> float:
        if c == k:
            return 0.0
        left, right = sorted((index[c], index[k]))
        span = prefix[right + 1] - prefix[left]
        return (span - (marginals[c] + marginals[k]) / 2.0) ** 2

    return delta


def _delta(metric: str, marginals: Counter) -> Callable[[str, str], float]:
    if metric == "ordinal":
        return _delta_ordinal(marginals)
    if metric != "nominal":
        raise ValueError(f"未知 metric: {metric}（只支持 nominal / ordinal）")

    def delta(c: str, k: str) -> float:
        return 0.0 if c == k else 1.0

    return delta


def alpha_nominal(units: dict[str, list[Any]], metric: str = "nominal") -> float | None:
    """计算 Krippendorff's α。units: {unit_id: [标注值, ...]}，None 视为 missing。

    参数名保留 `alpha_nominal` 是为了兼容既有调用与测试；`metric="ordinal"` 时按有序距离加权。
    """
    o, marginals, total = _coincidence(units)
    if total < 2:
        return None

    delta = _delta(metric, marginals)
    categories = list(marginals.keys())

    d_observed = sum(value * delta(c, k) for (c, k), value in o.items() if c != k) / total
    d_expected = sum(
        marginals[c] * marginals[k] * delta(c, k) for c in categories for k in categories if c != k
    ) / (total * (total - 1))

    if d_expected == 0:
        # 边际退化（所有取值相同）：严格定义下 α 无定义（0/0）。
        # 工程约定：无分歧时记 1.0（如只有一题且两人答案相同），
        # 这是可用性取舍，会在 manifest 的 degraded 字段注明样本量不足。
        return 1.0 if d_observed == 0 else None

    return 1.0 - d_observed / d_expected


def cohen_kappa(pairs: list[tuple[Any, Any]]) -> float | None:
    """Cohen's κ，仅双标注者配对场景可算；不满足条件或退化时返回 None。

    pairs: [(rater1 值, rater2 值), ...]，None 的对被丢弃。
    κ = (p_o - p_e) / (1 - p_e)。只作参考，不进 G-alpha 门禁。
    """
    usable = [(a, b) for a, b in pairs if a is not None and b is not None]
    if len(usable) < 2:
        return None

    total = len(usable)
    p_observed = sum(1 for a, b in usable if str(a) == str(b)) / total
    marginals_a = Counter(str(a) for a, _ in usable)
    marginals_b = Counter(str(b) for _, b in usable)
    p_expected = sum(
        count / total * marginals_b.get(category, 0) / total
        for category, count in marginals_a.items()
    )

    if p_expected == 1:
        return 1.0 if p_observed == 1 else None
    return (p_observed - p_expected) / (1 - p_expected)


def records_by_task(store, schema_version: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """按 task 分组记录。**默认排除 llm_coldstart/rule/market_outcome**。

    为什么必须排除：α 衡量的是「独立标注者之间」的一致性。把机器预标和人工记录放进
    同一个 task，会把同源偏差伪装成一致性（LLM 与采纳它的人工记录必然高度吻合），
    α 虚高从而放行不该放行的金标。LLM 与人工的一致率另有专门口径（report 子命令）。
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in store.list_all_records(schema_version=schema_version):
        if record.get("label_source") not in HUMAN_SOURCES:
            continue
        grouped.setdefault(record["task_id"], []).append(record)
    return grouped


def summarize(
    store,
    label_names: Iterable[str],
    metric_by_label: dict[str, str] | None = None,
    schema_version: str | None = None,
) -> dict[str, Any]:
    """按标签分别计算 α，并给出可算标签的整体均值。

    只统计有 ≥2 条记录的 task；单标注 task 计入 n_units 但不贡献对偶，
    其对应标签会进入 insufficient（因为 α 不可算）。

    metric_by_label: 标签 → nominal/ordinal，缺省 nominal。由调用方从 64 契约传入，
    本模块不自行猜测口径。

    schema_version: 非空时只用该口径版本任务上的记录（跨版本不混算）。

    κ 只在"全部多标注 task 都恰好 2 条记录且标注员组合唯一"时可算，否则整体 None。
    """
    metrics = dict(metric_by_label or {})
    grouped = records_by_task(store, schema_version=schema_version)
    labels = list(label_names)

    units: dict[str, dict[str, list[Any]]] = {label: {} for label in labels}
    pairs: dict[str, list[tuple[Any, Any]]] = {label: [] for label in labels}
    multi_annotator_units = 0
    pair_units = 0
    annotator_pairs: set[tuple[str, str]] = set()

    for task_id, records in grouped.items():
        if len(records) < 2:
            continue
        multi_annotator_units += 1
        ordered = sorted(records, key=lambda record: record["annotator"])
        for label in labels:
            units[label][task_id] = [record["labels"].get(label) for record in records]
        if len(records) == 2:
            pair_units += 1
            annotator_pairs.add((ordered[0]["annotator"], ordered[1]["annotator"]))
            for label in labels:
                pairs[label].append(
                    (ordered[0]["labels"].get(label), ordered[1]["labels"].get(label))
                )

    per_label: dict[str, float | None] = {}
    insufficient: list[str] = []
    for label in labels:
        metric = metrics.get(label, "nominal")
        value = alpha_nominal(units[label], metric) if units[label] else None
        per_label[label] = value
        if value is None:
            insufficient.append(label)

    computable = [value for value in per_label.values() if value is not None]
    overall = sum(computable) / len(computable) if computable else None

    kappa_available = (
        pair_units > 0 and pair_units == multi_annotator_units and len(annotator_pairs) == 1
    )
    per_label_kappa: dict[str, float | None] = {}
    for label in labels:
        value = cohen_kappa(pairs[label]) if kappa_available else None
        per_label_kappa[label] = value
    kappa_values = [value for value in per_label_kappa.values() if value is not None]
    kappa_overall = sum(kappa_values) / len(kappa_values) if kappa_values else None

    return {
        "n_units": len(grouped),
        "n_multi_annotator_units": multi_annotator_units,
        "n_records": sum(len(records) for records in grouped.values()),
        "per_label": per_label,
        "per_label_metric": {label: metrics.get(label, "nominal") for label in labels},
        "overall": overall,
        "insufficient": insufficient,
        "kappa": {"per_label": per_label_kappa, "overall": kappa_overall},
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
                            "rationale": record.get("rationale", {}),
                            "provenance": record.get("provenance", {}),
                            "confidence": record["confidence"],
                            "label_source": record["label_source"],
                        }
                        for record in records
                    ],
                }
            )
    return sorted(results, key=lambda item: item["task_id"])


def annotator_profiles(store, label_names: Iterable[str]) -> list[dict[str, Any]]:
    """按标注员 × 标签统计「与多数票偏离率」（N6）。

    为什么需要：整体 α 只告诉你「数据集分歧有多大」，不告诉你「谁在哪个标签上系统性
    偏离」。例如某人 importance 永远低一档时 α 只轻微下降，但该标注员的产出应单独复核。

    多数票口径：同一 task 内该标签取值出现次数最多者为多数；并列时属于任一多数取值
    即算一致（不惩罚平票）。**只在确实存在分歧的题上计分**（全员一致题无区分信息）。
    """
    grouped = records_by_task(store)
    labels = list(label_names)
    profiles: dict[str, dict[str, Any]] = {}

    def _empty() -> dict[str, Any]:
        return {
            "annotator": "",
            "n_records": 0,
            "n_multi_records": 0,
            "n_judged": 0,
            "n_off": 0,
            "per_label": {label: {"n": 0, "off": 0} for label in labels},
        }

    for records in grouped.values():
        multi = len(records) >= 2
        for record in records:
            annotator = str(record["annotator"])
            profile = profiles.setdefault(annotator, _empty())
            profile["annotator"] = annotator
            profile["n_records"] += 1
            if not multi:
                continue
            profile["n_multi_records"] += 1

            for label in labels:
                value = record["labels"].get(label)
                if value is None:
                    continue
                votes = [
                    str(other["labels"].get(label))
                    for other in records
                    if other["labels"].get(label) is not None
                ]
                if len(votes) < 2 or len(set(votes)) == 1:
                    continue  # 单票或全员一致：不提供区分信息
                counts = Counter(votes)
                top = max(counts.values())
                winners = {name for name, count in counts.items() if count == top}
                profile["per_label"][label]["n"] += 1
                profile["n_judged"] += 1
                if str(value) not in winners:
                    profile["per_label"][label]["off"] += 1
                    profile["n_off"] += 1

    results: list[dict[str, Any]] = []
    for annotator in sorted(profiles):
        profile = profiles[annotator]
        for label in labels:
            cell = profile["per_label"][label]
            cell["off_rate"] = round(cell["off"] / cell["n"], 4) if cell["n"] else 0.0
        profile["off_rate"] = (
            round(profile["n_off"] / profile["n_judged"], 4) if profile["n_judged"] else 0.0
        )
        results.append(profile)
    return results
