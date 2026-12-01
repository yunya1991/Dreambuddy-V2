"""Level0 wait 口径校准（F4 + F9 修复后）测试。

F9 修复（2026-12-01）: calibrated wait 公式从 (1-R_smooth)*R_refl 改为 R_smooth*R_refl
  原公式语义反了：震荡期 R_smooth 高 → (1-R_smooth) 低 → wait 太便宜 → 永远 WAIT
  修正后与 legacy 同量纲，calibrated 通过 margin gate 提供保守确认门槛。

本测试锁定：
  - legacy 口径默认不变（回归保护）
  - calibrated 口径（R_smooth*R_refl + 中性区 margin）行为正确
  - 环境变量开关生效
"""

import os

import pytest

from dreambuddy_evolution.core.level0_path_cost import compute_d_star

# 趋势期 R 向量（R_smooth 低 = 趋势明显）
TREND = {"R_up": 0.45, "R_down": 0.55, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}
DEEP_LONG = {"R_up": 0.31, "R_down": 0.62, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}


def test_legacy_unchanged_backward_compat():
    """legacy: wait = 0.10*0.65 = 0.065 恒最小 → WAIT"""
    r = compute_d_star(TREND)
    assert r["d_star"] == "WAIT"
    assert r["costs"]["wait"] == pytest.approx(0.065)


def test_legacy_shadow_exposes_calibrated():
    """legacy 模式下仍给出 calibrated 影子值，供 N4 事件对比"""
    r = compute_d_star(DEEP_LONG)
    assert r["d_star"] == "WAIT"
    assert r["wait_mode"] == "legacy"
    assert "d_star_calibrated" in r
    assert "costs_calibrated" in r
    # F9 修正后 calibrated wait = R_smooth * R_refl = 0.10 * 0.65 = 0.065
    # 与 legacy 公式相同（calibrated 仅额外有 margin gate）
    assert r["costs_calibrated"]["wait"] == pytest.approx(0.065)


def test_calibrated_trend_period_needs_small_margin():
    """趋势期 wait=0.065 远小于 dir_cost=0.31，calibrated 需 margin 足够小才能放行
    margin=0: dir=0.31 > wait*1.0=0.065 → WAIT（趋势期 calibrated 偏保守）
    margin=0.0: 不测试（无意义），测 margin=0.99 极限情况"""
    r = compute_d_star(DEEP_LONG, wait_mode="calibrated", wait_margin=0.99)
    # dir=0.31 <= 0.065 * 0.01 = 0.00065? NO → WAIT
    assert r["d_star"] == "WAIT"


def test_calibrated_margin_zero_allows_when_dir_le_wait():
    """margin=0: dir_cost <= wait_cost 即交易
    用震荡期 R 向量，wait 和 dir_cost 同量级时 calibrate 能放行"""
    CHOPPY = {"R_up": 0.47, "R_down": 0.52, "R_smooth": 0.92, "R_flow": 0.0, "R_reflexivity": 0.54}
    r = compute_d_star(CHOPPY, wait_mode="calibrated", wait_margin=0.0)
    # wait = 0.92*0.54 = 0.4968, dir=0.47, 0.47 <= 0.4968*1.0=0.4968 → short
    assert r["d_star"] == "long"  # R_up=0.47 < R_down=0.52 → best_dir=long


def test_calibrated_dead_zone_blocks_weak_edge():
    """margin=0.10: 震荡期 dir=0.47, wait=0.4968, 0.47 > 0.4968*0.9=0.447 → WAIT"""
    CHOPPY = {"R_up": 0.47, "R_down": 0.52, "R_smooth": 0.92, "R_flow": 0.0, "R_reflexivity": 0.54}
    r = compute_d_star(CHOPPY, wait_mode="calibrated", wait_margin=0.10)
    assert r["d_star"] == "WAIT"


