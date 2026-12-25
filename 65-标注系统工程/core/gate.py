"""65 标注系统 · 质量门禁（四条）与 gold 集筛选。

四条门禁（SPEC §9）：
- G-alpha：Krippendorff's α ≥ min_alpha（单标注者时 not_applicable，不阻塞）
- G-agree：金标与数据自带弱标签一致率 ≥ min_agreement_vs_auto（仅对可比标签生效）
- G-quota：标签级 ≥ min_samples_per_label 且 取值级 ≥ min_samples_per_value
- G-leak：进入 gold 的任务必须全部来自 train 池（context.split == "train"）

gold 准入（C10）：只收 human_double / human_single / arbitrated；
llm_coldstart / rule / market_outcome 一律排除；未仲裁的分歧一律排除。
"""

from __future__ import annotations

from collections import Counter
from typing import Any

GOLD_SOURCES = {"human_double", "human_single", "arbitrated"}
# 可用于 G-agree 对照的标签：值必须存在于 task.item.context 中的 *_hint 字段
COMPARABLE_HINTS = {"event_type": "event_type_hint"}

# I-04（C 方案）：长尾判定 = 绝对量 <100 且占该标签总量 <5%。
# 只做标记（写入 manifest degraded），不拦截——四分类口径维持不变，用样本权重与理由质量补偿。
LONG_TAIL_ABS = 100
LONG_TAIL_SHARE = 0.05


def _group_records(store, schema_version: str | None = None) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in store.list_all_records(schema_version=schema_version):
        grouped.setdefault(record["task_id"], []).append(record)
    return grouped


