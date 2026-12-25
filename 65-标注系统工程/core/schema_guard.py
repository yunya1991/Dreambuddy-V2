"""65 标注系统 · 标签口径守卫。

职责：只读加载 64 域的 `label_schema.v1.json`，做三件事：
1. 文件缺失 → SchemaMissing（CLI 映射 exit 2，**不降级自建**，防第二套口径）；
2. 结构/类型非法 → SchemaInvalid（同样 exit 2）；
3. 对外暴露 gate 门槛、标签名/取值域与标注值校验。

禁止：本模块不得定义任何标签取值域，也不得缓存落盘——口径唯一来源是 64 契约。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

# core/schema_guard.py → parents[2] 是仓库根
REPO_ROOT = Path(__file__).resolve().parents[2]
# 生效口径实例（64 registry，允许写台账）
DEFAULT_INSTANCE = REPO_ROOT / "64-模型训练体系" / "registry" / "label_schema_active.json"
# 口径 schema 定义（64 contracts，只读）
DEFAULT_SCHEMA = REPO_ROOT / "64-模型训练体系" / "contracts" / "label_schema.v1.json"

REQUIRED_TOP = {
    "schema_id",
    "schema_version",
    "domain",
    "task_type",
    "labels",
    "as_of_policy",
    "quality_gate",
    "owner",
    "created_at",
}

REQUIRED_GATE = {
    "min_alpha",
    "min_agreement_vs_auto",
    "min_samples_per_label",
    "min_samples_per_value",
    "leakage_policy",
}

#: 人工可产出的来源。标签的 label_source_allowed 与之无交集 ⇒ 该标签是派生标签
#: （如 v1.2.0 的 direction / target_*），人工不得写入，也不参与必填校验。
HUMAN_SOURCES = {"human_double", "human_single", "arbitrated"}


class SchemaMissing(Exception):
    """64 契约缺失。CLI 必须映射为 exit 2，不得回退到内置默认口径。"""


class SchemaInvalid(Exception):
    """64 契约存在但结构/类型非法。"""


def _digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_label_schema(
    path: str | Path | None = None, schema_path: str | Path | None = None
) -> tuple[dict[str, Any], str]:
    """加载并校验生效标签口径实例，返回 (payload, schema_hash)。

    两文件分工：
    - instance（默认 64/registry/label_schema_active.json）：当前生效的标签口径；
    - schema（默认 64/contracts/label_schema.v1.json）：口径的 schema 定义。
    任一缺失即 SchemaMissing；实例不符合 schema 即 SchemaInvalid。
    """
    instance_path = Path(path) if path is not None else DEFAULT_INSTANCE
    contract_path = Path(schema_path) if schema_path is not None else DEFAULT_SCHEMA

    if not contract_path.is_file():
        raise SchemaMissing(f"未找到 64 标签口径 schema: {contract_path}")
    if not instance_path.is_file():
        raise SchemaMissing(
            f"未找到 64 生效标签口径: {instance_path}；65 不提供自建 schema 的降级路径"
        )

    try:
        payload = json.loads(instance_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SchemaInvalid(f"生效口径不是合法 JSON: {instance_path} ({exc})") from exc

    if not isinstance(payload, dict):
        raise SchemaInvalid(f"生效口径顶层必须是 object: {instance_path}")

    missing_top = REQUIRED_TOP - set(payload)
    if missing_top:
        raise SchemaInvalid(f"生效口径缺顶层字段: {sorted(missing_top)}")

    gate = payload.get("quality_gate")
    if not isinstance(gate, dict):
        raise SchemaInvalid("quality_gate 必须是 object")
    missing_gate = REQUIRED_GATE - set(gate)
    if missing_gate:
        raise SchemaInvalid(f"quality_gate 缺字段（口径未按评审更新）: {sorted(missing_gate)}")

    # 用 64 契约（schema 定义）校验实例，覆盖类型、枚举与 numeric/ordinal 的 unit 条件必填
    try:
        schema_def = json.loads(contract_path.read_text(encoding="utf-8"))
        Draft202012Validator(schema_def).validate(payload)
    except json.JSONDecodeError as exc:
        raise SchemaInvalid(f"契约 schema 不是合法 JSON: {contract_path} ({exc})") from exc
    except ValidationError as exc:
        raise SchemaInvalid(f"生效口径不符合契约 schema: {exc.message}") from exc

    return payload, _digest(payload)


def gate_params(schema: dict[str, Any]) -> dict[str, Any]:
    """导出质量门槛，供 gate 模块直接消费（禁止调用方硬编码阈值）。"""
    return dict(schema["quality_gate"])


def label_names(schema: dict[str, Any]) -> list[str]:
    return [item["name"] for item in schema["labels"]]


def label_values(schema: dict[str, Any]) -> dict[str, set[str]]:
    return {item["name"]: set(item["values"]) for item in schema["labels"]}


def _label_index(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in schema["labels"]}


def human_label_names(schema: dict[str, Any]) -> set[str]:
    """允许人工产出的标签集合（label_source_allowed 与 HUMAN_SOURCES 有交集）。

    派生标签（如 v1.2.0 的 direction / target_*）不在集合内：既不参与必填校验，
    也不接受人工写入。
    """
    return {
        item["name"]
        for item in schema["labels"]
        if HUMAN_SOURCES & set(item.get("label_source_allowed") or HUMAN_SOURCES)
    }


def validate_labels(
    schema: dict[str, Any],
    labels: dict[str, Any],
    extra_values: dict[str, set[str]] | None = None,
) -> list[str]:
    """校验一组标注值是否合法，返回错误列表（空列表表示通过）。

    派生标签（label_source_allowed 不含任何 HUMAN_SOURCES）不得人工写入，
    否则返回错误——保证「direction 由 target 派生」在接口层就不可被绕过。

    ``extra_values``：标签名 → 额外合法取值（来自 enum_registry 的自动扩展类别），
    与契约 values 取并集后校验，使「千问自建分类自动入枚举」不需要改契约版本。
    """
    index = _label_index(schema)
    human = human_label_names(schema)
    extras = dict(extra_values or {})
    errors: list[str] = []

    for name, spec in index.items():
        if spec.get("mandatory") and name in human and name not in labels:
            errors.append(f"缺少必填标签: {name}")

    for name, value in labels.items():
        spec = index.get(name)
        if spec is None:
            errors.append(f"未在 64 契约中定义的标签: {name}")
            continue
        if name not in human:
            errors.append(
                f"{name} 为派生标签，禁止人工写入（来源: {spec['label_source_allowed']}）"
            )
            continue

        allowed = set(spec["values"]) | set(extras.get(name) or ())
        if spec.get("multi"):
            if not isinstance(value, list):
                errors.append(f"{name} 多选标签必须是数组")
                continue
            for one in value:
                if one not in allowed:
                    errors.append(f"{name} 取值非法: {one}")
        else:
            if isinstance(value, list):
                errors.append(f"{name} 单选标签不允许数组")
                continue
            if value not in allowed:
                errors.append(f"{name} 取值非法: {value}")
            if value in {"unknown", "abstain"} and not spec.get("allow_unknown"):
                errors.append(f"{name} 不允许取 unknown/abstain")

    return errors


def validate_rationale(
    schema: dict[str, Any], labels: dict[str, Any], rationale: dict[str, Any] | None
) -> list[str]:
    """校验逐标签理由，返回错误列表（空列表表示通过）。

    规则（I-01）：
    - 64 契约中 `rationale_required=true` 的标签，且本次提交了该标签值 → 必须给理由；
    - 理由必须是字符串，去空白后非空，长度 ≤120 字；
    - 禁止给未在 64 契约中定义的标签写理由（防字段漂移）。
    """
    provided = rationale or {}
    index = _label_index(schema)
    human = human_label_names(schema)
    errors: list[str] = []

    for name in provided:
        if name not in index:
            errors.append(f"理由对应未定义的标签: {name}")

    for name, spec in index.items():
        # 派生标签不由人工提交，也不要求人工理由（其写入已在 validate_labels 拦截）
        if name not in human or not spec.get("rationale_required") or name not in labels:
            continue
        text = provided.get(name)
        if not isinstance(text, str) or not text.strip():
            errors.append(f"缺少必填理由: {name}")

    for name, text in provided.items():
        if name not in index or not isinstance(text, str):
            continue
        if len(text) > 120:
            errors.append(f"{name} 理由超过 120 字（当前 {len(text)} 字）")

    return errors
