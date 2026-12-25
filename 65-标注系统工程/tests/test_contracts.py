"""T0 RED — 65 三份契约 Schema 验收用例（先红后绿）。

设计原则（对齐 64 域 tests/test_contracts.py）：
- 只读：仅读 65/contracts 与 64/contracts，不写任何域文件；
- 口径来自 SPEC-65 §5.2/§5.3/§5.4 与 REVIEW-20261224 的 P0-1/P0-2/P1-2 修复项；
- 缺字段写字面量 unknown，禁止 null 与臆造。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

BASE = Path(__file__).resolve().parents[1]
CONTRACTS = BASE / "contracts"
EXAMPLES = CONTRACTS / "examples"

TASK_SCHEMA = CONTRACTS / "annotation_task.v1.json"
RECORD_SCHEMA = CONTRACTS / "annotation_record.v1.json"
MANIFEST_SCHEMA = CONTRACTS / "label_manifest.v1.json"

# 64 域标签口径（只读），用于防漂移校验
LABEL_SCHEMA_64 = BASE.parent / "64-模型训练体系" / "contracts" / "label_schema.v1.json"

SCHEMAS = [
    ("annotation_task", TASK_SCHEMA),
    ("annotation_record", RECORD_SCHEMA),
    ("label_manifest", MANIFEST_SCHEMA),
]


def _load(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _example(name: str):
    return _load(EXAMPLES / f"{name}.example.json")


def _validate(schema_path: Path, payload) -> None:
    Draft202012Validator(_load(schema_path)).validate(payload)


# ---------------------------------------------------------------- 文件与基本形态


@pytest.mark.parametrize("name,path", SCHEMAS)
def test_schema_file_exists_and_is_draft2020(name, path):
    assert path.is_file(), f"缺契约文件: {path}"
    schema = _load(path)
    assert schema.get("$schema", "").endswith("2020-12/schema"), f"{name} 必须声明 Draft 2020-12"
    assert schema.get("type") == "object"
    assert schema.get("$id"), f"{name} 必须有稳定 $id"
    assert schema.get("additionalProperties") is False, f"{name} 顶层禁止额外字段"


@pytest.mark.parametrize("name,path", SCHEMAS)
def test_example_validates(name, path):
    _validate(path, _example(name))


# ---------------------------------------------------------------- AnnotationTask（SPEC §5.2）


def test_task_requires_blind_flag():
    """blind 是任务级字段：true 时服务端剥离 objective_hint（C4）。"""
    props = _load(TASK_SCHEMA)["properties"]
    assert "blind" in props
    assert props["blind"]["type"] == "boolean"


def test_task_status_enum_covers_state_machine():
    enum = set(_load(TASK_SCHEMA)["properties"]["status"]["enum"])
    assert enum == {
        "pending",
        "assigned",
        "labeled",
        "arbitrated",
        "skipped",
        "blocked",
        "exported",
    }


def test_task_assignments_reject_unknown_annotator():
    example = _example("annotation_task")
    patched = copy.deepcopy(example)
    patched["assignments"] = ["A", "Z"]
    with pytest.raises(ValidationError):
        _validate(TASK_SCHEMA, patched)


# ---------------------------------------------------------------- AnnotationRecord（SPEC §5.3）


def test_record_label_source_enum_matches_64_contract():
    """65 的 label_source 枚举必须与 64 label_schema_allowed 完全一致（REVIEW P1-2）。"""
    record_enum = set(_load(RECORD_SCHEMA)["properties"]["label_source"]["enum"])
    label_64 = _load(LABEL_SCHEMA_64)
    allowed_64 = set(
        label_64["properties"]["labels"]["items"]["properties"]["label_source_allowed"]["items"][
            "enum"
        ]
    )
    assert record_enum == allowed_64, f"枚举漂移: 65={record_enum} 64={allowed_64}"


def test_record_llm_coldstart_must_be_flagged():
    """llm_coldstart 必须能表达，且 gold 导出侧据此排除（C10）。"""
    enum = set(_load(RECORD_SCHEMA)["properties"]["label_source"]["enum"])
    assert "llm_coldstart" in enum


def test_record_confidence_range():
    example = _example("annotation_record")
    patched = copy.deepcopy(example)
    patched["confidence"] = 1.5
    with pytest.raises(ValidationError):
        _validate(RECORD_SCHEMA, patched)


def test_record_rejects_null_labels():
    example = _example("annotation_record")
    patched = copy.deepcopy(example)
    patched["labels"] = None
    with pytest.raises(ValidationError):
        _validate(RECORD_SCHEMA, patched)


# ---------------------------------------------------------------- LabelManifest（SPEC §5.4）


def test_manifest_quality_uses_alpha_as_gate_metric():
    """门禁统计量必须是 Krippendorff's α；κ 只能作为参考值出现（I-03）。"""
    quality = _load(MANIFEST_SCHEMA)["properties"]["quality"]
    assert "alpha" in quality["properties"]
    assert "min_kappa" not in quality["properties"]
    # v0.2 起允许附带 κ 参考值，但契约必须明确它不是门禁项
    assert "kappa" in quality["properties"]
    assert "非门禁" in quality["properties"]["kappa"]["description"]


