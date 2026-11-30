# -*- coding: utf-8 -*-
"""SPEC-54e §4.8.4 / AC11：L1 能力缺口可被 D2-B 生成方案（类型已注册）。"""

from __future__ import annotations

import inspect
import os
import sys

_MODULE_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_EMERGENCE_ROOT = os.path.abspath(os.path.join(_MODULE_ROOT, "..", "48-涌现架构"))
for _p in (_MODULE_ROOT, _EMERGENCE_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from experiments.d2b_engineering.generator import generate  # noqa: E402
from l1agg.gaps import build_gap  # noqa: E402


def _gap():
    return build_gap(
        question="帮我做个组合再平衡",
        l1_reason="l1_no_executor",
        intent_guess="portfolio_rebalance",
    )


def test_missing_capability_registered_in_d2b_types():
    import asil.d2b_adapter as adapter

    assert "missing_capability" in adapter.D2B_TYPES


def test_generator_produces_l1_executor_plan():
    gap = _gap()
    plan = generate(gap)
    assert plan.gap_type == "missing_capability"
    assert "capability_portfolio_rebalance" in plan.module_name
    assert len(plan.steps) == 5
    assert plan.dependencies
    assert plan.code_skeleton and "build_l1_executor" in plan.code_skeleton


def test_generator_evidence_is_dict_consumable():
    # evidence 必须是 dict（generator 用 evidence.get 消费），否则会降级 keep_open
    gap = _gap()
    assert isinstance(gap["evidence"], dict)
    src = inspect.getsource(generate)
    assert "evidence.get" in src
