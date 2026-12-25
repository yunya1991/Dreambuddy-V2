"""扩展枚举注册表单测：千问自建分类自动入枚举 + 人工抽检状态机。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, BASE / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


enum_mod = _load("t_enum", "core/enum_registry.py")
guard = _load("t_guard_enum", "core/schema_guard.py")


def test_register_new_type_as_pending(tmp_path):
    path = tmp_path / "ext.json"
    added = enum_mod.ensure_types(["defi_governance"], schema_id="news_event_v1", path=path)

    assert added == ["defi_governance"]
    items = enum_mod.list_items(path)
    assert items[0]["name"] == "defi_governance"
    assert items[0]["status"] == "pending_review"
    assert items[0]["n_used"] == 1


def test_register_is_idempotent_and_counts_usage(tmp_path):
    path = tmp_path / "ext.json"
    enum_mod.ensure_types(["defi_governance"], path=path)
    added = enum_mod.ensure_types(["defi_governance"], path=path)

    assert added == []
    assert enum_mod.list_items(path)[0]["n_used"] == 2


def test_illegal_name_is_ignored(tmp_path):
    path = tmp_path / "ext.json"
    added = enum_mod.ensure_types(["技术风险", "a" * 30, "has space"], path=path)

    assert added == []
    assert enum_mod.list_items(path) == []


def test_uppercase_name_is_normalized(tmp_path):
    """大写归一化为小写蛇形而不是拒绝——不因大小写丢有效类别。"""
    path = tmp_path / "ext.json"
    added = enum_mod.ensure_types(["TECH_RISK"], path=path)

    assert added == ["tech_risk"]
    assert enum_mod.list_items(path)[0]["name"] == "tech_risk"


def test_rejected_type_stops_accepting_new_usage(tmp_path):
    path = tmp_path / "ext.json"
    enum_mod.ensure_types(["defi_governance"], path=path)
    enum_mod.set_status("defi_governance", "rejected", path=path)

    added = enum_mod.ensure_types(["defi_governance"], path=path)

    assert added == []
    assert "defi_governance" not in enum_mod.usable_values(path)


def test_approved_type_becomes_usable(tmp_path):
    path = tmp_path / "ext.json"
    enum_mod.ensure_types(["defi_governance"], path=path)
    enum_mod.set_status("defi_governance", "active", path=path)

    assert "defi_governance" in enum_mod.usable_values(path)


def test_unknown_name_raises_on_set_status(tmp_path):
    path = tmp_path / "ext.json"
    try:
        enum_mod.set_status("not_exist", "active", path=path)
    except KeyError:
        return
    raise AssertionError("应当抛 KeyError")


def test_validate_labels_accepts_extra_values(tmp_path):
    path = tmp_path / "ext.json"
    enum_mod.ensure_types(["defi_governance"], path=path)
    schema, _ = guard.load_label_schema()
    labels = {"event_type": "defi_governance", "importance": "2"}

    assert guard.validate_labels(schema, labels) != []  # 不传扩展 → 非法
    assert guard.validate_labels(schema, labels, {"event_type": enum_mod.usable_values(path)}) == []


# ---------------------------------------------------------------- 预置六大类体系


def test_seed_registers_all_categories_as_active(tmp_path):
    path = tmp_path / "ext.json"
    stats = enum_mod.seed(path)

    total = sum(len(names) for names in enum_mod.CATEGORY_SEED.values())
    assert stats["added"] == total
    items = {item["name"]: item for item in enum_mod.list_items(path)}
    assert items["quantum_risk"]["status"] == "active"
    assert items["quantum_risk"]["category"] == "tech_innovation"
    assert items["cpi"]["category"] == "macro_data"


def test_seed_is_idempotent(tmp_path):
    path = tmp_path / "ext.json"
    enum_mod.seed(path)
    stats = enum_mod.seed(path)

    assert stats["added"] == 0
    assert stats["kept"] > 0


def test_seed_does_not_override_rejected(tmp_path):
    """人工否决必须留得住：seed 不能把 rejected 又自动放回 active。"""
    path = tmp_path / "ext.json"
    enum_mod.ensure_types(["quantum_risk"], path=path)
    enum_mod.set_status("quantum_risk", "rejected", path=path)

    enum_mod.seed(path)

    items = {item["name"]: item for item in enum_mod.list_items(path)}
    assert items["quantum_risk"]["status"] == "rejected"


def test_seeded_types_pass_validation(tmp_path):
    path = tmp_path / "ext.json"
    enum_mod.seed(path)
    schema, _ = guard.load_label_schema()

    extras = {"event_type": enum_mod.usable_values(path)}
    assert (
        guard.validate_labels(schema, {"event_type": "quantum_risk", "importance": "3"}, extras)
        == []
    )
