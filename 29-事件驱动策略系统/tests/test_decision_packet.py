"""T3 验收：DecisionPacket v1（SPEC-20261224 §3.3 / PLAN §5）。

覆盖：R2 未落地 → abstain/0/none 三条件、诊断产物不得进方向通道、
promote 后 confirm 采纳 sem 方向（冲突只收缩不反转）、低于 τ_hi 否决、
sem 弃权、p_mag 表 join、结构化不变式（direction≠0 ⟹ sem_dir≠0）、
检索包证据链、同输入字节一致。
"""

from __future__ import annotations

import json

from event_driven.decision_packet import build_decision_packet

AS_OF = "2026-12-07T00:00:00+00:00"


def _target(
    *,
    case_id: str = "e1",
    event_type: str = "cpi",
    event_subtype: str | None = "cpi",
    bucket: str = "crypto_l1l2",
    surprise: float | None = 0.2,
) -> dict:
    return {
        "case_id": case_id,
        "event_type": event_type,
        "event_subtype": event_subtype,
        "release_at": "2026-12-10T13:30:00+00:00",
        "available_at": "2026-12-10T13:30:00+00:00",
        "bucket": bucket,
        "phase": "pre",
        "surprise": surprise,
        "meta": {"as_of": AS_OF},
    }


def _packet(*, sem=None, promoted: bool = False, p_mag=None, target=None, **kwargs) -> dict:
    return build_decision_packet(
        target or _target(),
        p_mag=p_mag,
        sem=sem,
        sem_promoted=promoted,
        tau_hi=0.5,
        **kwargs,
    )


def test_r2_missing_means_abstain():
    packet = _packet()
    assert packet["schema"] == "decision_packet.v1"
    assert packet["verdict"] == "abstain"
    assert packet["direction"] == 0
    assert packet["direction_source"] == "none"
    assert "r2_not_landed" in packet["degraded"]
    assert packet["degraded"], "禁止产出看起来完全正常的决策包"


def test_diagnostic_sem_ignored_until_promoted():
    sem = {"sem_dir": 1, "sem_conf": 0.6, "source": "r2_b2_diagnostic"}
    packet = _packet(sem=sem, promoted=False, p_mag=0.9)
    assert packet["verdict"] == "abstain"
    assert packet["direction"] == 0
    assert "r2_diagnostic_ignored" in packet["degraded"]


def test_confirm_adopts_sem_direction_and_shrinks_on_conflict():
    # cpi 超预期 → 矩阵 cpi_up 对 crypto 为 -2，与 sem_dir=+1 冲突：只收缩不反转
    sem = {"sem_dir": 1, "sem_conf": 0.6}
    packet = _packet(sem=sem, promoted=True, p_mag=0.8)
    assert packet["verdict"] == "confirm"
    assert packet["direction"] == 1
    assert packet["direction_source"] == "semantic"
    assert packet["matrix_consensus"]["sign"] == -2
    assert packet["confidence"] == 0.3
    assert "matrix_conflict_shrunk" in packet["degraded"]
    assert "r2_promotion_flag_manual" in packet["degraded"]


def test_veto_below_tau_hi():
    sem = {"sem_dir": -1, "sem_conf": 0.9}
    packet = _packet(sem=sem, promoted=True, p_mag=0.2)
    assert packet["verdict"] == "veto"
    assert packet["direction"] == 0
    assert "below_tau_hi" in packet["degraded"]
    assert packet["p_mag"]["gate"] == "rest"


def test_sem_abstain_keeps_direction_zero():
    packet = _packet(sem={"sem_dir": 0, "sem_conf": 0.4}, promoted=True, p_mag=0.9)
    assert packet["verdict"] == "abstain"
    assert packet["direction"] == 0
    assert "sem_abstained" in packet["degraded"]


def test_p_mag_table_join_and_gate():
    packet = build_decision_packet(
        _target(case_id="311248"),
        p_mag_table={"311248": {"p_mag_oof": 0.9}},
        sem={"sem_dir": 1, "sem_conf": 0.7},
        sem_promoted=True,
        tau_hi=0.5,
    )
    assert packet["p_mag"]["value"] == 0.9
    assert packet["p_mag"]["source"] == "table"
    assert packet["p_mag"]["gate"] == "vol_high"
    assert packet["verdict"] == "confirm"


def test_direction_never_without_sem_dir():
    scenarios = [
        _packet(),
        _packet(sem={"sem_dir": 0, "sem_conf": 0.5}, promoted=True, p_mag=0.9),
        _packet(sem={"sem_dir": -1, "sem_conf": 0.5}, promoted=True, p_mag=0.9),
        _packet(sem={"sem_dir": 1, "sem_conf": 0.2}, promoted=True, p_mag=0.1),
    ]
    for packet in scenarios:
        if packet["direction"] != 0:
            assert packet["sem"]["sem_dir"] != 0
            assert packet["verdict"] == "confirm"


def test_retrieval_evidence_link():
    retrieval = {
        "event_id": "e1",
        "as_of": AS_OF,
        "asset_frames": {
            "frames": [{"symbol": "BTC", "frame_id": "BTC@2026-12-10", "bucket": "crypto"}]
        },
        "text_evidence": {"n": 2, "hits": [{"body_available": True}, {"body_available": False}]},
        "degraded": ["missing_dim:pm_implied_bps"],
    }
    packet = _packet(retrieval=retrieval)
    assert packet["evidence"]["frame_ids"] == ["BTC@2026-12-10"]
    assert packet["evidence"]["text_hits"] == 2
    assert packet["evidence"]["bodies_available"] == 1
    assert "retrieval_missing" not in packet["degraded"]

    bare = _packet()
    assert bare["evidence"] is None
    assert "retrieval_missing" in bare["degraded"]


def test_packet_is_deterministic():
    first = _packet(sem={"sem_dir": 1, "sem_conf": 0.6}, promoted=True, p_mag=0.8)
    second = _packet(sem={"sem_dir": 1, "sem_conf": 0.6}, promoted=True, p_mag=0.8)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
