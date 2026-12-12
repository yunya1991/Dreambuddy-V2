"""T0 守护：面板注册表与 36 列交叉注意力矩阵解耦。

面板 extras（只展示/健康）必须：
  - 不出现在 CROSS_ATTENTION_FACTOR_METRICS；
  - candidate_eligible=False（即便锚是 dynamic）；
  - P0 清单宽度/顺序逐字节不变，mask 宽度不变。
"""

from __future__ import annotations

import hashlib
import json

import pytest

from dreambuddy_evolution.feature_layer import day_agg_registry as D
from dreambuddy_evolution.feature_layer import processing_registry as PR
from dreambuddy_evolution.feature_layer import registry as R

P0_COUNT = 36
# P0 清单冻结指纹：任何宽度/顺序/内容漂移都必须在这里暴露。
P0_SHA256 = "338a1d7fae515ec31c1e09a3df22470752bcd99c67d33f14552ae870382178ca"


def _digest(metrics: list[tuple]) -> str:
    payload = json.dumps([list(e) for e in metrics], ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def test_p0_metrics_frozen_width_and_order():
    p0 = R.load_p0_metrics()
    assert len(p0) == P0_COUNT
    assert _digest(p0) == P0_SHA256


def test_head_mask_width_unchanged():
    bridge = pytest.importorskip("dreambuddy_evolution.core.exogenous_data_bridge")
    mask = bridge.build_factor_head_mask()
    assert mask.shape[-1] == P0_COUNT


def test_extra_factor_is_visual_only_and_outside_matrix(monkeypatch):
    sub, metric, factor_name = "test_extra_sub", "test_extra_metric", "test_extra_factor"
    monkeypatch.setitem(
        D.DAY_AGGREGATION_REGISTRY,
        (sub, metric),
        D._s("1d", "last", "stock", "point_in_time", "index"),
    )
    monkeypatch.setitem(
        PR.PROCESSING_REGISTRY,
        factor_name,
        PR._p(
            factor_name, "none", "state", "btc_trailing_1d_log_return", 0.10, 10, "T0 测试假因子"
        ),
    )
    monkeypatch.setattr(R, "PANEL_EXTRA_FACTOR_METRICS", [(sub, metric, factor_name, "C2")])
    R.reset_cache_for_tests()
    try:
        names = {fd.metric_name for fd in R.list_definitions()}
        # days_to_fomc 无锚（NO_ANCHOR_FACTOR_NAMES）→ 不产生 definition，剔除后再比。
        p0_names = {e[2] for e in R.load_p0_metrics()} - R.NO_ANCHOR_FACTOR_NAMES
        assert names == p0_names | {factor_name}

        extras = R.definitions_for_factor(sub, metric)
        assert extras, "extra 因子必须出现在面板注册表"
        assert all(fd.input_schema["candidate_eligible"] is False for fd in extras)
        assert all(fd.usage_scope == "visual_only" for fd in extras)

        bridge = pytest.importorskip("dreambuddy_evolution.core.exogenous_data_bridge")
        matrix_names = {e[2] for e in bridge.CROSS_ATTENTION_FACTOR_METRICS}
        assert factor_name not in matrix_names
    finally:
        R.reset_cache_for_tests()


def test_torch_free_parity():
    """AST 兜底路径（无 torch）与 import 路径产出同一因子集合。"""
    import_names = {fd.metric_name for fd in R.list_definitions()}
    original = R.load_p0_metrics
    R.load_p0_metrics = R._load_p0_via_ast  # type: ignore[assignment]
    R.reset_cache_for_tests()
    try:
        ast_names = {fd.metric_name for fd in R.list_definitions()}
    finally:
        R.load_p0_metrics = original  # type: ignore[assignment]
        R.reset_cache_for_tests()
    assert ast_names == import_names
