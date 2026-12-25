"""65 标注系统 · 质量门禁（四条）与 gold 集筛选。

四条门禁（SPEC §9）：
- G-alpha：Krippendorff's α ≥ min_alpha（单标注者时 not_applicable，不阻塞；
  v1.2.0 起只对"允许人工来源"的标签生效，direction 等派生标签报 α 但不作门禁）
- G-agree：金标与数据自带弱标签一致率 ≥ min_agreement_vs_auto（仅对可比标签生效）
- G-quota：标签级 ≥ min_samples_per_label 且 取值级 ≥ min_samples_per_value
- G-leak：进入 gold 的任务必须全部来自 train 池（context.split == "train"）

跨资产三条（SPEC-65-跨资产 §6，P1）：
- G-target-coverage：target 覆盖率 ≥ 0.98（阻断；无 gold 时不可判）
- G-target-lift：P1–P2 只 report（status=report，pass 恒 True，不阻断）
- G-target-leak：任务输入/prompt 含 `target_` 即 FAIL（防盲态泄漏）

gold 准入（C10）：只收 human_double / human_single / arbitrated；
llm_coldstart / rule / market_outcome 一律排除；未仲裁的分歧一律排除。
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

GOLD_SOURCES = {"human_double", "human_single", "arbitrated"}

#: 跨资产监督目标标签（SPEC-65-跨资产 §3.4）。派生自市场结果，人工不得写入。
TARGET_LABELS = ("target_risk_on_24h", "target_macro_24h")
#: P1 覆盖率阈值（SPEC §6）；缺失即不发布 gold。
TARGET_COVERAGE_MIN = 0.98
#: P1–P2 的 lift 参照底线（跨资产 LLM 实测 +0.034）；P3 实测后才回填硬阈值。
TARGET_LIFT_BASELINE = 0.034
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


def _gate_alpha_labels(schema: dict[str, Any]) -> set[str]:
    """α 门禁只覆盖允许人工来源的标签。

    v1.2.0 起 direction/target_* 由市场结果派生（label_source_allowed 无人工资格），
    无人工双标可比，故继续在 manifest 报 α 但不参与门禁判定。
    """
    return {
        label["name"]
        for label in schema["labels"]
        if GOLD_SOURCES & set(label.get("label_source_allowed") or GOLD_SOURCES)
    }


def _check_alpha(schema: dict[str, Any], alpha_summary: dict[str, Any] | None) -> dict[str, Any]:
    """G-alpha：门禁只看 α（阈值来自 64 契约 min_alpha，v1.1.0 = 0.67）。

    κ 即使更低也不影响本门禁结论，仅在 manifest 作参考值输出（I-03）。
    v1.2.0：方向类派生标签退出门禁，避免"没有人工双标却拉低 α"。
    """
    threshold = float(schema["quality_gate"]["min_alpha"])
    scoped = _gate_alpha_labels(schema)
    per_label = (alpha_summary or {}).get("per_label") or {}
    values = {name: float(v) for name, v in per_label.items() if name in scoped and v is not None}
    if not values:
        return {
            "name": "G-alpha",
            "applicable": False,
            "pass": True,
            "detail": f"可门禁标签 α 不可算（{sorted(scoped)}），已标注为 degraded",
            "threshold": threshold,
            "value": None,
        }
    value = sum(values.values()) / len(values)
    return {
        "name": "G-alpha",
        "applicable": True,
        "pass": value >= threshold,
        "detail": f"overall α={value:.3f}（门禁标签 {sorted(values)}）",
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

    # 配额只考核人工/仲裁可写的标签：direction / target_* 由市场结果派生（无人工双标），
    # 它们的质量由 G-target-coverage 与 manifest 的 α 记录兜底，不能拿"没有人工记录"判失败。
    counted = _gate_alpha_labels(schema)
    per_label: Counter = Counter()
    per_value: dict[str, Counter] = {}
    for item in gold:
        for label, value in item["labels"].items():
            if label not in counted:
                continue
            per_label[label] += 1
            per_value.setdefault(label, Counter())[str(value)] += 1

    # 关键：必须校验 schema 里所有 mandatory 标签，而不是只校验 gold 中出现过的标签。
    # 否则空数据集或漏标某标签时会"假通过"（0 条也能 PASS）。
    mandatory_labels = [
        label["name"]
        for label in schema["labels"]
        if label.get("mandatory") and label["name"] in counted
    ]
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


def _targets_of(item: dict[str, Any], task: dict[str, Any]) -> dict[str, Any]:
    """取 target 值：优先 gold 行（P2 导出形态），回退 task.item.target（P1 约定存放位）。"""
    from_gold = {label: item[label] for label in TARGET_LABELS if label in item}
    if from_gold:
        return from_gold
    return (task.get("item") or {}).get("target") or {}


def _check_target_coverage(
    store,
    schema: dict[str, Any],
    gold: list[dict[str, Any]],
    targets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """G-target-coverage：派生覆盖率 ≥ 0.98（SPEC-65-跨资产 §6）。

    优先用调用方传入的派生结果（export 会先派生再判门禁，避免「判完再算」两处分叉）；
    未传时回退 gold 行或 task.item.target（P1 约定存放位）。
    未声明 target_* 的口径（v1.1.0 及更早）不设该门禁；gold 为空时不可判（applicable=False），
    但绝不静默 PASS 真实数据。
    """
    declared = [label for label in schema["labels"] if label["name"] in TARGET_LABELS]
    if not declared:
        return {
            "name": "G-target-coverage",
            "applicable": False,
            "pass": True,
            "detail": "本口径未声明 target_* 标签（v1.1.0 及更早），不设覆盖率门禁",
            "threshold": TARGET_COVERAGE_MIN,
            "value": None,
        }
    if not gold:
        return {
            "name": "G-target-coverage",
            "applicable": False,
            "pass": True,
            "detail": "无 gold 记录，覆盖率不可判（需先开标；P2 导出 target 后再判）",
            "threshold": TARGET_COVERAGE_MIN,
            "value": None,
        }
    derived = (targets or {}).get("items") or {}
    covered = 0
    missing: list[str] = []
    for item in gold:
        if derived:
            values = {
                label: (derived.get(item["task_id"]) or {}).get(label) for label in TARGET_LABELS
            }
        else:
            task = store.get_task(item["task_id"]) or {}
            values = _targets_of(item, task)
        if all(values.get(label) is not None for label in TARGET_LABELS):
            covered += 1
        else:
            missing.append(item["task_id"])
    rate = covered / len(gold)
    return {
        "name": "G-target-coverage",
        "applicable": True,
        "pass": rate >= TARGET_COVERAGE_MIN,
        # 不输出 task_id：/api/quality 是只读投影，不得泄漏具体任务标识
        "detail": (
            f"target 覆盖率 {covered}/{len(gold)}={rate:.3f}（需 ≥{TARGET_COVERAGE_MIN}）；"
            f"缺失 {len(missing)} 条（不进训练集）"
        ),
        "threshold": TARGET_COVERAGE_MIN,
        "value": rate,
    }


def _check_target_lift() -> dict[str, Any]:
    """G-target-lift：P1–P2 只出 report，不阻断（阈值未回填前禁止当作已达标）。"""
    return {
        "name": "G-target-lift",
        "applicable": True,
        "pass": True,
        "status": "report",
        "detail": (
            f"未启用硬阈值（仅 report；参照底线 lift≥+{TARGET_LIFT_BASELINE} 来自跨资产 LLM 实测，"
            "P3 学生模型实测后回填才升级为阻断）"
        ),
        "threshold": None,
        "value": None,
        "baseline_lift": TARGET_LIFT_BASELINE,
    }


def _check_target_leak(store) -> dict[str, Any]:
    """G-target-leak：进 prompt/响应的字段（text + context 白名单）不得出现 target_。

    只看会进 prompt 的字段：task.item.target 是派生结果的存放位（P2 导出读取），
    不在 prompt 里，不算泄漏；一旦写进 context/text 即为泄漏。
    """
    offenders: list[str] = []
    for task in store.list_tasks(limit=100000):
        item = task.get("item") or {}
        reachable = json.dumps(
            {"text": item.get("text"), "context": item.get("context") or {}}, ensure_ascii=False
        )
        if "target_" in reachable:
            offenders.append(task["task_id"])
    return {
        "name": "G-target-leak",
        "applicable": True,
        "pass": not offenders,
        "detail": (
            "任务输入未出现 target_（盲态干净）"
            if not offenders
            else f"{len(offenders)} 条任务输入含 target_ 字段：{offenders[:5]}"
        ),
        "threshold": "任务输入/prompt 不含 target_",
        "value": len(offenders),
    }


def evaluate(
    store,
    schema: dict[str, Any],
    alpha_summary: dict[str, Any] | None = None,
    targets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行全部门禁（7 条），返回 {pass, checks, gold_count, skipped, alpha, degraded}。

    ``targets``：`core/export.py::derive_targets` 的结果。导出链路先派生再判门禁，
    保证 gold 里的 target 与 G-target-coverage 用的是同一份数值（不重算两次）。
    """
    gold, skipped = gold_records(store, schema_version=schema.get("schema_version"))
    checks = [
        _check_alpha(schema, alpha_summary),
        _check_agree(store, schema, gold),
        _check_quota(schema, gold),
        _check_leak(store, gold),
        _check_target_coverage(store, schema, gold, targets),
        _check_target_lift(),
        _check_target_leak(store),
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
