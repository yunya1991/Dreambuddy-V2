"""test_event_arbiter.py — A/B 裁决器 P0 纯函数（SPEC v0.2 R1–R11）。

覆盖：tier 门、重要事件低共识双拦、同源去重、冲突冻结、冻结上限、
半衰期衰减、到期剔除、方向单边拦截、缩量与平仓影子。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.event_arbiter import EventActionProposal, arbitrate

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _p(
    pid: str,
    *,
    cls: str = "A_calendar",
    tier: str = "tier1",
    action: str = "block_both",
    strength: float = 0.9,
    confidence: float = 0.8,
    identity: str | None = None,
    t0: datetime | None = None,
    half_life: float = 24.0,
    time_stop: float = 120.0,
    expires_at: datetime | None = None,
    tighten_only: bool = False,
    event_type: str = "cpi",
    bucket: str = "crypto_l1l2",
    threshold_on: float = 0.75,
    phase: str = "pre_event",
) -> EventActionProposal:
    return EventActionProposal(
        proposal_id=pid,
        event_identity=identity or pid,
        event_class=cls,
        tier=tier,
        event_type=event_type,
        asset_bucket=bucket,
        action=action,
        strength=strength,
        confidence=confidence,
        threshold_on=threshold_on,
        tighten_only=tighten_only,
        t0=t0 or NOW,
        half_life_h=half_life,
        time_stop_h=time_stop,
        expires_at=expires_at,
        phase=phase,
    )


def _arb(proposals, **kwargs):
    """固定 now，避免测试随墙钟漂移（半衰期/到期）。"""
    kwargs.setdefault("now", NOW)
    return arbitrate(proposals, **kwargs)


# ── R1：tier1 低共识仍可双边保护（不被 B 解除）────────────────────────


def test_r1_tier1_block_both_with_low_confidence():
    out = _arb([_p("A1", action="block_both", strength=0.0, confidence=0.05)])
    assert out["open_block"]["mode"] == "both"
    assert out["open_block"]["reason"] == "protected_both"
    assert "R1" in out["rules_fired"]


def test_r1_b_cannot_lift_tier1_protection():
    out = _arb(
        [
            _p("A1", action="block_both", strength=0.0, confidence=0.05),
            _p("B1", cls="B_news", action="block_short", strength=0.95, confidence=0.9),
        ]
    )
    assert out["open_block"]["mode"] == "both"
    assert out["open_block"]["reason"] == "protected_both"


# ── R2/R3/R4：冲突冻结 / 同向合并 ────────────────────────────────────


def test_r2_opposite_sides_freeze_both():
    out = _arb(
        [
            _p("A1", action="block_long", strength=0.85, confidence=0.8),
            _p("B1", cls="B_news", action="block_short", strength=0.85, confidence=0.8),
        ]
    )
    assert out["open_block"]["mode"] == "both"
    assert out["open_block"]["reason"] == "conflict_freeze"
    assert "R2" in out["rules_fired"]
    assert out["close"] == []  # 冻结不产平仓


def test_r3_same_allowed_side_is_not_conflict():
    out = _arb(
        [
            _p("A1", action="block_long", strength=0.85, confidence=0.8),
            _p("B1", cls="B_news", action="block_long", strength=0.85, confidence=0.8),
        ]
    )
    assert out["open_block"]["mode"] == "long"
    assert out["open_block"]["reason"] == "directional_block_long"


def test_r4_same_direction_merges():
    out = _arb(
        [
            _p("A1", action="block_short", strength=0.85, confidence=0.8),
            _p("B1", cls="B_news", action="block_short", strength=0.85, confidence=0.8),
        ]
    )
    assert out["open_block"]["mode"] == "short"
    assert out["open_block"]["reason"] == "directional_block_short"


# ── R5/R6/R7：阈值与降级 ────────────────────────────────────────────


def test_r5_low_confidence_tier2_only_tightens():
    out = _arb(
        [
            _p("A1", tier="tier2", action="block_both", strength=0.9, confidence=0.40),
            _p(
                "B1",
                cls="B_news",
                tier="tier2",
                action="block_short",
                strength=0.85,
                confidence=0.8,
            ),
        ]
    )
    assert out["open_block"]["mode"] == "short"
    assert out["dominant"] == "B1"


def test_r6_both_below_on_only_tighten():
    out = _arb(
        [
            _p("A1", action="block_long", strength=0.60, tighten_only=True),
            _p("B1", cls="B_news", tier="tier2", action="block_long", strength=0.60),
        ]
    )
    assert out["open_block"]["mode"] == "none"
    assert out["allowed"] == ["long", "short"]
    assert out["size_mult"] == pytest.approx(0.5)
    assert "R6" in out["rules_fired"]


def test_r7_b_single_source_below_on_tightens():
    out = _arb([_p("B1", cls="B_news", tier="tier2", action="block_long", strength=0.60)])
    assert out["open_block"]["mode"] == "none"
    assert out["size_mult"] == pytest.approx(0.75)


# ── R8/R9/R10/R11：过期 / 去重 / tier3 / 冻结上限 ───────────────────


def test_r8_expired_is_dropped():
    out = _arb([_p("A1", action="block_both", expires_at=NOW - timedelta(hours=1))])
    assert out["open_block"]["mode"] == "none"
    assert out["stats"]["expired"] == 1
    assert "R8" in out["rules_fired"]


def test_r9_same_identity_a_wins_b_evidence_only():
    out = _arb(
        [
            _p("A1", identity="cpi|crypto_l1l2|2026-11", action="block_long", strength=0.85),
            _p(
                "B1",
                cls="B_news",
                identity="cpi|crypto_l1l2|2026-11",
                action="block_short",
                strength=0.95,
            ),
        ]
    )
    assert out["open_block"]["mode"] == "long"  # 若不去重会 conflict_freeze→both
    assert out["stats"]["evidence_only"] == 1
    assert "R9" in out["rules_fired"]


def test_r10_tier3_block_both_is_downgraded():
    out = _arb([_p("A1", tier="tier3", action="block_both", strength=0.95, confidence=0.9)])
    assert out["open_block"]["mode"] == "none"
    assert out["stats"]["downgraded"] == 1
    assert "R10" in out["rules_fired"]
    assert out["size_mult"] == pytest.approx(0.75)


def test_r11_conflict_freeze_times_out():
    out = _arb(
        [
            _p("A1", action="block_long", strength=0.85),
            _p("B1", cls="B_news", action="block_short", strength=0.85),
        ],
        now=NOW,
        previous_freeze_since=NOW - timedelta(hours=25),
    )
    assert out["open_block"]["mode"] == "none"
    assert out["open_block"]["reason"] == "conflict_freeze_timeout"
    assert "R11" in out["rules_fired"]
    assert out["freeze_age_h"] == pytest.approx(25.0, abs=0.01)
    assert out["size_mult"] == pytest.approx(0.5)


# ── 衰减 / 时间半径 / 平仓影子 ──────────────────────────────────────


def test_strength_decays_below_off():
    out = _arb(
        [
            _p(
                "B1",
                cls="B_news",
                tier="tier2",
                action="block_long",
                strength=0.9,
                t0=NOW - timedelta(hours=24),
                half_life=12.0,
            )
        ]
    )
    assert out["open_block"]["mode"] == "none"
    assert out["size_mult"] == pytest.approx(1.0)


def test_expiry_derived_from_t0_and_time_stop():
    out = _arb(
        [_p("A1", action="block_long", strength=0.9, t0=NOW, time_stop=2.0)],
        now=NOW + timedelta(hours=3),
    )
    assert out["open_block"]["mode"] == "none"
    assert out["stats"]["expired"] == 1


def test_tier1_directional_low_confidence_falls_back_to_both():
    out = _arb([_p("A1", tier="tier1", action="block_long", strength=0.9, confidence=0.30)])
    assert out["open_block"]["mode"] == "both"
    assert out["open_block"]["reason"] == "protected_both"


def test_tier2_block_both_with_confidence_is_allowed():
    out = _arb([_p("A1", tier="tier2", action="block_both", strength=0.0, confidence=0.60)])
    assert out["open_block"]["mode"] == "both"


def test_close_is_shadow_and_does_not_block():
    out = _arb(
        [
            _p("A1", action="block_long", strength=0.85),
            _p("C1", action="close", strength=0.90, event_type="close"),
        ]
    )
    assert out["open_block"]["mode"] == "long"
    assert out["close"] == ["C1"]


def test_empty_proposals_is_none():
    out = _arb([])
    assert out["open_block"]["mode"] == "none"
    assert out["allowed"] == ["long", "short"]
    assert out["size_mult"] == pytest.approx(1.0)


def test_buckets_are_not_mixed_in_output():
    out = _arb(
        [
            _p("A1", bucket="crypto_l1l2", action="block_long", strength=0.9),
            _p("A2", bucket="us_index", action="block_short", strength=0.9),
        ]
    )
    # 跨桶不互相裁决：返回 by_bucket，顶层不把某桶封锁外溢
    assert out["open_block"]["reason"] == "multi_bucket_see_by_bucket"
    assert out["by_bucket"]["crypto_l1l2"]["open_block"]["mode"] == "long"
    assert out["by_bucket"]["us_index"]["open_block"]["mode"] == "short"