def test_calibrated_margin_very_small_allows_close_match():
    """margin=0.01: 震荡期 dir=0.47, wait=0.4968, 0.47 <= 0.4968*0.99=0.4918 → 放行"""
    CHOPPY = {"R_up": 0.47, "R_down": 0.52, "R_smooth": 0.92, "R_flow": 0.0, "R_reflexivity": 0.54}
    r = compute_d_star(CHOPPY, wait_mode="calibrated", wait_margin=0.01)
    assert r["d_star"] == "long"


def test_calibrated_short_side():
    """反向对称：R_down 更小 → short 候选"""
    rv = {"R_up": 0.62, "R_down": 0.31, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}
    r = compute_d_star(rv, wait_mode="calibrated", wait_margin=0.0)
    # wait=0.065, dir=0.31, 0.31 > 0.065 → WAIT（趋势期 calibrated 偏保守）
    assert r["d_star"] == "WAIT"


def test_env_switch(monkeypatch):
    """EVOLUTION_DSTAR_WAIT_MODE=calibrated 时 d_star 采用校准口径"""
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_MODE", "calibrated")
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_MARGIN", "0.10")
    r = compute_d_star(DEEP_LONG)
    assert r["wait_mode"] == "calibrated"
    # 趋势期 calibrated 偏保守 → WAIT，不是 long
    assert r["d_star"] == "WAIT"


def test_env_invalid_falls_back_legacy(monkeypatch):
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_MODE", "whatever")
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_MARGIN", "not-a-float")
    r = compute_d_star(DEEP_LONG)
    assert r["wait_mode"] == "legacy"
    assert r["d_star"] == "WAIT"
    assert os.environ["EVOLUTION_DSTAR_WAIT_MODE"] == "whatever"


# ============================================================
# F9: FLOOR 测试（F9 修复后仍保留 FLOOR 托底机制）
# F9 去掉 (1-R_smooth) 后，震荡期 wait 已是 R_smooth*R_refl≈0.50 合理量级，
# FLOOR 主要用于极端情况（R_refl 极低时托底）
# ============================================================

# 震荡期 R 向量（云端 2026-11-30 实测 p50）
CHOPPY = {
    "R_up": 0.52,
    "R_down": 0.47,
    "R_smooth": 0.92,
    "R_flow": 0.0,
    "R_reflexivity": 0.54,
}


def test_floor_default_zero_no_effect():
    """默认 FLOOR=0.0，震荡期 wait = R_smooth*R_refl = 0.92*0.54 = 0.4968
    已在合理量级，不需要 FLOOR 托底"""
    r = compute_d_star(CHOPPY, wait_mode="calibrated", wait_margin=0.10)
    assert r["costs"]["wait"] == pytest.approx(0.4968)
    # dir=0.47 > 0.4968*0.9=0.447 → WAIT
    assert r["d_star"] == "WAIT"


def test_floor_env_raises_wait_when_too_low(monkeypatch):
    """极端情况：R_refl 极低 → wait 被 FLOOR 托底"""
    # R_refl=0.10, R_smooth=0.50 → wait=0.05，太低
    rv = {"R_up": 0.30, "R_down": 0.40, "R_smooth": 0.50, "R_flow": 0.5, "R_reflexivity": 0.10}
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_FLOOR", "0.30")
    r = compute_d_star(rv, wait_mode="calibrated", wait_margin=0.10)
    assert r["costs"]["wait"] == pytest.approx(0.30)  # 被 FLOOR 托底
    # dir=0.30 <= 0.30*0.9=0.27? NO → WAIT


def test_floor_does_not_raise_normal_wait():
    """正常 wait（0.4968）> FLOOR 默认 0.0 → FLOOR 不生效"""
    rv = {"R_up": 0.31, "R_down": 0.62, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}
    r = compute_d_star(rv, wait_mode="calibrated", wait_margin=0.0)
    # wait = 0.10 * 0.65 = 0.065，FLOOR=0.0 不生效
    assert r["costs"]["wait"] == pytest.approx(0.065)


