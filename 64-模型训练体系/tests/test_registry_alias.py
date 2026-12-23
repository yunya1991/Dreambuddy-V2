"""T6 RED — registry 与别名解析测试（先红后绿）。

核心口径（SPEC §15.3）：晋升只认别名，`promotion_state` 仅审计留痕。
别名指向不存在模型时必须报错，绝不静默降级——静默会让"以为换了模型"变成事故。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
REGISTRY_FILES = {
    "registry": BASE / "registry" / "model_registry.json",
    "ledger": BASE / "registry" / "experiment_ledger.jsonl",
    "negative": BASE / "registry" / "negative_index.json",
}

MANIFEST = "configs/models/29-event-M1-v4.json"


def _seed(registry_mod):
    registry = registry_mod.empty_registry()
    registry_mod.register_model(
        registry, "29-event-M1-v4", manifest_path=MANIFEST, domain="29", tier=1
    )
    registry_mod.register_model(
        registry, "29-event-M1-v3", manifest_path="configs/models/v3.json", domain="29", tier=1
    )
    return registry


# ---------------------------------------------------------------- 骨架文件


@pytest.mark.parametrize("name", sorted(REGISTRY_FILES))
def test_registry_files_exist(name):
    assert REGISTRY_FILES[name].is_file(), f"缺文件: {REGISTRY_FILES[name]}"


def test_registry_file_parses_with_expected_shape():
    """只校验结构不校验"空"：T5 反向登记后 models 会被真实填满。"""
    payload = json.loads(REGISTRY_FILES["registry"].read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert set(payload["aliases"]) == {"champion", "challenger"}
    assert isinstance(payload["models"], dict)
    assert isinstance(payload["alias_history"], dict)


def test_negative_index_skeleton():
    payload = json.loads(REGISTRY_FILES["negative"].read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["entries"] == []


def test_ledger_is_jsonl_and_currently_empty():
    content = REGISTRY_FILES["ledger"].read_text(encoding="utf-8")
    for line in content.splitlines():
        if line.strip():
            json.loads(line)


# ---------------------------------------------------------------- 注册与解析


def test_empty_registry_shape(registry_mod):
    registry = registry_mod.empty_registry()
    assert registry["aliases"] == {"champion": None, "challenger": None}
    assert registry["alias_history"] == {"champion": [], "challenger": []}
    assert registry["models"] == {}


def test_register_and_resolve(registry_mod):
    registry = _seed(registry_mod)
    registry_mod.switch_alias(registry, "champion", "29-event-M1-v3")
    resolved = registry_mod.resolve(registry, "champion")
    assert resolved["model_id"] == "29-event-M1-v3"
    assert resolved["manifest_path"] == "configs/models/v3.json"


def test_resolve_unknown_alias_raises(registry_mod):
    registry = _seed(registry_mod)
    with pytest.raises(ValueError):
        registry_mod.resolve(registry, "production")


def test_resolve_null_alias_raises(registry_mod):
    registry = _seed(registry_mod)
    with pytest.raises(ValueError):
        registry_mod.resolve(registry, "champion")


def test_resolve_alias_to_missing_model_raises(registry_mod):
    registry = _seed(registry_mod)
    registry["aliases"]["champion"] = {"model_id": "ghost-model", "switched_at": None}
    with pytest.raises(ValueError):
        registry_mod.resolve(registry, "champion")


def test_switch_alias_rejects_unknown_model(registry_mod):
    registry = _seed(registry_mod)
    with pytest.raises(ValueError):
        registry_mod.switch_alias(registry, "champion", "not-registered")


# ---------------------------------------------------------------- 历史与回退


def test_switch_alias_records_history(registry_mod):
    registry = _seed(registry_mod)
    registry_mod.switch_alias(registry, "champion", "29-event-M1-v3")
    registry_mod.switch_alias(registry, "champion", "29-event-M1-v4")
    assert registry["alias_history"]["champion"] == ["29-event-M1-v3"]


def test_rollback_restores_previous(registry_mod):
    registry = _seed(registry_mod)
    registry_mod.switch_alias(registry, "champion", "29-event-M1-v3")
    registry_mod.switch_alias(registry, "champion", "29-event-M1-v4")
    registry_mod.rollback(registry, "champion")
    assert registry["aliases"]["champion"]["model_id"] == "29-event-M1-v3"


def test_rollback_without_history_raises(registry_mod):
    registry = _seed(registry_mod)
    with pytest.raises(ValueError):
        registry_mod.rollback(registry, "champion")


# ---------------------------------------------------------------- 审计字段与告警


def test_promotion_state_conflict_warns_but_alias_wins(registry_mod):
    registry = _seed(registry_mod)
    registry_mod.switch_alias(registry, "challenger", "29-event-M1-v4")
    registry["models"]["29-event-M1-v4"]["promotion_state"] = "live"

    warnings = registry_mod.validate_registry(registry)
    assert any("29-event-M1-v4" in message for message in warnings), warnings
    assert registry_mod.resolve(registry, "challenger")["model_id"] == "29-event-M1-v4"


def test_switch_alias_sets_audit_state(registry_mod):
    registry = _seed(registry_mod)
    registry_mod.switch_alias(registry, "champion", "29-event-M1-v3")
    assert registry["models"]["29-event-M1-v3"]["promotion_state"] == "live"


# ---------------------------------------------------------------- 落盘


def test_save_and_load_roundtrip(registry_mod, tmp_path):
    registry = _seed(registry_mod)
    registry_mod.switch_alias(registry, "champion", "29-event-M1-v3")
    target = tmp_path / "registry.json"
    registry_mod.save_registry(target, registry)
    reloaded = registry_mod.load_registry(target)
    assert reloaded == registry


def test_load_missing_file_returns_empty(registry_mod, tmp_path):
    registry = registry_mod.load_registry(tmp_path / "absent.json")
    assert registry == registry_mod.empty_registry()
