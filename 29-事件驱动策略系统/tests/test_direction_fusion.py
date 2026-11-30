"""direction_fusion 单元测试（SPEC-29 §5.6 三方融合规则）。"""

from __future__ import annotations

from event_driven.direction_fusion import fuse, fuse_from_pack

CLASS = "crypto_l1l2"


def _stat(score, *, usable=True, degraded=False):
    return {
        "asset_class": CLASS,
        "score": score,
        "direction": "long" if score > 0 else "short" if score < 0 else "neutral",
        "strength": abs(score),
        "usable": usable,
        "degraded": degraded,
    }


def _llm(signed=None, *, used=True, abstain=False):
    per_class = {}
    if signed is not None:
        per_class[CLASS] = {"asset_class": CLASS, "signed": signed, "abstain": abstain}
    return {"used": used, "per_class": per_class, "reason": "ok"}


def test_three_way_weights_and_agreement_bonus():
    fused = fuse({CLASS: 0.6}, {CLASS: _stat(0.5)}, _llm(0.6))[CLASS]
    # 0.4*0.6 + 0.4*0.5 + 0.2*0.6 = 0.56；一致 +0.05
    assert fused["score"] == 0.61
    assert fused["llm_used"] is True
    assert fused["conflict"] is False


def test_llm_conflict_zeroes_weight():
    fused = fuse({CLASS: 0.4}, {CLASS: _stat(0.5)}, _llm(-0.3))[CLASS]
    # |−0.3−0.5|>0.25 且符号相反 → 0.5*0.4+0.5*0.5
    assert fused["score"] == 0.45
    assert fused["llm_zeroed"] is True


def test_llm_abstain_falls_back_to_half_half():
    fused = fuse({CLASS: 0.4}, {CLASS: _stat(0.5)}, _llm(0.9, abstain=True))[CLASS]
    assert fused["score"] == 0.45
    assert fused["llm_used"] is False


def test_llm_unused_falls_back_to_half_half():
    fused = fuse({CLASS: 0.4}, {CLASS: _stat(0.5)}, _llm(None))[CLASS]
    assert fused["score"] == 0.45


def test_stat_unusable_uses_matrix_only():
    fused = fuse({CLASS: 0.6}, {CLASS: _stat(0.5, usable=False)}, _llm(0.6))[CLASS]
    assert fused["score"] == 0.6
    assert fused["degraded"] is True


def test_strong_matrix_stat_conflict_is_neutral():
    fused = fuse({CLASS: -0.8}, {CLASS: _stat(0.8)}, _llm(0.8))[CLASS]
    assert fused["conflict"] is True
    assert fused["score"] == 0.0
    assert fused["direction"] == "neutral"


def test_llm_influence_capped_by_stat():
    fused = fuse({CLASS: 1.0}, {CLASS: _stat(0.0)}, _llm(1.0))[CLASS]
    # 0.4+0+0.2=0.6，但限幅到 S_stat±0.20 → 0.2
    assert fused["score"] == 0.2


def test_fuse_from_pack_uses_stat_baseline():
    pack = {
        "classes": [
            {
                "asset_class": CLASS,
                "evidence": [
                    {"capability_id": "D-E04", "value": 0.02, "degraded": False},
                    {"capability_id": "D-G23", "value": 2.0, "degraded": False},
                    {"capability_id": "D-E02", "value": 0.6, "degraded": False},
                    {"capability_id": "D-A05", "value": -1.0, "degraded": False},
                ],
            }
        ]
    }
    fused = fuse_from_pack({CLASS: 0.4}, pack, _llm(None))[CLASS]
    assert fused["strength"] > 0
    assert fused["direction"] == "long"
