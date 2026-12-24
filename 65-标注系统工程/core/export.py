"""65 标注系统 · gold 导出与 manifest 血缘。

纪律（SPEC §9 / C10）：
- gate=pass 才写 gold；fail 时只写 manifest（含失败原因），CLI 退出码 3；
- manifest 必须能被 64 的 label_manifest.v1 契约校验；
- α 不可算时用 -1.0 占位并在 degraded 说明，绝不伪造成"达标"。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any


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
    return manifest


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
    return {
        "exit_code": 0,
        "gold_path": str(gold_path),
        "manifest_path": str(manifest_path),
        "manifest": manifest,
    }
