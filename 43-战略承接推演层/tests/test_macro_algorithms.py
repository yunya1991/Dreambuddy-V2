# -*- coding: utf-8 -*-
"""E1：40 算法移植必须通过黄金向量（固定输入/输出，不一致阻塞合并）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.golden_vectors import assert_golden  # noqa: E402
from strategic_extension.macro_algorithms import (  # noqa: E402
    classify_change,
    clock_quadrant,
    latest_common_month,
    pct_rank,
    run_state_machine,
    yoy,
)

_SERIES = [
    ["2024-01", 5.00],
    ["2024-02", 5.00],
    ["2024-03", 5.50],
    ["2024-04", 5.60],
    ["2024-05", 5.40],
    ["2024-06", 5.00],
    ["2024-07", 4.60],
]
_IND = {f"2023-{m:02d}": 100 + m for m in range(1, 13)}
_IND.update({f"2024-{m:02d}": 103 + m for m in range(1, 13)})
_CPI = {f"2023-{m:02d}": 200 + 2 * m for m in range(1, 13)}
_CPI.update({f"2024-{m:02d}": 203 + 3.5 * m for m in range(1, 13)})


def test_classify_change_golden():
    for cur, prev in ((5.0, 4.9), (5.0, 4.5), (4.0, 4.5)):
        assert_golden(
            classify_change,
            "classify_change",
            {"cur": cur, "prev": prev},
            params_version="p1-real-cycle-v1.1",
        )


def test_run_state_machine_golden():
    assert_golden(
        run_state_machine,
        "run_state_machine",
        {"series": _SERIES},
        params_version="p1-real-cycle-v1.1",
    )


def test_pct_rank_golden():
    assert_golden(
        pct_rank,
        "pct_rank",
        {"history_values": [float(i) for i in range(30)], "current": 20.5},
        params_version="p3-meme-v1",
    )


def test_yoy_golden():
    assert_golden(yoy, "yoy", {"series": _IND, "month": "2024-06"}, params_version="p2-rotation-v1")


def test_latest_common_month_golden():
    assert_golden(
        latest_common_month,
        "latest_common_month",
        {"s1": _IND, "s2": _CPI},
        params_version="p2-rotation-v1",
    )


def test_clock_quadrant_golden():
    for growth, inflation in ((2.0, 3.0), (2.0, 2.0), (1.0, 3.0), (1.0, 2.0)):
        assert_golden(
            clock_quadrant,
            "clock_quadrant",
            {"growth": growth, "inflation": inflation},
            params_version="p2-rotation-v1",
        )
