# -*- coding: utf-8 -*-
"""memory_l4 测试统一夹具。

GR-F5 上线后 ``WashoutCaseLibrary.add`` 默认要求准入记录。本目录大量 KNN/分类器
测试用合成案例验证检索与训练逻辑，并不评估案例价值，因此统一放行写入；
**门禁本身**（缺失/拒绝/证据不足/真实 CLI）由
``1-ARCHITECTURE/dreamos/tests/test_case_admission.py`` 与
``test_case_library_admission.py`` 专门覆盖，生产默认路径不放行。
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _allow_synthetic_case_writes(monkeypatch):
    from dreamos.evolution import (
        pump_dump_reversal_case_library,
        washout_case_library,
        washout_reversal_case_library,
    )

    for module in (
        washout_case_library,
        washout_reversal_case_library,
        pump_dump_reversal_case_library,
    ):
        monkeypatch.setattr(
            module,
            "verify_admission",
            lambda record, **kwargs: {"verdict": "pass", "allowed": True},
        )
