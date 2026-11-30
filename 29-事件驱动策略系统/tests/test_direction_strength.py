"""P0-2 验收测试：direction_strength 模块（SPEC-29 §5.2 / §5.3 / §9 P0-2 行）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from event_driven.direction_strength import (
    DEFAULT_OFF,
    DEFAULT_ON,
    DirectionStrength,
    TrackSignal,
    fuse,
    handoff_weight,
    news_dim_value,
    pulse_strength,
)

NOW = datetime(2026, 11, 30, 9, 0, 0, tzinfo=timezone.utc)


def _t(direction: str, strength: float) -> SimpleNamespace:
    return SimpleNamespace(direction=direction, strength=strength)


def _t_ids(direction: str, strength: float, event_ids=()) -> SimpleNamespace:
    return SimpleNamespace(direction=direction, strength=strength, event_ids=tuple(event_ids))


def _targets(*items):
    return {cls: _t(direction, strength) for cls, direction, strength in items}


# ------------------------------------------------------------------
# 脉冲衰减 S_c(t) = S0 * 0.5 ** (t / half_life)
# ------------------------------------------------------------------
class TestPulseStrength:
    def test_no_decay_at_zero_elapsed(self):
        assert pulse_strength(0.8, 0.0) == pytest.approx(0.8)

    def test_24h_equals_half(self):
        """验收：S(24h) = S0 / 2（half_life=24 默认）。"""
        assert pulse_strength(0.8, 24.0) == pytest.approx(0.4)

    def test_48h_equals_quarter(self):
        assert pulse_strength(0.8, 48.0) == pytest.approx(0.2)

    def test_zero_s0_stays_zero(self):
        assert pulse_strength(0.0, 12.0) == 0.0

    def test_negative_elapsed_no_decay(self):
        assert pulse_strength(0.8, -1.0) == pytest.approx(0.8)

    def test_strength_clamped_to_unit(self):
        assert 0.0 <= pulse_strength(0.99, 1.0) <= 1.0


# ------------------------------------------------------------------
# 交接权重 w_shock = clip((s - off)/(on - off), 0, 1)
# ------------------------------------------------------------------
class TestHandoffWeight:
    def test_off_boundary_is_zero(self):
        assert handoff_weight(DEFAULT_OFF) == pytest.approx(0.0)

    def test_on_boundary_is_one(self):
        assert handoff_weight(DEFAULT_ON) == pytest.approx(1.0)

    def test_below_off_clamped_zero(self):
        assert handoff_weight(0.4) == 0.0

    def test_above_on_clamped_one(self):
        assert handoff_weight(0.95) == 1.0

    def test_midpoint_is_half(self):
        mid = (DEFAULT_ON + DEFAULT_OFF) / 2.0
        assert handoff_weight(mid) == pytest.approx(0.5)


# ------------------------------------------------------------------
# 宏观 news 维：acute → 0.5；residual → 吃满情绪
# ------------------------------------------------------------------
class TestNewsDim:
    def test_acute_is_neutral(self):
        """验收：acute 期间宏观 news 维恒为 0.5（不重复计权）。"""
        assert news_dim_value(0.95, 1.0) == pytest.approx(0.5)

    def test_residual_absorbs_full_sentiment(self):
        """验收：S<0.55 时宏观 news 维 = 完整情绪。"""
        assert news_dim_value(0.9, 0.0) == pytest.approx(0.9)
        assert news_dim_value(0.2, 0.0) == pytest.approx(0.2)

    def test_partial_handoff(self):
        assert news_dim_value(0.9, 0.5) == pytest.approx(0.7)


# ------------------------------------------------------------------
# 双轨融合
# ------------------------------------------------------------------
class TestFuse:
    def test_same_direction_merges_with_bonus(self):
        """验收：同向合并 1-(1-Sm)(1-Sn)+0.05。"""
        sig = fuse(TrackSignal(True, "long", 0.8), TrackSignal(True, "long", 0.8))
        # 1 - 0.2*0.2 + 0.05 = 1.01 → clip 1.0
        assert sig.direction == "long"
        assert sig.strength == pytest.approx(1.0)
        assert sig.conflict is False

    def test_opposite_penalized_and_conflict_when_both_high(self):
        """验收：反向 ×0.80；两轨均 ≥0.75 → conflict。"""
        sig = fuse(TrackSignal(True, "short", 0.8), TrackSignal(True, "long", 0.8))
        assert sig.strength == pytest.approx(0.64)  # max(0.8,0.8)*0.8
        assert sig.conflict is True
        assert sig.direction == "neutral"

    def test_opposite_no_conflict_when_one_below_on(self):
        sig = fuse(TrackSignal(True, "short", 0.8), TrackSignal(True, "long", 0.6))
        assert sig.conflict is False
        assert sig.strength == pytest.approx(0.64)
        assert sig.direction == "short"  # 强轨方向

    def test_single_news_track(self):
        sig = fuse(TrackSignal(True, "short", 0.7), TrackSignal(False))
        assert sig.direction == "short"
        assert sig.strength == pytest.approx(0.7)

    def test_single_macro_track(self):
        sig = fuse(TrackSignal(False), TrackSignal(True, "long", 0.7))
        assert sig.direction == "long"
        assert sig.strength == pytest.approx(0.7)

    def test_no_track_is_neutral(self):
        sig = fuse(TrackSignal(False), TrackSignal(False))
        assert sig.direction == "neutral"
        assert sig.strength == 0.0

    def test_unavailable_news_with_strong_macro(self):
        sig = fuse(TrackSignal(True, "neutral", 0.0), TrackSignal(True, "long", 0.9))
        assert sig.direction == "long"


# ------------------------------------------------------------------
# 滞回状态机 + 阈值边界 + MIN_HOLD / MAX_HOLD
# ------------------------------------------------------------------
class TestEvaluator:
    def _eval(self, targets, *, macro=None, previous=None, now=NOW):
        return DirectionStrength().evaluate(targets, macro_view=macro, previous=previous, now=now)

    def test_threshold_boundary_749_inactive(self):
        """验收：阈值边界 0.749 不触发。"""
        ev = self._eval(_targets(("us_stock", "long", 0.749)))
        assert ev.state == "inactive"

    def test_threshold_boundary_750_active(self):
        """验收：阈值边界 0.750 触发。"""
        ev = self._eval(_targets(("us_stock", "long", 0.750)))
        assert ev.state == "active"

    def test_hold_hysteresis_between_off_and_on(self):
        prev = {
            "state": "active",
            "updated_at": NOW.isoformat(),
            "active_since": NOW.isoformat(),
            "active_direction": "long",
            "targets": [],
        }
        ev = self._eval(
            _targets(("us_stock", "long", 0.6)),
            previous=prev,
            now=NOW + timedelta(minutes=5),
        )
        assert ev.state == "hold"

    def test_min_hold_prevents_exit(self):
        """验收：最短保持 —— 30min 内瞬时回落不退出。"""
        prev = {
            "state": "active",
            "updated_at": NOW.isoformat(),
            "active_since": NOW.isoformat(),
            "active_direction": "long",
            "targets": [
                {
                    "asset_class": "us_stock",
                    "direction": "long",
                    "pulse": {"elapsed_h": 0.0},
                }
            ],
        }
        ev = self._eval(
            _targets(("us_stock", "long", 0.4)),
            previous=prev,
            now=NOW + timedelta(minutes=10),
        )
        assert ev.state == "active"

    def test_min_hold_expired_exits(self):
        prev = {
            "state": "active",
            "updated_at": NOW.isoformat(),
            "active_since": NOW.isoformat(),
            "active_direction": "long",
            "targets": [],
        }
        ev = self._eval(
            _targets(("us_stock", "long", 0.4)),
            previous=prev,
            now=NOW + timedelta(minutes=40),
        )
        assert ev.state == "inactive"

    def test_max_hold_forces_reeval_below_on(self):
        """验收：6h 复评 —— 超过 6h 需重新 ≥on 才保持。"""
        prev = {
            "state": "active",
            "updated_at": NOW.isoformat(),
            "active_since": NOW.isoformat(),
            "active_direction": "long",
            "targets": [],
        }
        ev = self._eval(
            _targets(("us_stock", "long", 0.6)),
            previous=prev,
            now=NOW + timedelta(hours=7),
        )
        assert ev.state == "inactive"

    def test_max_hold_keeps_active_if_above_on(self):
        prev = {
            "state": "active",
            "updated_at": NOW.isoformat(),
            "active_since": NOW.isoformat(),
            "active_direction": "long",
            "targets": [],
        }
        ev = self._eval(
            _targets(("us_stock", "long", 0.8)),
            previous=prev,
            now=NOW + timedelta(hours=7),
        )
        assert ev.state == "active"

    def test_direction_flip_exits_streak(self):
        prev = {
            "state": "active",
            "updated_at": NOW.isoformat(),
            "active_since": NOW.isoformat(),
            "active_direction": "long",
            "targets": [],
        }
        ev = self._eval(
            _targets(("us_stock", "short", 0.95)),
            previous=prev,
            now=NOW + timedelta(minutes=5),
        )
        # 方向翻转：上一 streak 结束；0.95 ≥ on 会开新 streak → active
        assert ev.state == "active"
        assert ev.active_direction == "short"

    def test_conflict_state_when_tracks_disagree_strongly(self):
        """验收：反向双高 → conflict，不产生目标。"""
        ev = self._eval(
            _targets(("us_stock", "short", 0.85)),
            macro={"us_stock": TrackSignal(True, "long", 0.85)},
        )
        assert ev.state == "conflict"
        assert len(ev.classes) == 0

    def test_macro_fusion_boosts_to_active(self):
        """新闻 0.7 单独 < on 不触发；宏观同向 0.7 融合后 → active。"""
        ev_news_only = self._eval(_targets(("us_stock", "long", 0.7)))
        assert ev_news_only.state == "inactive"
        ev = self._eval(
            _targets(("us_stock", "long", 0.7)),
            macro={"us_stock": TrackSignal(True, "long", 0.7)},
        )
        assert ev.state == "active"
        assert ev.max_strength >= DEFAULT_ON

    def test_components_macro_unavailable_by_default(self):
        ev = self._eval(_targets(("us_stock", "long", 0.8)))
        assert ev.macro["available"] is False
        assert ev.macro["strength"] == 0.0

    def test_active_since_persisted(self):
        ev = self._eval(_targets(("us_stock", "long", 0.8)), now=NOW)
        assert ev.active_since == NOW.isoformat()
        assert ev.active_direction == "long"

    def test_active_since_cleared_on_inactive(self):
        ev = self._eval(_targets(("us_stock", "long", 0.3)))
        assert ev.active_since is None
        assert ev.active_direction is None

    def test_elapsed_hours_accumulate_across_ticks(self):
        prev = {
            "state": "active",
            "updated_at": NOW.isoformat(),
            "active_since": NOW.isoformat(),
            "active_direction": "long",
            "targets": [
                {
                    "asset_class": "us_stock",
                    "direction": "long",
                    "pulse": {"elapsed_h": 1.0},
                }
            ],
        }
        ev = self._eval(
            _targets(("us_stock", "long", 0.8)),
            previous=prev,
            now=NOW + timedelta(hours=1),
        )
        assert ev.classes[0].elapsed_h == pytest.approx(2.0)

    def test_decay_excludes_target_after_24h(self):
        """验收：S(24h)=S0/2，0.8 → 0.4 < off 被排除（streak 已超 MIN_HOLD）。"""
        start = NOW - timedelta(hours=24)
        prev = {
            "state": "active",
            "updated_at": start.isoformat(),
            "active_since": start.isoformat(),
            "active_direction": "long",
            "targets": [
                {
                    "asset_class": "us_stock",
                    "direction": "long",
                    "pulse": {"elapsed_h": 0.0},
                }
            ],
        }
        ev = self._eval(
            _targets(("us_stock", "long", 0.8)),
            previous=prev,
            now=NOW,  # dt=24h → elapsed 累积到 24h
        )
        assert ev.state == "inactive"
        assert ev.max_strength == 0.0

    def test_neutral_target_excluded(self):
        ev = self._eval(_targets(("us_stock", "neutral", 0.95)))
        assert ev.state == "inactive"

    def test_reason_for_active(self):
        ev = self._eval(_targets(("us_stock", "long", 0.8)))
        assert "on" in ev.reason

    def test_empty_targets_inactive(self):
        ev = self._eval({})
        assert ev.state == "inactive"
        assert ev.classes == ()


# ------------------------------------------------------------------
# 脉冲刷新：t = 距最近事件时间（SPEC §5.2），新 event_id 到来即重置
# ------------------------------------------------------------------
class TestEventRefresh:
    def _prev(self, elapsed_h: float, event_ids=("EV-OLD",)) -> dict:
        target = {
            "asset_class": "us_stock",
            "direction": "long",
            "pulse": {"elapsed_h": elapsed_h},
        }
        if event_ids is not None:
            target["event_ids"] = list(event_ids)
        return {
            "state": "active",
            "updated_at": NOW.isoformat(),
            "active_since": NOW.isoformat(),
            "active_direction": "long",
            "targets": [target],
        }

    def _eval(self, ids, previous, hours=1):
        return DirectionStrength().evaluate(
            {"us_stock": _t_ids("long", 0.8, ids)},
            previous=previous,
            now=NOW + timedelta(hours=hours),
        )

    def test_new_event_resets_elapsed(self):
        ev = self._eval(("EV-OLD", "EV-NEW"), self._prev(10.0))
        cls = ev.classes[0]
        assert cls.elapsed_h == 0.0  # 新事件 → 刷新
        assert cls.strength == pytest.approx(0.8)  # 不衰减

    def test_same_events_accumulate_and_decay(self):
        ev = self._eval(("EV-OLD",), self._prev(10.0))
        cls = ev.classes[0]
        assert cls.elapsed_h == pytest.approx(11.0)
        assert cls.strength == pytest.approx(0.8 * 0.5 ** (11 / 24), abs=1e-4)

    def test_legacy_prev_without_event_ids_keeps_decaying(self):
        ev = self._eval(("EV-NEW",), self._prev(10.0, event_ids=None))
        cls = ev.classes[0]
        assert cls.elapsed_h == pytest.approx(11.0)  # 向后兼容：旧状态无 ids 不刷新
