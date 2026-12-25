"""测试公用：按文件路径加载 65 域模块。

为什么不用 import：
「65-标注系统工程」不是合法 Python 包名，直接 import 需 sys.path 拼接，
而 61 护栏 B-003 禁止新增 sys.path.insert。这里用 importlib 按路径加载，
既不污染 sys.path，也不触发护栏（与 64 域 conftest 同一方案）。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]


def load_module(module_name: str, relpath: str):
    path = BASE / relpath
    if not path.is_file():
        raise FileNotFoundError(f"模块不存在: {path}")
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def store_mod():
    return load_module("db65_store", "core/store.py")


@pytest.fixture(scope="session")
def schema_guard_mod():
    return load_module("db65_schema_guard", "core/schema_guard.py")


@pytest.fixture(scope="session")
def sampler_mod():
    return load_module("db65_sampler", "core/sampler.py")


@pytest.fixture(scope="session")
def taskgen_mod():
    return load_module("db65_taskgen", "core/taskgen.py")


@pytest.fixture(scope="session")
def api_mod():
    return load_module("db65_api", "api/server.py")


@pytest.fixture(scope="session")
def agree_mod():
    return load_module("db65_agree", "core/agree.py")


@pytest.fixture(scope="session")
def gate_mod():
    return load_module("db65_gate", "core/gate.py")


@pytest.fixture(scope="session")
def export_mod():
    return load_module("db65_export", "core/export.py")


@pytest.fixture(scope="session")
def eval_mod():
    return load_module("db65_eval", "scripts/eval_model.py")


@pytest.fixture(scope="session")
def dpo_mod():
    return load_module("db65_dpo_core", "core/dpo.py")


@pytest.fixture(scope="session")
def audit_mod():
    return load_module("db65_audit_bias", "scripts/audit_event_type_bias.py")


@pytest.fixture(scope="session")
def sensitive_mod():
    return load_module("db65_sensitive_test", "core/sensitive.py")


@pytest.fixture(scope="session")
def llm_labeler_mod():
    return load_module("db65_llm_labeler", "core/llm_labeler.py")


@pytest.fixture(scope="session")
def cli_mod():
    return load_module("db65_annotate_cli", "scripts/annotate.py")


@pytest.fixture(scope="session")
def prelabel_import_mod():
    return load_module("db65_prelabel_import", "core/prelabel_import.py")


@pytest.fixture(scope="session")
def enum_registry_mod():
    return load_module("db65_enum_registry", "core/enum_registry.py")
