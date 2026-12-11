"""contracts.py 契约测试：params_hash 稳定性 + 展示/训练隔离字段断言。"""

from __future__ import annotations

from dataclasses import replace

from dreambuddy_evolution.feature_layer import contracts as C
from dreambuddy_evolution.feature_layer.contracts import (
    AnchorSpec,
    FeatureDefinition,
    ScaleSpec,
    TransformSpec,
    VisualProjection,
    compute_params_hash,
    projection_has_formula_fields,
)


def _make_def(**overrides) -> FeatureDefinition:
    base = FeatureDefinition(
        feature_definition_id="fd-c1-funding-raw-ema20",
        feature_version="1",
        params_hash="",  # 由 compute 填
        asset_class="crypto",
        realization_id="crypto",
        metric_name="funding_rate",
        feature_family="C1",
        transform=TransformSpec(transform_type="identity"),
        anchor=AnchorSpec(anchor_type=C.ANCHOR_DYNAMIC, anchor_id="ema20", params={"window": 20}),
        scale=ScaleSpec(scale_type=C.SCALE_ROLLING_MAD, window=60, min_samples=30, ddof=1),
        source="okx_derivatives",
        sub_category="funding_rate_pct",
    )
    if overrides:
        base = replace(base, **overrides)
    return replace(base, params_hash=compute_params_hash(base))


def test_params_hash_stable_for_equal_definition():
    a = _make_def()
    b = _make_def()
    assert a.params_hash == b.params_hash == compute_params_hash(a)


def test_params_hash_changes_with_window():
    a = _make_def()
    b = _make_def(
        scale=ScaleSpec(scale_type=C.SCALE_ROLLING_MAD, window=90, min_samples=30, ddof=1)
    )
    assert a.params_hash != b.params_hash


def test_params_hash_changes_with_anchor_kind():
    a = _make_def()
    b = _make_def(
        anchor=AnchorSpec(
            anchor_type=C.ANCHOR_STRUCTURAL, anchor_id="zero", params={"constant": 0.0}
        )
    )
    assert a.params_hash != b.params_hash


def test_usage_scope_does_not_affect_params_hash():
    """展示/训练隔离：usage_scope 变化不改变 params_hash（同一物化序列可复用）。"""
    a = _make_def()
    b = _make_def(usage_scope=C.USAGE_RESEARCH_CANDIDATE)
    assert a.params_hash == b.params_hash
    assert a.usage_scope != b.usage_scope


def test_visual_projection_carries_no_formula_fields():
    proj = VisualProjection(
        projection_id="vp-1",
        mode="realtime_vintage",
        as_of=1_700_000_000,
        snapshot_id="snap-1",
        primary_feature_definition_id="fd-c1-funding-raw-ema20",
        visible_feature_definition_ids=["fd-c1-funding-raw-ema20"],
        selected_anchor_id="ema20",
    )
    assert projection_has_formula_fields(proj) == []


def test_projection_forbidden_field_detected():
    """若投影误携带 window，必须能被检测出（回归哨兵）。"""
    proj = VisualProjection(
        projection_id="vp-bad",
        mode="realtime_vintage",
        as_of=1,
        snapshot_id="s",
        primary_feature_definition_id="x",
    )
    # 直接注入禁用字段到 viewport 模拟违规
    proj.viewport["window"] = 20
    found = projection_has_formula_fields(proj)
    assert any("window" in f for f in found)


def test_materialized_point_scale_zero_keeps_deviation_none():
    """scale=0 时 deviation 为 None（不补 0）——契约层不强制，由物化器保证；此处只校验字段可空。"""
    pt = C.MaterializedPoint(
        feature_definition_id="fd",
        t=1,
        raw_value=0.0,
        transform_value=0.0,
        anchor_value=0.0,
        scale_value=0.0,
        absolute_deviation=0.0,
        deviation=None,
        percentile=None,
        duration=None,
        window=60,
        actual_samples=30,
        observed_mask=True,
        estimated_mask=False,
        stale_mask=False,
        status=C.STATUS_DEGENERATE,
        status_reason="scale_zero",
        observed_at=1,
        available_at=1,
        anchor_available_at=1,
    )
    assert pt.deviation is None
    assert pt.status == C.STATUS_DEGENERATE