def test_manifest_quality_declares_alpha_metric():
    """α 距离函数口径必须显式声明（I-02：importance 走 ordinal）。"""
    quality = _load(MANIFEST_SCHEMA)["properties"]["quality"]
    assert set(quality["properties"]["alpha_metric"]["enum"]) == {"nominal", "ordinal", "mixed"}


def test_record_rationale_rejects_overlong_text():
    """I-01：理由超 120 字必须被契约拒绝（与 API 校验同口径）。"""
    example = _example("annotation_record")
    patched = copy.deepcopy(example)
    patched["rationale"] = {"event_type": "长" * 121}
    with pytest.raises(ValidationError):
        _validate(RECORD_SCHEMA, patched)


def test_record_rationale_is_per_label_string_map():
    example = _example("annotation_record")
    patched = copy.deepcopy(example)
    patched["rationale"] = {"event_type": {"why": "结构不是字符串"}}
    with pytest.raises(ValidationError):
        _validate(RECORD_SCHEMA, patched)


def test_manifest_quality_requires_two_level_quota():
    """两级配额：标签级 + 取值级（REVIEW P0-2）。"""
    quality = _load(MANIFEST_SCHEMA)["properties"]["quality"]
    assert "per_label_counts" in quality["properties"]
    assert "per_value_counts" in quality["properties"]


def test_manifest_gate_enum():
    enum = set(_load(MANIFEST_SCHEMA)["properties"]["gate"]["enum"])
    assert enum == {"pass", "fail"}


def test_manifest_requires_dataset_lineage():
    required = set(_load(MANIFEST_SCHEMA)["required"])
    assert {"schema_hash", "dataset", "quality", "gate", "rejected_sources"} <= required


def test_manifest_rejected_sources_explains_reason():
    """被拒来源必须写原因，禁止静默丢弃（评审 P2-5）。"""
    example = _example("label_manifest")
    patched = copy.deepcopy(example)
    patched["rejected_sources"] = [{"source": "39.semantic_events"}]
    with pytest.raises(ValidationError):
        _validate(MANIFEST_SCHEMA, patched)


# ---------------------------------------------------------------- 64 生效口径同步（v1.2.0）


def test_active_label_schema_is_v12_with_targets_and_ordinal():
    """65 依赖的 64 生效口径必须是 v1.2.0：派生 target 两标签 + importance 走 ordinal。"""
    active = _load(BASE.parent / "64-模型训练体系" / "registry" / "label_schema_active.json")
    assert active["schema_version"] == "1.2.0"
    assert active.get("supersedes") == "news_event_v1@1.1.0"

    labels = {label["name"]: label for label in active["labels"]}
    assert set(labels) == {
        "event_type",
        "direction",
        "importance",
        "target_risk_on_24h",
        "target_macro_24h",
    }
    # 人工可写的三个定义标签要理由；target 由市场结果派生（rationale_required=false）
    for name in ("event_type", "direction", "importance"):
        assert labels[name].get("rationale_required") is True
    for name in ("target_risk_on_24h", "target_macro_24h"):
        assert labels[name].get("rationale_required") is False
        assert labels[name]["kind"] == "numeric"
        assert labels[name]["unit"] == "ratio"
        assert labels[name]["label_source_allowed"] == ["market_outcome"]
    # direction 降级为派生标签：人工来源一律不在允许列表内
    assert labels["direction"]["label_source_allowed"] == ["market_outcome", "rule"]
    assert labels["importance"]["metric"] == "ordinal"
    assert labels["event_type"]["metric"] == "nominal"

    gate = active["quality_gate"]
    assert gate["min_alpha"] == pytest.approx(0.67)
    assert gate["report_kappa"] is True
    assert active["units"]["target_risk_on_24h"] == "ratio"
    assert active["units"]["neutral_tau"] == "ratio"
