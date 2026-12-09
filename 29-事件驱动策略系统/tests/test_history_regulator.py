"""test_history_regulator — RED 起手：模块不存在，应抛 ModuleNotFoundError。

SPEC: §5.8 历史周期相似度调节器
TDD: RED → GREEN → REFACTOR
"""

from __future__ import annotations

# ──────────────────────────────────────────────────────────────
# 行为测试（RED → GREEN 已完成）
# ──────────────────────────────────────────────────────────────


def _analog_result(
    *,
    hit_rate: float | None = 0.75,
    n_eff: float | None = 10.0,
    baseline: str = "analog",
    degraded: list[str] | None = None,
    availability: str = "ok",
    neighbors: list[dict] | None = None,
) -> dict:
    """构造最小 analog_forecast 返回值片段。"""
    if neighbors is None:
        neighbors = [{"distance": 0.2 + 0.1 * i, "time_weight": 1.0} for i in range(3)]
    return {
        "hit_rate": hit_rate,
        "n_eff": n_eff,
        "baseline": baseline,
        "availability": availability,
        "degraded": degraded or [],
        "neighbors": neighbors,
    }


class TestRegulateStrength:
    """regulate_strength 纯函数行为测试。"""

    def test_normal_case_range(self):
        """所有信号正常时，乘数在合理范围且方向正确（高 hit_rate → 加强）。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(hit_rate=0.85, n_eff=12.0)
        result = regulate_strength(0.78, analog)

        assert result["adjusted_strength"] is not None
        assert result["multiplier"] is not None
        assert 0.5 <= result["multiplier"] <= 1.5
        assert result["factors"]["hit_rate"] >= 1.0  # hit_rate 高 → mul_hit ≥ 0.7 + 0.6*0.5=1.0
        assert result["degraded"] is False
        assert result["reason"] == "ok"
        assert result["base_strength"] == 0.78
        # adjusted_strength 是 [0,1] clamp
        assert 0.0 <= result["adjusted_strength"] <= 1.0

    def test_low_hit_rate_wakes(self):
        """hit_rate 低 → 乘数 < 1.0，减弱强度。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(hit_rate=0.3, n_eff=10.0)
        result = regulate_strength(0.80, analog)

        assert result["multiplier"] < 1.0
        assert result["adjusted_strength"] < 0.80

    def test_distance_high_weakens(self):
        """历史距离大 → mul_dist 低，减弱乘数。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(
            hit_rate=0.7,
            neighbors=[{"distance": 0.9, "time_weight": 1.0}] * 3,
        )
        result = regulate_strength(0.80, analog)
        # distance 平均 0.9 → mul_dist = clip(0.1, 0.5, 1.1) = 0.5
        assert result["factors"]["distance"] == 0.5
        assert result["multiplier"] < 1.0

    def test_failure_open_analog_none(self):
        """analog=None → FAIL-OPEN，mul=1.0，strength 不变。"""
        from event_driven.history_regulator import regulate_strength

        result = regulate_strength(0.75, None)
        assert result["multiplier"] == 1.0
        assert result["adjusted_strength"] == 0.75
        assert result["degraded"] is True
        assert "analog_none" in result["reason"]

    def test_failure_open_availability_none(self):
        """analog availability="none" → FAIL-OPEN。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(availability="none", hit_rate=None, n_eff=None)
        result = regulate_strength(0.75, analog)
        assert result["multiplier"] == 1.0
        assert result["degraded"] is True

    def test_unconditional_baseline_no_distance(self):
        """baseline="unconditional" → 无 distance 信息，mul_dist=1.0。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(
            baseline="unconditional",
            neighbors=[{"distance": None, "time_weight": 1.0}] * 3,
        )
        result = regulate_strength(0.75, analog)
        assert result["factors"]["distance"] == 1.0  # 缺失 → 不调节
        assert result["degraded"] is True  # unconditional 也算一种降级
        assert "unconditional" in result["reason"]

    def test_hit_rate_none_defaults(self):
        """hit_rate=None → mul_hit=1.0（不调节）。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(hit_rate=None, n_eff=8.0)
        result = regulate_strength(0.75, analog)
        assert result["factors"]["hit_rate"] == 1.0

    def test_neff_none_defaults(self):
        """n_eff=None → mul_neff=1.0。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(hit_rate=0.7, n_eff=None)
        result = regulate_strength(0.75, analog)
        assert result["factors"]["n_eff"] == 1.0

    def test_degraded_low_n_caps_multiplier(self):
        """analog degraded 含 low_n → 综合乘数上限降为 1.2。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(hit_rate=0.95, n_eff=15.0, degraded=["low_n"])
        result = regulate_strength(0.75, analog)
        assert result["multiplier"] <= 1.2  # 上限被压低
        assert result["degraded"] is True

    def test_strength_zero_stays_zero(self):
        """base_strength=0 → adjusted=0 不论乘数。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(hit_rate=0.95, n_eff=15.0)
        result = regulate_strength(0.0, analog)
        assert result["adjusted_strength"] == 0.0

    def test_strength_one_stays_one(self):
        """乘数上限 1.5 但 adjusted_strength clamp 到 1.0。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(hit_rate=0.99, n_eff=15.0)
        result = regulate_strength(1.0, analog)
        assert result["adjusted_strength"] == 1.0

    def test_overall_range_clamped(self):
        """综合乘数严格 clamp 在 [0.5, 1.5]。"""
        from event_driven.history_regulator import regulate_strength

        # 极端情况：hit_rate=0.0 (mul_hit=0.7), n_eff=0 (mul_neff=0.5), distance=1.0 (mul_dist=0.5)
        analog_low = _analog_result(
            hit_rate=0.0,
            n_eff=0.0,
            neighbors=[{"distance": 1.0, "time_weight": 1.0}] * 3,
        )
        r_low = regulate_strength(0.7, analog_low)
        assert r_low["multiplier"] >= 0.5

        # 极端高
        analog_high = _analog_result(
            hit_rate=1.0,
            n_eff=100.0,
            neighbors=[{"distance": 0.0, "time_weight": 1.0}] * 3,
        )
        r_high = regulate_strength(0.7, analog_high)
        assert r_high["multiplier"] <= 1.5

    def test_analog_non_dict_fails_open(self):
        """analog 返回非 dict → FAIL-OPEN。"""
        from event_driven.history_regulator import regulate_strength

        result = regulate_strength(0.75, "bogus")  # type: ignore[arg-type]
        assert result["multiplier"] == 1.0
        assert result["degraded"] is True

    def test_empty_neighbors_no_distance(self):
        """analog.neighbors 为空 → distance 不参与，mul_dist=1.0。"""
        from event_driven.history_regulator import regulate_strength

        analog = _analog_result(neighbors=[], hit_rate=0.7, n_eff=8.0)
        result = regulate_strength(0.75, analog)
        assert result["factors"]["distance"] == 1.0
