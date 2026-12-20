# -*- coding: utf-8 -*-
"""T0.3：三处 MAX_LEVERAGE 支持 env `EXEC_MAX_LEVERAGE` 覆盖，默认仍为 3。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))  # noqa: guard-sys-path — 22 域非包化，测试需直插模块目录

import risk_bridge  # noqa: E402
import x1_live_executor as x1  # noqa: E402
from executors import live_order_bridge as bridge  # noqa: E402

_MODULES = [risk_bridge, x1, bridge]


@pytest.mark.parametrize("mod", _MODULES)
def test_default_is_3(mod):
    assert mod.MAX_LEVERAGE == 3


@pytest.mark.parametrize("mod", _MODULES)
@pytest.mark.parametrize(
    "raw,expected",
    [("7", 7), ("5", 5), ("1", 1), ("99", 7), ("0", 1), ("abc", 3), ("", 3)],
)
def test_env_override(mod, monkeypatch, raw, expected):
    monkeypatch.setenv("EXEC_MAX_LEVERAGE", raw)
    assert mod._resolve_max_leverage() == expected


def test_import_honors_env_and_restores():
    """用子进程验证模块导入期读数，避免全量套件内 reload 污染。"""
    base_env = {k: v for k, v in os.environ.items() if not k.startswith("EXEC_")}
    on = subprocess.run(
        [sys.executable, "-c", "import risk_bridge; print(risk_bridge.MAX_LEVERAGE)"],
        cwd=str(_22_DIR),
        env={**base_env, "EXEC_MAX_LEVERAGE": "7"},
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert on.returncode == 0, on.stderr
    assert on.stdout.strip() == "7"
    off = subprocess.run(
        [sys.executable, "-c", "import risk_bridge; print(risk_bridge.MAX_LEVERAGE)"],
        cwd=str(_22_DIR),
        env=base_env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert off.returncode == 0, off.stderr
    assert off.stdout.strip() == "3"