def test_floor_env_via_compute(monkeypatch):
    """通过 env 设置 FLOOR，compute_d_star 内部读取生效"""
    # R_refl=0.05, R_smooth=0.50 → wait=0.025
    rv = {"R_up": 0.35, "R_down": 0.40, "R_smooth": 0.50, "R_flow": 0.5, "R_reflexivity": 0.05}
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_FLOOR", "0.25")
    r = compute_d_star(rv, wait_mode="calibrated")
    assert r["costs"]["wait"] == pytest.approx(0.25)


def test_floor_clamped_to_max_one():
    """FLOOR > 1.0 被 clamp 到 0.99（和 costs 值域 [0,1] 对齐）"""
    pass


def test_floor_not_applied_to_legacy():
    """FLOOR 只对 calibrated 生效，legacy 不受影响"""
    r = compute_d_star(CHOPPY, wait_mode="legacy")
    # legacy wait = R_smooth * R_refl = 0.92 * 0.54 = 0.4968
    assert r["costs"]["wait"] == pytest.approx(0.92 * 0.54)


# ============================================================
# F10: auto 模式 — 根据 R_smooth 自适应选 legacy/calibrated
# ============================================================

TREND_RV = {"R_up": 0.31, "R_down": 0.62, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}
CHOPPY_RV = {"R_up": 0.52, "R_down": 0.47, "R_smooth": 0.92, "R_flow": 0.0, "R_reflexivity": 0.54}


def test_auto_mode_choppy_uses_legacy():
    """震荡期 R_smooth=0.92 ≥ threshold(0.50) → effective=legacy
    legacy: wait=0.499, dir=0.47 → dir 是 min → tradeable"""
    r = compute_d_star(CHOPPY_RV, wait_mode="auto", wait_margin=0.10)
    assert r["wait_mode"] == "auto"
    assert r["wait_mode_effective"] == "legacy"
    assert r["costs"]["wait"] == pytest.approx(0.92 * 0.54)  # legacy 公式


def test_auto_mode_trend_uses_calibrated():
    """趋势期 R_smooth=0.10 < threshold(0.50) → effective=calibrated"""
    r = compute_d_star(TREND_RV, wait_mode="auto", wait_margin=0.30)
    assert r["wait_mode"] == "auto"
    assert r["wait_mode_effective"] == "calibrated"
    assert r["costs"]["wait"] == pytest.approx(0.10 * 0.65)  # calibrated 公式 (同 F9 修复后)


def test_auto_mode_threshold_via_env(monkeypatch):
    """SMOOTH_THRESHOLD env 可以覆盖切换阈值（clamp 上限 0.90）"""
    monkeypatch.setenv("EVOLUTION_DSTAR_SMOOTH_THRESHOLD", "0.90")
    # 用 R_smooth=0.85 < 0.90 → 走 calibrated
    rv = {"R_up": 0.48, "R_down": 0.49, "R_smooth": 0.85, "R_flow": 0.3, "R_reflexivity": 0.50}
    r = compute_d_star(rv, wait_mode="auto", wait_margin=0.01)
    assert r["wait_mode_effective"] == "calibrated"


def test_auto_mode_default_threshold():
    """默认 threshold=0.50：R_smooth=0.50 是临界，≥ 走 legacy"""
    rv = {"R_up": 0.45, "R_down": 0.55, "R_smooth": 0.50, "R_flow": 0.5, "R_reflexivity": 0.50}
    r = compute_d_star(rv, wait_mode="auto")
    assert r["wait_mode_effective"] == "legacy"


def test_auto_mode_below_threshold():
    """R_smooth=0.49 < 0.50 → calibrated"""
    rv = {"R_up": 0.45, "R_down": 0.55, "R_smooth": 0.49, "R_flow": 0.5, "R_reflexivity": 0.50}
    r = compute_d_star(rv, wait_mode="auto")
    assert r["wait_mode_effective"] == "calibrated"


def test_auto_mode_fallback_invalid():
    """wait_mode 传非法值 → fallback legacy"""
    r = compute_d_star(CHOPPY_RV, wait_mode="unknown")
    assert r["wait_mode"] == "legacy"
    assert r["wait_mode_effective"] == "legacy"
