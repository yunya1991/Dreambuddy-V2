"""跨资产证据特征（D-A11/D-A12/D-G04/D-E17）契约测试。

设计（2026-12-01）：
    * 现有 8 维 ev_* 之后**追加** 4 维跨资产特征，顺序不可插入；
    * 跨资产组由“空”改为 4 项能力，且启用全局截面（D-E17/D-G04）；
    * 缺失 / degraded / sample_n < min_n → 该维 0（FAIL-OPEN，不伪造）；
    * 特征只由 t0 之前的数据生成（沿用证据包 as_of 截断）。

RED 阶段：新特征名与映射尚不存在。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone
from types import SimpleNamespace

from event_driven import evidence_features as ef
from event_driven.event_evidence_pack import EvidenceItem

T0 = datetime(2026, 11, 20, tzinfo=timezone.utc)


def _item(capability: str, value, *, sample_n: int = 999, min_n: int = 30) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=f"{capability}-x",
        capability_id=capability,
        group="cross_asset",
        asset_class="crypto_l1l2",
        symbol="BTC",
        value=value,
        as_of=T0.isoformat(),
        sample_n=sample_n,
        min_n=min_n,
        degraded=False,
        degraded_reason=None,
    )


def _pack(items, asset_class: str = "crypto_l1l2"):
    cls = SimpleNamespace(asset_class=asset_class, evidence=list(items))
    return SimpleNamespace(classes=[cls])


def test_feature_names_append_cross_after_existing():
    names = ef.EVIDENCE_FEATURE_NAMES
    expected = (
        "ev_zscore",
        "ev_percentile",
        "ev_drawdown",
        "ev_cycle_power",
        "ev_car",
        "ev_cond_pct",
        "ev_vol_scale",
        "ev_usable_n",
        "ev_x_corr",
        "ev_x_best_corr",
        "ev_x_breadth",
        "ev_x_ret60",
        "ev_x_matrix_corr",
        "ev_x_dir_score",
        "ev_x_core_mom20",
    )
    assert names == expected


def test_cross_capabilities_enabled():
    caps = ef.EVIDENCE_CAPABILITIES[ef.GROUP_CROSS_ASSET]
    assert caps == ("D-A11", "D-A12", "D-G04", "D-E17")


def test_extract_maps_cross_items():
    pack = _pack(
        [
            _item("D-A11", 0.42),
            _item("D-A12", 0.61),
            _item("D-G04", 0.75),
            _item("D-E17", 0.12),
        ]
    )
    features = ef.extract_features(pack, asset_class="crypto_l1l2")
    assert features["ev_x_corr"] == 0.42
    assert features["ev_x_best_corr"] == 0.61
    assert features["ev_x_breadth"] == 0.75
    assert features["ev_x_ret60"] == 0.12
    # 原有 8 维仍存在且未污染
    assert features["ev_zscore"] == 0.0


def test_extract_degrades_short_sample_to_zero():
    pack = _pack([_item("D-A11", 0.9, sample_n=10, min_n=60)])
    features = ef.extract_features(pack, asset_class="crypto_l1l2")
    assert features["ev_x_corr"] == 0.0


def test_extract_missing_cross_is_zero():
    pack = _pack([_item("D-A05", 1.5)])
    features = ef.extract_features(pack, asset_class="crypto_l1l2")
    assert features["ev_x_corr"] == 0.0
    assert features["ev_x_best_corr"] == 0.0
    assert features["ev_x_breadth"] == 0.0
    assert features["ev_x_ret60"] == 0.0


def test_builder_requests_cross_and_global(monkeypatch):
    captured = {}

    def fake_pack(*args, **kwargs):
        captured.update(kwargs)
        return _pack(
            [
                _item("D-A11", 0.3),
                _item("D-A12", 0.5),
                _item("D-G04", 0.6),
                _item("D-E17", 0.1),
            ]
        )

    monkeypatch.setattr(ef, "build_evidence_pack", fake_pack)
    builder = ef.EvidenceFeatureBuilder(
        {"crypto_l1l2": [(T0, 100.0), (T0, 101.0)]},
        runner=lambda *a, **k: {},
    )
    features = builder.features("crypto_l1l2", T0, event_type="macro.cpi")

    assert captured["include_global_cross_asset"] is True
    caps = captured["capabilities"]
    assert caps[ef.GROUP_CROSS_ASSET] == ("D-A11", "D-A12", "D-G04", "D-E17")
    assert features["ev_x_corr"] == 0.3