def gold_records(
    store, schema_version: str | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 (gold, skipped)。gold 每条含 task_id / labels / label_source / annotator。

    schema_version 非空时只收该口径版本任务上的记录；旧版本记录记入 skipped，
    原因写明「口径版本不匹配」，禁止静默混入 gold。
    """
    gold: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for task_id, records in sorted(_group_records(store).items()):
        if schema_version is not None:
            task = store.get_task(task_id) or {}
            if task.get("schema_version") != schema_version:
                skipped.append(
                    {
                        "task_id": task_id,
                        "reason": (
                            f"口径版本不匹配（任务 {task.get('schema_version')} ≠ 生效 {schema_version}）"
                        ),
                    }
                )
                continue

        usable = [r for r in records if r["label_source"] in GOLD_SOURCES]
        if not usable:
            skipped.append(
                {
                    "task_id": task_id,
                    "reason": "无合格来源（全部为 llm_coldstart/rule/market_outcome）",
                }
            )
            continue

        arbitrated = [r for r in usable if r["label_source"] == "arbitrated"]
        if arbitrated:
            chosen = arbitrated[-1]
            gold.append(
                {
                    "task_id": task_id,
                    "labels": chosen["labels"],
                    "rationale": chosen.get("rationale", {}),
                    "label_source": "arbitrated",
                    "annotator": chosen["annotator"],
                }
            )
            continue

        signatures = {tuple(sorted(r["labels"].items())) for r in usable}
        if len(signatures) > 1:
            skipped.append({"task_id": task_id, "reason": "存在未仲裁的分歧"})
            continue

        chosen = usable[0]
        gold.append(
            {
                "task_id": task_id,
                "labels": chosen["labels"],
                "rationale": chosen.get("rationale", {}),
                "label_source": chosen["label_source"],
                "annotator": chosen["annotator"],
            }
        )

    return gold, skipped


def _check_alpha(schema: dict[str, Any], alpha_summary: dict[str, Any] | None) -> dict[str, Any]:
    """G-alpha：门禁只看 α（阈值来自 64 契约 min_alpha，v1.1.0 = 0.67）。

    κ 即使更低也不影响本门禁结论，仅在 manifest 作参考值输出（I-03）。
    """
    threshold = float(schema["quality_gate"]["min_alpha"])
    if not alpha_summary or alpha_summary.get("overall") is None:
        return {
            "name": "G-alpha",
            "applicable": False,
            "pass": True,
            "detail": "α 不可算（单标注者或样本不足），已标注为 degraded",
            "threshold": threshold,
            "value": None,
        }
    value = float(alpha_summary["overall"])
    return {
        "name": "G-alpha",
        "applicable": True,
        "pass": value >= threshold,
        "detail": f"overall α={value:.3f}",
        "threshold": threshold,
        "value": value,
    }


def _check_agree(store, schema: dict[str, Any], gold: list[dict[str, Any]]) -> dict[str, Any]:
    threshold = float(schema["quality_gate"]["min_agreement_vs_auto"])
    compared = matched = 0
    for item in gold:
        task = store.get_task(item["task_id"]) or {}
        context = task.get("item", {}).get("context", {})
        for label, hint_key in COMPARABLE_HINTS.items():
            hint = context.get(hint_key)
            value = item["labels"].get(label)
            if hint is None or value is None:
                continue
            compared += 1
            if str(hint) == str(value):
                matched += 1

    if compared == 0:
        return {
            "name": "G-agree",
            "applicable": False,
            "pass": True,
            "detail": "无可比弱标签（direction 等无参照源），not_applicable",
            "threshold": threshold,
            "value": None,
        }
    rate = matched / compared
    return {
        "name": "G-agree",
        "applicable": True,
        "pass": rate >= threshold,
        "detail": f"与弱标签一致率 {matched}/{compared}={rate:.3f}（仅 event_type）",
        "threshold": threshold,
        "value": rate,
    }


def _check_quota(schema: dict[str, Any], gold: list[dict[str, Any]]) -> dict[str, Any]:
    min_label = int(schema["quality_gate"]["min_samples_per_label"])
    min_value = int(schema["quality_gate"]["min_samples_per_value"])

    per_label: Counter = Counter()
    per_value: dict[str, Counter] = {}
    for item in gold:
        for label, value in item["labels"].items():
            per_label[label] += 1
            per_value.setdefault(label, Counter())[str(value)] += 1

    # 关键：必须校验 schema 里所有 mandatory 标签，而不是只校验 gold 中出现过的标签。
    # 否则空数据集或漏标某标签时会"假通过"（0 条也能 PASS）。
    mandatory_labels = [label["name"] for label in schema["labels"] if label.get("mandatory")]
    label_fail = {
        label: per_label.get(label, 0)
        for label in mandatory_labels
        if per_label.get(label, 0) < min_label
    }
    value_fail = {
        f"{label}={value}": count
        for label, counts in per_value.items()
        for value, count in counts.items()
        if count < min_value
    }

    passed = bool(gold) and not label_fail and not value_fail
    if not gold:
        detail = "金标为空：没有任何记录满足 gold 准入条件"
    elif not passed:
        detail = f"标签级不足 {label_fail}；取值级不足 {value_fail}"
    else:
        detail = "两级配额均满足"
    return {
        "name": "G-quota",
        "applicable": True,
        "pass": passed,
        "detail": detail,
        "threshold": {"per_label": min_label, "per_value": min_value},
        "value": {
            "per_label": dict(per_label),
            "per_value": {label: dict(counts) for label, counts in per_value.items()},
        },
    }


def _check_leak(store, gold: list[dict[str, Any]]) -> dict[str, Any]:
    offenders: list[str] = []
    for item in gold:
        task = store.get_task(item["task_id"]) or {}
        split = task.get("item", {}).get("context", {}).get("split")
        if split != "train":
            offenders.append(f"{item['task_id']}:{split}")
    return {
        "name": "G-leak",
        "applicable": True,
        "pass": not offenders,
        "detail": "全部来自 train 池" if not offenders else f"发现非 train 任务 {offenders[:5]}",
        "threshold": "context.split == train",
        "value": len(offenders),
    }


def long_tail_values(schema: dict[str, Any], gold: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """列出长尾取值（绝对量不足且占比过低），供 manifest 的 degraded 标记使用。

    不参与 passed 判定：长尾样本仍可进 gold，只是需要下游按类别加权或优先补样。
    """
    per_label: dict[str, Counter] = {}
    for item in gold:
        for label, value in item["labels"].items():
            per_label.setdefault(label, Counter())[str(value)] += 1

    results: list[dict[str, Any]] = []
    for label in sorted(per_label):
        counts = per_label[label]
        total = sum(counts.values())
        if total <= 0:
            continue
        for value in sorted(counts):
            count = counts[value]
            if count < LONG_TAIL_ABS and count / total < LONG_TAIL_SHARE:
                results.append({"label": label, "value": value, "count": count})
    return results


def evaluate(
    store, schema: dict[str, Any], alpha_summary: dict[str, Any] | None = None
) -> dict[str, Any]:
    """执行四条门禁，返回 {pass, checks, gold_count, skipped, alpha, degraded}。"""
    gold, skipped = gold_records(store, schema_version=schema.get("schema_version"))
    checks = [
        _check_alpha(schema, alpha_summary),
        _check_agree(store, schema, gold),
        _check_quota(schema, gold),
        _check_leak(store, gold),
    ]
    passed = all(check["pass"] for check in checks)

    degraded = None
    if alpha_summary is None or alpha_summary.get("overall") is None:
        sources = {item["label_source"] for item in gold}
        degraded = "single_annotator" if "human_double" not in sources else "alpha_unavailable"

    return {
        "pass": passed,
        "checks": checks,
        "gold": gold,
        "gold_count": len(gold),
        "skipped": skipped,
        "alpha": alpha_summary,
        # κ 只作参考值，不参与 passed 判定（I-03）
        "kappa": (alpha_summary or {}).get("kappa"),
        # I-04：长尾标记只写 manifest，不阻塞门禁
        "long_tail": long_tail_values(schema, gold),
        "degraded": degraded,
    }
