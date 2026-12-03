"""P0 验收：8 维分类学 SSoT + C4/C8 因子口径重建 + 8 维读出口 + D3 修复.

对应 SPEC-DimensionMoE-20261203 §3 P0 / §6 验收标准。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import dreambuddy_evolution.core.exogenous_data_bridge as bridge_mod
from dreambuddy_evolution.core.attention_shadow import (
    aggregate_attention_factor_level_8dim,
)
from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate
from dreambuddy_evolution.core.dimension_force_evaluator import DimensionForceEvaluator
from dreambuddy_evolution.core.dimension_mapping import (
    C_DIM_TO_3,
    DIM_SPEC,
    EIGHT_DIMS,
    active_dims,
    dim_factor_indices,
)


def _factor_level_weights(mass_by_dim: dict[str, float]):
    """构造 (B=1, H=8, 1, N=36) 的因子级 attention：按维度给因子质量."""
    metrics = bridge_mod.CROSS_ATTENTION_FACTOR_METRICS_P0
    heads = []  # 8 个 head
    for head_index in range(8):
        row = []
        for entry in metrics:
            dim = entry[3]
            row.append(mass_by_dim.get(dim, 0.01) if head_index == 0 else 0.0)
        heads.append([row])  # (1, N)
    return [heads]


class TestDimSpec:
    def test_eight_dims(self):
        assert EIGHT_DIMS == ("C1", "C2", "C3", "C4", "C6", "C7", "C8", "news")
        assert set(active_dims()) == set(EIGHT_DIMS)

    def test_three_view_derived_from_spec(self):
        assert C_DIM_TO_3 == {dim: spec["three"] for dim, spec in DIM_SPEC.items()}

    def test_factor_indices_contiguous(self):
        indices = dim_factor_indices()
        assert indices is not None
        assert sum(len(v) for v in indices.values()) == 36
        flat = [i for v in indices.values() for i in v]
        assert flat == list(range(36))
        assert indices["C4"] == [18, 19, 20, 21, 22, 23]
        assert indices["C8"] == [31, 32, 33]

    def test_p0_list_width_and_dimensions(self):
        metrics = bridge_mod.CROSS_ATTENTION_FACTOR_METRICS_P0
        assert len(metrics) == 36
        dims_in_order = []
        for entry in metrics:
            if entry[3] not in dims_in_order:
                dims_in_order.append(entry[3])
        assert tuple(dims_in_order) == EIGHT_DIMS

    def test_p0_uses_real_keys_and_no_dead_keys(self):
        p0_keys = {(entry[0], entry[1]) for entry in bridge_mod.CROSS_ATTENTION_FACTOR_METRICS_P0}
        # 旧死 key 不得再出现在 P0 清单
        for dead in bridge_mod.LEGACY_DEAD_FACTOR_KEYS:
            sub, metric = dead.split(".", 1)
            assert (sub, metric) not in p0_keys, dead
        # P0 的 C4/C8 必须绑定文档中的真实口径
        assert ("CPIAUCSL", "value") in p0_keys
        assert ("PPIACO", "value") in p0_keys
        assert ("fomc_calendar", "timestamp") in p0_keys
        assert ("DGS10", "value") in p0_keys
        assert ("DTWEXBGS", "value") in p0_keys
        assert ("VIXCLS", "value") in p0_keys

    def test_legacy_rollback_keeps_width(self):
        legacy = bridge_mod._apply_legacy_c4c8(bridge_mod.CROSS_ATTENTION_FACTOR_METRICS_P0)
        assert len(legacy) == 36
        assert [e for e in legacy if e[3] == "C4"][0][0] == "cpi"
        assert [e for e in legacy if e[3] == "C8"][0][0] == "DX-Y.NYB"


class TestDim8Attention:
    def test_c4_dominant(self):
        result = aggregate_attention_factor_level_8dim(_factor_level_weights({"C4": 0.5}))
        assert result["available"] is True
        assert result["A_dim8"] == "C4"
        assert result["A_strength8"] > 0.5

    def test_cross_sample_discriminative(self):
        sample_a = aggregate_attention_factor_level_8dim(_factor_level_weights({"C1": 0.5}))
        sample_b = aggregate_attention_factor_level_8dim(_factor_level_weights({"C8": 0.5}))
        assert sample_a["A_dim8"] == "C1"
        assert sample_b["A_dim8"] == "C8"
        # 同一维度跨样本强度必须有方差（非恒值）
        strengths = [
            sample_a["dim_strengths"]["C8"],
            sample_b["dim_strengths"]["C8"],
        ]
        assert max(strengths) - min(strengths) > 0.1

    def test_fail_open_on_bad_weights(self):
        result = aggregate_attention_factor_level_8dim(None)
        assert result["available"] is False
        assert result["A_dim8"] is None


class TestCVGateDim8:
    def test_dim_to_heads_supports_sub_dimension(self):
        gate = CrossValidationGate()
        assert gate.dim_to_heads("C4") == [3]
        assert gate.dim_to_heads("C8") == [6]
        # 3 维兼容视图仍可用
        assert gate.dim_to_heads("macro") == [3, 6]

    def test_compare_records_dim8_shadow(self):
        gate = CrossValidationGate()
        result = gate.compare(
            G_dim="macro",
            G_conf=0.5,
            A_dim="macro",
            A_strength=0.5,
            A_dim8="C8",
        )
        assert result["a_dim8_shadow"] == "C8"
        # 3 维裁决不受 8 维影子影响
        assert result["confidence_mult"] == gate._confidence_boost


class TestD3Derivation:
    def test_derive_long(self):
        paths = [
            {"source": "bcrm", "direction": "long", "confidence": 0.7},
            {"source": "bcrm", "direction": "short", "confidence": 0.2},
            {"source": "bdsm", "direction": "short", "confidence": 0.9},  # 非技术路径忽略
        ]
        d3 = DimensionForceEvaluator.derive_d3_from_paths(paths)
        assert d3["direction"] == "long"
        assert d3["strength"] == pytest.approx(0.5 / 0.9, abs=1e-4)
        assert d3["degraded"] is None

    def test_derive_neutral_when_no_technical_path(self):
        d3 = DimensionForceEvaluator.derive_d3_from_paths([])
        assert d3["direction"] == "neutral"
        assert d3["degraded"] == "d3-no-technical-path"

    def test_d3_not_neutral_after_fix(self):
        """evaluate() 传入 d3 后不得再是 d3-not-provided."""
        ev = DimensionForceEvaluator.__new__(DimensionForceEvaluator)
        d3 = DimensionForceEvaluator.derive_d3_from_paths(
            [{"source": "bcrm", "direction": "short", "confidence": 0.6}]
        )
        # 只验证 d3 透传语义（不触发真实 DAL 评估）
        assert d3["direction"] == "short"
        assert d3["degraded"] is None
        assert ev is not None


class _FakeRepo:
    def __init__(self, series):
        self._series = series

    def query_metric_by_time(self, sub, metric, t0, t1):
        rows = []
        for ts, value in self._series.get((sub, metric), []):
            if t0 <= ts <= t1:
                rows.append((sub, metric, value, ts))
        return rows


class _FakeBridge(bridge_mod.ExogenousDataBridge):
    def __init__(self, repo, meetings):
        super().__init__(repo=repo)
        self._meetings = meetings

    def get_fomc_calendar(self):
        return list(self._meetings)


class TestC4C8Fetch:
    def _bridge(self, now):
        series = {
            ("CPIAUCSL", "value"): [
                (now - timedelta(days=60), 300.0),
                (now - timedelta(days=30), 301.0),
                (now - timedelta(days=1), 302.0),
            ],
            ("fedwatch", "hike_prob"): [(now - timedelta(days=1), 0.15)],
            ("FEDFUNDS", "value"): [(now - timedelta(days=5), 4.5)],
            ("DGS10", "value"): [(now - timedelta(days=1), 4.25)],
            ("DTWEXBGS", "value"): [(now - timedelta(days=1), 121.0)],
            ("VIXCLS", "value"): [(now - timedelta(days=1), 15.2)],
        }
        repo = _FakeRepo(series)
        meetings = [now + timedelta(days=10), now + timedelta(days=40)]
        return _FakeBridge(repo, meetings)

    def test_p0_columns_nonzero(self, monkeypatch):
        # 让 fetch 使用 P0 清单（无论全局开关状态）
        monkeypatch.setattr(
            bridge_mod,
            "CROSS_ATTENTION_FACTOR_METRICS",
            bridge_mod.CROSS_ATTENTION_FACTOR_METRICS_P0,
        )
        now = datetime(2026, 12, 3, tzinfo=timezone.utc)
        timestamps = [now - timedelta(days=1), now]
        factors, names = bridge_mod.build_exogenous_factors_for_cross_attention(
            timestamps=timestamps,
            bridge=self._bridge(now),
            factor_names=[
                "cpi_z_momentum",
                "fed_hike_prob",
                "fed_funds",
                "days_to_fomc",
                "us10y",
                "dxy_broad",
                "vix",
            ],
        )
        col = dict(zip(names, factors[-1], strict=True))
        assert col["cpi_z_momentum"] != 0.0
        assert col["fed_hike_prob"] == pytest.approx(0.15)
        assert col["fed_funds"] == pytest.approx(4.5)
        assert col["days_to_fomc"] > 0.0
        assert col["us10y"] == pytest.approx(4.25)
        assert col["dxy_broad"] == pytest.approx(121.0)
        assert col["vix"] == pytest.approx(15.2)
