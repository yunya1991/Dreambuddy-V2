"""测试公用：按文件路径加载 64 域模块。

为什么不用 import：
64 目录名「64-模型训练体系」不是合法 Python 包名，直接 import 需要 sys.path 拼接，
而 61 护栏 B-003 禁止新增 sys.path.insert。这里用 importlib 按路径加载，
既不污染 sys.path，也不触发护栏。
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
def split_mod():
    return load_module("db64_split", "pipeline/split.py")


@pytest.fixture(scope="session")
def metrics_mod():
    return load_module("db64_metrics", "pipeline/metrics.py")


@pytest.fixture(scope="session")
def adapter_mod():
    return load_module("db64_adapter", "pipeline/adapter_base.py")


@pytest.fixture(scope="session")
def parity_mod():
    return load_module("db64_parity29", "scripts/verify_29_parity.py")


@pytest.fixture(scope="session")
def registry_mod():
    return load_module("db64_registry", "pipeline/registry.py")


@pytest.fixture(scope="session")
def backfill_mod():
    return load_module("db64_backfill", "scripts/register_backfill.py")


@pytest.fixture(scope="session")
def pull_mod():
    return load_module("db64_pull_cloud", "scripts/pull_cloud_23.py")


@pytest.fixture(scope="session")
def loop_mod():
    return load_module("db64_loop", "pipeline/loop.py")


@pytest.fixture(scope="session")
def domain29_mod():
    return load_module("db64_adapter29", "adapters/domain29.py")


@pytest.fixture(scope="session")
def gate45_mod():
    return load_module("db64_gate45", "pipeline/gate45.py")


@pytest.fixture(scope="session")
def orch_mod():
    return load_module("db64_orchestrator", "pipeline/orchestrator.py")


@pytest.fixture(scope="session")
def mon_mod():
    return load_module("db64_monitor", "pipeline/monitor.py")


@pytest.fixture(scope="session")
def orch_cli_mod():
    return load_module("db64_orchestrate_cli", "scripts/orchestrate.py")


@pytest.fixture(scope="session")
def mon_cli_mod():
    return load_module("db64_monitor_cli", "scripts/monitor_check.py")


@pytest.fixture(scope="session")
def snapshot_mod():
    return load_module("db64_snapshot", "pipeline/snapshot.py")


@pytest.fixture(scope="session")
def calibrate_mod():
    return load_module("db64_calibrate", "pipeline/calibrate.py")


@pytest.fixture(scope="session")
def collab_mod():
    return load_module("db64_collab", "pipeline/collab.py")
