# -*- coding: utf-8 -*-
"""T0.4：risk_bridge 金额常量支持 env 覆盖，默认保持 100/100。"""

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


def test_defaults_are_100():
    assert risk_bridge.MAX_NOTIONAL_USDT == 100.0
    assert risk_bridge.MIN_NOTIONAL_USDT == 100.0


@pytest.mark.parametrize(
    "raw,expected",
    [("1000", 1000.0), ("400", 400.0), ("0.5", 0.5), ("abc", 100.0), ("0", 100.0), ("-3", 100.0)],
)
def test_env_override(monkeypatch, raw, expected):
    monkeypatch.setenv("EXEC_MAX_NOTIONAL_USDT", raw)
    assert risk_bridge._env_positive_float("EXEC_MAX_NOTIONAL_USDT", 100.0) == expected


def test_import_honors_env_and_restores():
    """用子进程验证模块导入期读数，避免全量套件内 reload 污染。"""
    code = (
        "import risk_bridge; " "print(risk_bridge.MAX_NOTIONAL_USDT, risk_bridge.MIN_NOTIONAL_USDT)"
    )
    base_env = {k: v for k, v in os.environ.items() if not k.startswith("EXEC_")}
    on = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(_22_DIR),
        env={**base_env, "EXEC_MAX_NOTIONAL_USDT": "1000", "EXEC_MIN_NOTIONAL_USDT": "200"},
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert on.returncode == 0, on.stderr
    assert on.stdout.strip() == "1000.0 200.0"
    off = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(_22_DIR),
        env=base_env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert off.returncode == 0, off.stderr
    assert off.stdout.strip() == "100.0 100.0"
