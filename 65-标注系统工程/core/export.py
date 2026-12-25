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
_target = _load_sibling("db65_target", "target.py")
#: 人工/仲裁来源的唯一事实源在 gate.GOLD_SOURCES；此处只读复用，避免出现第二套定义
GOLD_SOURCES = _load_sibling("db65_gate_shared", "gate.py").GOLD_SOURCES

#: 跨资产日线缓存默认位置；缺失时 target 记 null 并由覆盖率门禁拦下（不插值、不填 0）
DEFAULT_PRICES = (
    Path(__file__).resolve().parents[1] / "runtime" / "calibration" / "cross-asset-daily.csv"
)


def declares_targets(schema: dict[str, Any]) -> bool:
    """口径是否声明了跨资产监督目标（v1.2.0 起）。未声明的旧口径不产 target 键。"""
    return any(
        str(label.get("name", "")).startswith("target_") for label in schema.get("labels", [])
    )


def derive_targets(
    store, gold: list[dict[str, Any]], prices_path: str | Path | None = None
) -> dict[str, Any]:
    """逐 gold 任务派生跨资产目标（SPEC-65-跨资产 §3）。

    返回 ``{items, tau, coverage, missing_reason_histogram, window_counts, prices, prices_found}``：
    - ``tau``：只用 train 桶的 target_risk_on_24h 标定；不可算回退 ``DEFAULT_TAU``；
    - ``missing_reason_histogram``：每个缺失原因 → 条数，直接进 manifest（禁止静默）；
    - 缓存缺失时全部记 null 并标 ``prices_missing``，由 G-target-coverage 拦住发布。
    """
    path = Path(prices_path) if prices_path else DEFAULT_PRICES
    prices = None
    prices_error = None
    try:
        prices = _target.cross_asset.load_prices(path)
    except FileNotFoundError:
        prices_error = "prices_missing"

    items: dict[str, dict[str, Any]] = {}
    missing: dict[str, int] = {}
    windows: dict[str, int] = {}
    train_values: list[float] = []

    for item in gold:
        task = store.get_task(item["task_id"]) or {}
        context = (task.get("item") or {}).get("context") or {}
        as_of = str(context.get("as_of") or "")
        if prices is None:
            bundle: dict[str, Any] = {
                "target_risk_on_24h": None,
                "target_macro_24h": None,
                "window": None,
                "reason": prices_error,
            }
        elif not as_of:
            bundle = {
                "target_risk_on_24h": None,
                "target_macro_24h": None,
                "window": None,
                "reason": "as_of_missing",
            }
        else:
            bundle = _target.composite_targets(prices, as_of, context.get("ts") or as_of)

        reason = bundle.get("reason")
        for part in str(reason).split(";") if reason else []:
            missing[part] = missing.get(part, 0) + 1
        window = bundle.get("window")
        if window:
            windows[window] = windows.get(window, 0) + 1
        if context.get("split") == "train" and bundle.get("target_risk_on_24h") is not None:
            train_values.append(float(bundle["target_risk_on_24h"]))

        items[item["task_id"]] = {
            "target_risk_on_24h": bundle.get("target_risk_on_24h"),
            "target_macro_24h": bundle.get("target_macro_24h"),
            "window": window,
            "reason": reason,
            "as_of": as_of[:10],
        }

    tau = float(_target.calibrate_tau(train_values)) if train_values else _target.DEFAULT_TAU
    covered = sum(
        1
        for row in items.values()
        if row["target_risk_on_24h"] is not None and row["target_macro_24h"] is not None
    )
    return {
        "items": items,
        "tau": round(tau, 6),
        "coverage": (covered / len(items)) if items else 0.0,
        "missing_reason_histogram": dict(sorted(missing.items())),
        "window_counts": dict(sorted(windows.items())),
        "prices": str(path),
        "prices_found": prices is not None,
    }


def _has_target(targets: dict[str, Any] | None, task_id: str) -> bool:
    """target 为 null 的样本不进入训练集（SPEC §3.3）。"""
    if not targets:
        return True
    row = (targets.get("items") or {}).get(task_id) or {}
    return row.get("target_risk_on_24h") is not None and row.get("target_macro_24h") is not None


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
    """把 schema 标签转成一行式约束说明；只含定义，不含任何 hint 或预测字段。

    只列人工可写标签：target_* / direction 由市场结果派生，写进 prompt 即构成泄漏
    （G-target-leak），且模型也不该被要求输出它们。
    """
    lines = []
    index = 0
    for label in schema.get("labels", []):
        allowed = set(label.get("label_source_allowed") or [])
        if allowed and not (allowed & GOLD_SOURCES):
            continue
        index += 1
        values = " / ".join(str(value) for value in label.get("values", []))
        hinted = label.get("metric") == "ordinal"
        suffix = "（有序，先判范围再判强度）" if hinted else ""
        lines.append(f"{index}. {label['name']} ∈ {values}{suffix}")
    return "\n".join(lines)


