"""stat_baseline 单元测试（SPEC-29 §5.6 统计基线公式）。"""

from __future__ import annotations

import math

from event_driven.stat_baseline import build_stat_baselines, compute_stat_score


def _ev(capability, value, degraded=False):
    return {
        "evidence_id": f"EV-1:{capability}",
        "capability_id": capability,
        "value": value,
        "degraded": degraded,
    }


def test_formula_matches_spec():
    score = compute_stat_score(
        [_ev("D-E04", 0.02), _ev("D-G23", 2.0), _ev("D-E02", 0.6), _ev("D-A05", -1.0)]
    )
    expected = 0.5 * math.tanh(1.0) + 0.3 * (0.6 - 0.5) * 2 + 0.2 * (1.0 / 2.0)
    assert abs(score["score"] - round(expected, 6)) < 1e-9
    assert score["usable"] is True
    assert score["direction"] == "long"
    assert score["strength"] == round(abs(expected), 6)


def test_negative_car_flips_sign():
    score = compute_stat_score(
        [_ev("D-E04", -0.02), _ev("D-G23", 2.0), _ev("D-E02", 0.4), _ev("D-A05", 1.0)]
    )
    assert score["score"] < 0
    assert score["direction"] == "short"


def test_missing_car_or_t_is_unusable():
    score = compute_stat_score([_ev("D-E04", 0.02), _ev("D-E02", 0.6), _ev("D-A05", 0.0)])
    assert score["usable"] is False
    assert score["degraded"] is True
    assert "car_t" in score["missing"]


def test_missing_forward_terms_degrade_but_still_usable():
    score = compute_stat_score([_ev("D-E04", 0.02), _ev("D-G23", 2.0)])
    assert score["usable"] is True
    assert score["degraded"] is True
    assert "pct_forward_5d" in score["missing"]
    assert "zscore_20d" in score["missing"]


def test_evidence_degraded_flag_propagates():
    score = compute_stat_score(
        [
            _ev("D-E04", 0.02),
            _ev("D-G23", 2.0, degraded=True),
            _ev("D-E02", 0.5),
            _ev("D-A05", 0.0),
        ]
    )
    assert score["degraded"] is True


def test_score_is_clipped():
    score = compute_stat_score(
        [_ev("D-E04", 0.5), _ev("D-G23", 100.0), _ev("D-E02", 1.0), _ev("D-A05", -100.0)]
    )
    assert score["score"] == 1.0


def test_components_exposed_for_weight_fitting():
    """P1-9：输出未加权归一化因子贡献，供 fit_stat_weights 拟合。"""
    score = compute_stat_score(
        [_ev("D-E04", 0.02), _ev("D-G23", 2.0), _ev("D-E02", 0.6), _ev("D-A05", -1.0)]
    )
    components = score["components"]
    assert abs(components["car"] - math.tanh(1.0)) < 1e-7
    assert abs(components["pct_forward"] - 0.2) < 1e-7
    assert abs(components["zscore"] - 0.5) < 1e-7
    # 加权和仍等于原始 score（口径不变）
    weighted = (
        0.5 * components["car"] + 0.3 * components["pct_forward"] + 0.2 * components["zscore"]
    )
    assert abs(round(weighted, 6) - score["score"]) < 1e-6


def test_unusable_has_empty_components():
    score = compute_stat_score([_ev("D-E04", 0.02)])
    assert score["usable"] is False
    assert score["components"] == {}


def test_build_from_pack_covers_all_classes():
    pack = {
        "classes": [
            {
                "asset_class": "crypto_l1l2",
                "evidence": [
                    _ev("D-E04", 0.02),
                    _ev("D-G23", 2.0),
                    _ev("D-E02", 0.6),
                    _ev("D-A05", -1.0),
                ],
            },
            {"asset_class": "energy", "evidence": []},
        ]
    }
    out = build_stat_baselines(pack)
    assert out["crypto_l1l2"]["usable"] is True
    assert out["energy"]["usable"] is False
