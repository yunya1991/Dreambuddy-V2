"""P0-6 / SPEC §7.6：11 域下单启动守卫。

硬边界：默认 ``okx_client`` 必须是模拟客户端；若注入实盘客户端，必须显式授权
（``EXECUTION_AUTHORITY=all`` 或 ``EXECUTION_RIGHTS_ENFORCE=1``），否则拒绝启动。
非 evolution 来源的拒单已由 test_execution_authority_gate.py 覆盖，本文件只锁启动守卫。
"""

from __future__ import annotations

import os as _os
import sys as _sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

_PROJECT = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
_ROOT = _os.path.dirname(_PROJECT)
if str(_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_ROOT))

from scripts.memory_l4.okx_simulated import OKXSimulatedClient  # noqa: E402
from scripts.memory_l4.polling_trader import _enforce_real_client_consent  # noqa: E402


def _real_client():
    """非 OKXSimulatedClient 的占位对象，模拟实盘客户端注入。"""
    return SimpleNamespace(name="real_okx")


def test_simulated_client_passes_guard():
    # 默认构造路径：模拟客户端 → 守卫放行
    assert _enforce_real_client_consent(OKXSimulatedClient(), "evolution_only") is None


def test_real_client_without_consent_raises():
    with pytest.raises(RuntimeError):
        _enforce_real_client_consent(_real_client(), "evolution_only")


def test_real_client_all_authority_passes():
    # 显式 execution_authority=all 视为已授权（回滚通道）
    assert _enforce_real_client_consent(_real_client(), "all") is None


def test_real_client_enforce_env_passes():
    with patch.dict(_os.environ, {"EXECUTION_RIGHTS_ENFORCE": "1"}, clear=False):
        assert _enforce_real_client_consent(_real_client(), "evolution_only") is None


def test_real_client_evolution_tag_still_needs_consent():
    # 即使是 evolution 来源，实盘客户端也必须显式授权（防误实盘）
    with pytest.raises(RuntimeError):
        _enforce_real_client_consent(_real_client(), "evolution_only")
