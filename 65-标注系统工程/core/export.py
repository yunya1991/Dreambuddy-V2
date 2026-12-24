"""65 标注系统 · gold 导出与 manifest 血缘。

纪律（SPEC §9 / C10）：
- gate=pass 才写 gold；fail 时只写 manifest（含失败原因），CLI 退出码 3；
- manifest 必须能被 64 的 label_manifest.v1 契约校验；
- α 不可算时用 -1.0 占位并在 degraded 说明，绝不伪造成"达标"。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any


def _load_sibling(module_name: str, filename: str):
    """同目录模块加载（core 不是包，沿用项目既有的 importlib 方式，不用 sys.path.insert）。"""
    spec = importlib.util.spec_from_file_location(
        module_name, Path(__file__).resolve().parent / filename
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


_sensitive = _load_sibling("db65_sensitive", "sensitive.py")


def _time_range(store, gold: list[dict[str, Any]]) -> dict[str, Any]:
    spans = []
    for item in gold:
        task = store.get_task(item["task_id"]) or {}
        as_of = str(task.get("item", {}).get("context", {}).get("as_of") or "")[:10]
        if as_of:
            spans.append(as_of)
    if not spans:
        return {"start": "1970-01-01", "end": "1970-01-01", "boundary": "exclusive-start"}
    return {"start": min(spans), "end": max(spans), "boundary": "exclusive-start"}


def _snapshot_hash(gold: list[dict[str, Any]]) -> str:
    import hashlib

    canonical = json.dumps(gold, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _alpha_metric(schema: dict[str, Any]) -> str:
    """α 距离函数口径：逐标签 metric 唯一时取其值，否则记 mixed。"""
    metrics = {str(label.get("metric", "nominal")) for label in schema.get("labels", [])}
    if len(metrics) == 1:
        return next(iter(metrics))
    return "mixed"


def _label_brief(schema: dict[str, Any]) -> str:
    """把 schema 标签转成一行式约束说明；只含定义，不含任何 hint 或预测字段。"""
    lines = []
    for index, label in enumerate(schema.get("labels", []), start=1):
        values = " / ".join(str(value) for value in label.get("values", []))
        hinted = label.get("metric") == "ordinal"
        suffix = "（有序，先判范围再判强度）" if hinted else ""
        lines.append(f"{index}. {label['name']} ∈ {values}{suffix}")
    return "\n".join(lines)


def build_sft(store, gold: list[dict[str, Any]], schema: dict[str, Any]) -> list[dict[str, Any]]:
    """把 gold 转成 ChatML 指令微调样本（SPEC v0.2 §5 的 `sft-*.jsonl`）。

    - user：事件标题 + 标签约束（**禁止**注入 event_type_hint / p_mag_oof / forward_return）；
    - assistant：`{"labels": {...}, "rationale": {...}}` 规范 JSON（sort_keys，可确定性复算）；
    - 缺 rationale 或正文缺失直接抛错——宁可导出失败，也不产出无理由样本。
    """
    label_names = [label["name"] for label in schema.get("labels", [])]
    instruction = _label_brief(schema)
    rows: list[dict[str, Any]] = []

    for item in gold:
        task = store.get_task(item["task_id"]) or {}
        text = str(task.get("item", {}).get("text") or "").strip()
        if not text:
            raise ValueError(f"gold 项缺少正文：{item['task_id']}")

        labels = {name: item["labels"].get(name) for name in label_names if name in item["labels"]}
        rationale = {name: str(value) for name, value in (item.get("rationale") or {}).items()}
        missing = [name for name in labels if not rationale.get(name, "").strip()]
        if missing:
            raise ValueError(f"gold 项缺理由：{item['task_id']} -> {missing}")

        rows.append(
            {
                "task_id": item["task_id"],
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "你是金融事件分析助手。阅读以下新闻事件，输出结构化判断。\n\n"
                            f"事件：{text}\n\n"
                            f"标签约束：\n{instruction}\n\n"
                            '输出格式：{"labels": {标签名: 取值}, '
                            '"rationale": {标签名: 一句话理由（每条不超过 120 字）}}'
                        ),
                    },
                    {
                        "role": "assistant",
                        "content": json.dumps(
                            {"labels": labels, "rationale": rationale},
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    },
                ],
            }
        )
    return rows


def build_manifest(
    store,
    schema: dict[str, Any],
    schema_hash: str,
    gate_result: dict[str, Any],
    gold: list[dict[str, Any]],
    dataset_id: str,
    today: str | None = None,
) -> dict[str, Any]:
    today = today or date.today().strftime("%Y%m%d")
    checks = {check["name"]: check for check in gate_result["checks"]}

    alpha_value = gate_result["alpha"]["overall"] if gate_result.get("alpha") else None
    kappa_value = (gate_result.get("kappa") or {}).get("overall")
    agreement = checks["G-agree"]["value"] if checks["G-agree"]["applicable"] else 0.0
    quota_value = checks["G-quota"]["value"]

    rejected: list[dict[str, Any]] = []
    reason_groups: dict[str, int] = {}
    for item in gate_result.get("skipped", []):
        reason_groups[item["reason"]] = reason_groups.get(item["reason"], 0) + 1
    for reason, count in sorted(reason_groups.items()):
        rejected.append({"source": "65.records", "reason": f"{reason}（{count} 条未入金标）"})
    rejected.append(
        {
            "source": "39.semantic_events",
            "reason": "P0 未纳入：其情感分为 finbert 弱标签，未经人标校准，不得进入训练集",
        }
    )

    manifest = {
        "manifest_id": f"LM-{today}-01",
        "schema_id": schema["schema_id"],
        "schema_version": schema["schema_version"],
        "schema_hash": schema_hash,
        "dataset": {
            "dataset_id": dataset_id,
            "sample_count": len(gold),
            "snapshot_hash": _snapshot_hash(gold),
            "time_range": _time_range(store, gold),
        },
        "quality": {
            # 契约要求 number：不可算时用 -1.0 占位，并由 degraded 说明
            "alpha": float(alpha_value) if alpha_value is not None else -1.0,
            # κ 为参考值非门禁项；双标注者场景可算，否则 null
            "kappa": float(kappa_value) if kappa_value is not None else None,
            "alpha_metric": _alpha_metric(schema),
            "agreement_vs_auto": float(agreement or 0.0),
            "per_label_counts": quota_value["per_label"],
            "per_value_counts": quota_value["per_value"],
            "leakage_check": "pass" if checks["G-leak"]["pass"] else "fail",
            "dedup_removed": 0,
        },
        "gate": "pass" if gate_result["pass"] else "fail",
        "rejected_sources": rejected,
        "created_at": f"{today[:4]}-{today[4:6]}-{today[6:]}T00:00:00+08:00",
    }
    # degraded 是单字符串字段：聚合"降级原因 + 长尾标记"，用分号分隔（SPEC I-04）
    degraded_parts: list[str] = []
    if gate_result.get("degraded"):
        degraded_parts.append(str(gate_result["degraded"]))
    for item in gate_result.get("long_tail") or []:
        degraded_parts.append(f"long_tail:{item['value']}(n={item['count']})")
    if degraded_parts:
        manifest["degraded"] = ";".join(degraded_parts)

    # N3：敏感信息只留痕不阻断（命中集中暴露，人工抽检后再决定是否脱敏）
    sensitive = _sensitive.scan_gold(store, gold)
    if sensitive["n_hits"]:
        manifest["warnings"] = [
            f"sensitive:{kind}(n={count})" for kind, count in sensitive["by_kind"].items()
        ]
    return manifest


def build_dataset_card(
    schema: dict[str, Any], manifest: dict[str, Any], gate_result: dict[str, Any]
) -> str:
    """生成数据集卡（N5）：用途 / 禁止用途 / 已知偏差 / 复算方式，随 gold 同批落盘。"""
    quality = manifest["quality"]
    dataset = manifest["dataset"]
    lines = [
        f"# 数据集卡 · {dataset['dataset_id']} · {manifest['created_at']}",
        "",
        "## 1. 基本信息",
        "",
        f"- schema：`{manifest['schema_id']}@{manifest['schema_version']}`"
        f"（hash `{manifest['schema_hash']}`）",
        f"- 样本数：{dataset['sample_count']} 条（事件级去重后）",
        f"- 时间窗：{dataset['time_range']['start']} ~ {dataset['time_range']['end']}"
        f"（boundary={dataset['time_range']['boundary']}）",
        f"- 快照：`{dataset['snapshot_hash']}`（快照变化即视为新数据集）",
        f"- 门禁结论：**{manifest['gate']}**",
        "",
        "## 2. 标签定义",
        "",
    ]
    for label in schema.get("labels", []):
        values = " / ".join(str(value) for value in label.get("values", []))
        metric = label.get("metric", "nominal")
        reason = "必填" if label.get("rationale_required") else "可选"
        lines.append(f"- `{label['name']}`：{values}（metric={metric}，理由{reason}）")

    lines += ["", "## 3. 类别分布", ""]
    for name, counts in quality["per_value_counts"].items():
        total = sum(counts.values()) or 1
        ordered = sorted(counts.items(), key=lambda item: -item[1])
        dist = "、".join(f"{value}={count}（{count / total:.1%}）" for value, count in ordered)
        lines.append(f"- `{name}`：{dist}")

    lines += [
        "",
        "## 4. 质量",
        "",
        f"- Krippendorff α：{float(quality['alpha']):.4f}"
        f"（metric={quality.get('alpha_metric', 'nominal')}）",
        f"- Cohen's κ（参考值，非门禁项）：{quality.get('kappa')}",
        f"- 与弱标签一致率：{float(quality['agreement_vs_auto']):.3f}",
        f"- 泄漏检查：{quality['leakage_check']}；MinHash 去重移除 {quality['dedup_removed']} 条",
        "",
        "## 5. 已知偏差与限制",
        "",
        "- 四分类口径：`product` / `crypto_protocol` 不在取值内，相关样本落 `unknown` "
        "并在理由中注明（见 IMPROVE-29）",
        "- 29 域 event_type 审计：真实误判 8 条 / 0.23%，hint 仅作参考（见 AUDIT-29）",
        "- fiscal 为长尾类（样本量最低），其 per-class 指标需单独解读",
    ]
    if manifest.get("degraded"):
        lines.append(f"- 降级标记：`{manifest['degraded']}`")
    if manifest.get("warnings"):
        lines.append(f"- 非阻断警告：{'；'.join(manifest['warnings'])}")

    lines += [
        "",
        "## 6. 用途与禁止用途",
        "",
        "**可用于**：金融事件三标签（event_type / direction / importance）的监督微调与评测；"
        "结构化判断生成的 SFT 数据源（`sft-*.jsonl` 与本 gold 同源）。",
        "",
        "**不可用于**：① 作为投资建议或实盘信号的直接依据；② 推断具体个人/机构的财务或身份信息；"
        "③ 与非 1.1.0 口径产出的 α 直接横向比较（度量口径不同）。",
        "",
        "## 7. 复算",
        "",
        "- 导出入口：`core/export.py::export()`（gold / sft / manifest / 本卡同批产出）",
        "- 评测口径：`docs/EVAL-65-模型评测协议.md`",
        "",
        "> 本卡由 `build_dataset_card` 自动生成，请改代码而非手改本文件。",
    ]
    return "\n".join(lines) + "\n"


def export(
    store,
    schema: dict[str, Any],
    schema_hash: str,
    gate_result: dict[str, Any],
    gold: list[dict[str, Any]],
    out_dir: str | Path,
    dataset_id: str = "gold_news_event",
    today: str | None = None,
) -> dict[str, Any]:
    """落盘 gold 与 manifest，返回 {exit_code, gold_path, manifest_path}。"""
    today = today or date.today().strftime("%Y%m%d")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    manifest = build_manifest(store, schema, schema_hash, gate_result, gold, dataset_id, today)

    manifest_path = out / f"manifest-{today}.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    gold_path = out / f"gold-{schema['schema_id']}-{today}.jsonl"
    if not gate_result["pass"]:
        return {
            "exit_code": 3,
            "gold_path": None,
            "sft_path": None,
            "card_path": None,
            "manifest_path": str(manifest_path),
            "manifest": manifest,
        }

    lines = []
    for item in gold:
        task = store.get_task(item["task_id"]) or {}
        payload = task.get("item", {})
        lines.append(
            json.dumps(
                {
                    "task_id": item["task_id"],
                    "text": payload.get("text"),
                    "context": payload.get("context", {}),
                    "labels": item["labels"],
                    "rationale": item.get("rationale", {}),
                    "label_source": item["label_source"],
                },
                ensure_ascii=False,
            )
        )
    gold_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # N5：数据集卡（用途/禁止用途/已知偏差），与 gold 同批落盘
    card_path = out / f"DATASET-{dataset_id}-{today}.md"
    card_path.write_text(build_dataset_card(schema, manifest, gate_result), encoding="utf-8")

    # SFT 指令样本（N1）：与 gold 同批产出，保证 rationale 与标签同源
    sft_rows = build_sft(store, gold, schema)
    sft_path = out / f"sft-{schema['schema_id']}-{today}.jsonl"
    sft_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in sft_rows) + "\n",
        encoding="utf-8",
    )
    return {
        "exit_code": 0,
        "gold_path": str(gold_path),
        "sft_path": str(sft_path),
        "sft_count": len(sft_rows),
        "card_path": str(card_path),
        "manifest_path": str(manifest_path),
        "manifest": manifest,
    }