def build_sft(
    store,
    gold: list[dict[str, Any]],
    schema: dict[str, Any],
    targets: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """把 gold 转成 ChatML 指令微调样本（SPEC v0.2 §5 的 `sft-*.jsonl`）。

    - user：事件标题 + 标签约束（**禁止**注入 event_type_hint / p_mag_oof / forward_return / target_）；
    - assistant：`{"labels": {...}, "rationale": {...}}`（声明 target 的口径再加 `targets`）；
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

        payload: dict[str, Any] = {"labels": labels, "rationale": rationale}
        target_row = ((targets or {}).get("items") or {}).get(item["task_id"]) or {}
        if target_row.get("target_risk_on_24h") is not None:
            payload["targets"] = {
                "risk_on_24h": target_row["target_risk_on_24h"],
                "macro_24h": target_row["target_macro_24h"],
            }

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
                            payload,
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
    targets: dict[str, Any] | None = None,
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

    # 跨资产监督目标血缘（SPEC-65-跨资产 §5）：覆盖率/τ/参照 lift/缺失原因直方图。
    # τ 与 baseline_lift 必须落盘，否则训练与评测无法保证同 τ。
    if targets is not None and declares_targets(schema):
        lift = checks.get("G-target-lift") or {}
        manifest["target_coverage"] = round(float(targets.get("coverage") or 0.0), 4)
        manifest["tau"] = float(targets.get("tau") or _target.DEFAULT_TAU)
        manifest["baseline_lift"] = (
            float(lift["baseline_lift"]) if lift.get("baseline_lift") is not None else None
        )
        manifest["missing_reason_histogram"] = dict(targets.get("missing_reason_histogram") or {})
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

    target_section: list[str] = []
    if "target_coverage" in manifest:
        cross = _target.cross_asset
        target_section = [
            "",
            "## 6. 监督目标（跨资产复合）",
            "",
            f"- 主目标：`target_risk_on_24h` = 等权均值("
            f"{'、'.join(cross.RISK_ON)})；`target_macro_24h` = 等权均值("
            f"{'、'.join(cross.MACRO)})，其中 UUP 按利率平价取反后参与",
            "- 窗口：按事件美东发布时间选（<16:00 → T0=事件日收盘/前收；≥16:00 → T1=次日收盘/当日收盘）；"
            "不固定 T0/T1，事件日非交易日锚到 ≤ 事件日的最后一个交易日",
            f"- τ（neutral 阈值）：{manifest['tau']}（neutral 占比约束 20%–40%，不可达回退 0.1%）；"
            "direction 由 target 与 τ 派生，人工不再判定",
            f"- target 覆盖率：{manifest['target_coverage']:.4f}（缺失 {manifest.get('missing_reason_histogram') or '无'}）",
            f"- 参照 lift 底线：{manifest.get('baseline_lift')}（跨资产 LLM 实测；P3 学生模型实测后才升为硬门禁）",
            "- 缺失处理：不插值、不填 0；target 为 null 的样本不进入训练集",
        ]

    lines += target_section
    lines += [
        "",
        "## 7. 用途与禁止用途",
        "",
        "**可用于**：金融事件三标签（event_type / direction / importance）的监督微调与评测；"
        "结构化判断生成的 SFT 数据源（`sft-*.jsonl` 与本 gold 同源）。",
        "",
        "**不可用于**：① 作为投资建议或实盘信号的直接依据；② 推断具体个人/机构的财务或身份信息；"
        "③ 与非 1.1.0 口径产出的 α 直接横向比较（度量口径不同）。",
        "",
        "## 8. 复算",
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
    targets: dict[str, Any] | None = None,
    prices_path: str | Path | None = None,
) -> dict[str, Any]:
    """落盘 gold / sft / manifest / 数据集卡，返回 {exit_code, gold_path, manifest_path}。

    声明 target 的口径（v1.2.0 起）会逐任务派生跨资产目标；``targets`` 缺省时在本函数内派生，
    与调用方先派生再判门禁的用法共用同一份结果，避免两处分叉。
    """
    today = today or date.today().strftime("%Y%m%d")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    if declares_targets(schema) and targets is None:
        targets = derive_targets(store, gold, prices_path)
    # target 为 null 的样本不进入训练集（SPEC §3.3）；旧口径无 target 键，保持原样
    kept = [
        item
        for item in gold
        if not declares_targets(schema) or _has_target(targets, item["task_id"])
    ]

    manifest = build_manifest(
        store, schema, schema_hash, gate_result, kept, dataset_id, today, targets=targets
    )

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
    for item in kept:
        task = store.get_task(item["task_id"]) or {}
        payload = task.get("item", {})
        row: dict[str, Any] = {
            "task_id": item["task_id"],
            "text": payload.get("text"),
            "context": payload.get("context", {}),
            "labels": item["labels"],
            "rationale": item.get("rationale", {}),
            "label_source": item["label_source"],
        }
        if targets is not None and declares_targets(schema):
            info = (targets.get("items") or {}).get(item["task_id"]) or {}
            row["schema_version"] = schema["schema_version"]
            row["target_risk_on_24h"] = info.get("target_risk_on_24h")
            row["target_macro_24h"] = info.get("target_macro_24h")
            row["neutral_tau"] = targets.get("tau")
            row["target_window"] = info.get("window")
            if info.get("reason"):
                row["target_missing_reason"] = info["reason"]
        lines.append(json.dumps(row, ensure_ascii=False))
    gold_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # N5：数据集卡（用途/禁止用途/已知偏差），与 gold 同批落盘
    card_path = out / f"DATASET-{dataset_id}-{today}.md"
    card_path.write_text(build_dataset_card(schema, manifest, gate_result), encoding="utf-8")

    # SFT 指令样本（N1）：与 gold 同批产出，保证 rationale 与标签同源
    sft_rows = build_sft(store, kept, schema, targets)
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
