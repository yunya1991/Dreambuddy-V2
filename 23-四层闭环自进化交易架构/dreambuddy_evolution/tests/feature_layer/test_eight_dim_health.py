"""八维健康端点后端测试（Task 6 / AC-6）。

TR-6.1: 返回 35 条记录，字段齐全。
TR-6.2: 元数据-only 路径（不调 build_eight_dim_payload 全量投影），冷启动 <2s。
TR-6.3: 与 overview 端点的因子 status 一致（同 as_of）。
TR-6.4: 见前端 types.ts 契约测试。
"""

from __future__ import annotations

import time

import pytest

from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import projection as P
from dreambuddy_evolution.feature_layer.panel_source import DEFAULT_PANEL_DB

DB = DEFAULT_PANEL_DB

# 健康矩阵每因子必须返回的字段（与 spec AC-6 / FR-6 对齐）
REQUIRED_FACTOR_FIELDS = {
    "dimension",
    "factor",
    "status",
    "unavailable_reason",
    "n_calendar_days",
    "coverage_ratio",
    "age_days",
    "pit_unsafe",
    "degenerate_ratio",
    "value_validation_status",
    "first",
    "last",
    "feature_method_id",
    "feature_role",
    "leader_asset",
    "unit",
    "native_frequency",
}


@pytest.fixture(scope="module")
def as_of():
    return P._panel_latest_timestamp(DB)


@pytest.fixture(scope="module")
def health(as_of):
    return P.build_eight_dim_health_matrix(DB, as_of=as_of)


def test_health_returns_35_records_and_fields(health):
    """TR-6.1: 35 条 P0 记录 + C2 扩容 8 条 extras = 43，HTTP 等价字段齐全。"""
    factors = health["factors"]
    assert len(factors) == 43, f"expected 43 factors, got {len(factors)}"
    for f in factors:
        missing = REQUIRED_FACTOR_FIELDS - set(f.keys())
        assert not missing, f"factor {f.get('factor')} missing fields: {missing}"
        assert f["status"] in {"available", "stale", "unavailable", "degenerate"}
        assert f["factor"]  # non-empty name


def test_health_does_not_call_full_projection(as_of, monkeypatch):
    """TR-6.2: 健康构建路径不得调用 build_eight_dim_payload（全量投影）。"""
    calls = {"n": 0}
    real = P.build_eight_dim_payload

    def _spy(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(P, "build_eight_dim_payload", _spy)
    P.build_eight_dim_health_matrix(DB, as_of=as_of)
    assert calls["n"] == 0, "health matrix must not trigger full projection"


def test_health_metadata_only_matches_full_status(as_of):
    """TR-6.3: health.status == overview.status 对每个因子（同 as_of）。

    同时验证 materialize_metadata_only 与 materialize_with_metadata 的 status
    完全一致（元数据-only 路径不改变可用性判定）。
    """
    from dreambuddy_evolution.core.dimension_mapping import EIGHT_DIMS
    from dreambuddy_evolution.feature_layer import registry as R

    overview = P.build_eight_dim_payload(DB, as_of=as_of)
    ov_status = {}
    for d in overview["dimensions"]:
        for f in d["factors"]:
            ov_status[f["factor_name"]] = f["status"]

    health = P.build_eight_dim_health_matrix(DB, as_of=as_of)
    health_status = {f["factor"]: f["status"] for f in health["factors"]}

    assert set(health_status) == set(ov_status), (
        f"factor set mismatch: only_health={set(health_status)-set(ov_status)} "
        f"only_overview={set(ov_status)-set(health_status)}"
    )
    mismatches = [
        (name, ov_status[name], health_status[name])
        for name in ov_status
        if ov_status[name] != health_status[name]
    ]
    assert not mismatches, f"status mismatch (overview vs health): {mismatches}"

    # 退化率：metadata-only 与全量物化精确一致（TR-6.3 隐含数据质量一致性）
    for dim in EIGHT_DIMS:
        seen = set()
        for fd in R.list_definitions(dimension=dim):
            key = (fd.input_schema["panel_sub_category"], fd.input_schema["panel_metric_name"])
            if key in seen:
                continue
            seen.add(key)
            all_fds = R.definitions_for_factor(key[0], key[1])
            primary = P._select_primary(all_fds)
            if primary is None:
                continue
            full = M.materialize_with_metadata(DB, primary, as_of=as_of, snapshot_id="t")
            meta_only = M.materialize_metadata_only(DB, primary, as_of=as_of, snapshot_id="t")
            assert full.metadata["status"] == meta_only.metadata["status"], key
            assert (
                abs(full.metadata["degenerate_ratio"] - meta_only.metadata["degenerate_ratio"])
                < 1e-9
            ), f"{key}: full={full.metadata['degenerate_ratio']} meta={meta_only.metadata['degenerate_ratio']}"
            assert full.metadata["n_calendar_days"] == meta_only.metadata["n_calendar_days"], key
            assert full.metadata["coverage_ratio"] == meta_only.metadata["coverage_ratio"], key
            assert full.metadata["pit_unsafe"] == meta_only.metadata["pit_unsafe"], key


def test_health_cold_start_under_2s(as_of):
    """TR-6.2: 本地冷启动 <2s（含 registry 构建；torch-free 路径）。

    若机器极慢导致偶发失败，可单独重跑；此测试守护性能回归。
    """
    # 清 registry 缓存模拟冷启动
    R = __import__(
        "dreambuddy_evolution.feature_layer.registry", fromlist=["reset_cache_for_tests"]
    )
    R.reset_cache_for_tests()
    t0 = time.perf_counter()
    P.build_eight_dim_health_matrix(DB, as_of=as_of)
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0, f"health cold start {elapsed:.3f}s >= 2.0s"
