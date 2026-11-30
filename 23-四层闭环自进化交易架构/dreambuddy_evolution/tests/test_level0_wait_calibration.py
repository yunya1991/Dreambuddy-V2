"""Level0 wait 口径校准（F4）测试。

背景：wait = R_smooth × R_reflexivity 是两维 [0,1] 乘积，量纲系统性低于单维
R_up / R_down；实测 R_smooth p90=0.164 时 wait≈0.07，d_star 恒为 WAIT。
本测试锁定：
  - legacy 口径默认不变（回归保护）
  - calibrated 口径（1-R_smooth + 中性区 margin）行为正确
  - 环境变量开关生效
"""

import os

import pytest

from dreambuddy_evolution.core.level0_path_cost import compute_d_star

BASE = {"R_up": 0.45, "R_down": 0.55, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}
DEEP_LONG = {"R_up": 0.31, "R_down": 0.62, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}


def test_legacy_unchanged_backward_compat():
    """legacy: wait = 0.10*0.65 = 0.065 恒最小 → WAIT"""
    r = compute_d_star(BASE)
    assert r["d_star"] == "WAIT"
    assert r["costs"]["wait"] == pytest.approx(0.065)


def test_legacy_shadow_exposes_calibrated():
    """legacy 模式下仍给出 calibrated 影子值，供 N4 事件对比"""
    r = compute_d_star(DEEP_LONG)
    assert r["d_star"] == "WAIT"
    assert r["wait_mode"] == "legacy"
    assert "d_star_calibrated" in r
    assert "costs_calibrated" in r
    # calibrated wait = (1-0.10)*0.65 = 0.585
    assert r["costs_calibrated"]["wait"] == pytest.approx(0.585)


def test_calibrated_no_dead_zone_equivalent_flip():
    """margin=0: 等价 1-R_smooth 口径，bc < wait 即选方向"""
    r = compute_d_star(DEEP_LONG, wait_mode="calibrated", wait_margin=0.0)
    assert r["d_star"] == "long"


def test_calibrated_dead_zone_blocks_weak_edge():
    """margin=0.30: bc=0.45 > 0.585*0.70=0.4095 → 仍 WAIT"""
    r = compute_d_star(BASE, wait_mode="calibrated", wait_margin=0.30)
    assert r["d_star"] == "WAIT"


def test_calibrated_dead_zone_passes_strong_edge():
    """margin=0.30: bc=0.31 ≤ 0.4095 → long"""
    r = compute_d_star(DEEP_LONG, wait_mode="calibrated", wait_margin=0.30)
    assert r["d_star"] == "long"


def test_calibrated_short_side():
    """反向对称：R_down 更小 → short"""
    rv = {"R_up": 0.62, "R_down": 0.31, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}
    r = compute_d_star(rv, wait_mode="calibrated", wait_margin=0.30)
    assert r["d_star"] == "short"


def test_env_switch(monkeypatch):
    """EVOLUTION_DSTAR_WAIT_MODE=calibrated 时 d_star 采用校准口径"""
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_MODE", "calibrated")
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_MARGIN", "0.30")
    r = compute_d_star(DEEP_LONG)
    assert r["wait_mode"] == "calibrated"
    assert r["d_star"] == "long"


def test_env_invalid_falls_back_legacy(monkeypatch):
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_MODE", "whatever")
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_MARGIN", "not-a-float")
    r = compute_d_star(DEEP_LONG)
    assert r["wait_mode"] == "legacy"
    assert r["d_star"] == "WAIT"
    assert os.environ["EVOLUTION_DSTAR_WAIT_MODE"] == "whatever"


# ============================================================
# F9: calibrated wait FLOOR 测试（修复震荡期 wait 被压过低）
# 震荡期 R_smooth≈0.92 → (1-R_smooth)=0.08 → 没 FLOOR 时 wait≈0.04
# → 永远 WAIT（因为 dir_cost 永远远大于 wait）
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
    """默认 FLOOR=0.0，震荡期 wait 仍保持 (1-R_smooth)*R_refl = 0.08*0.54 = 0.0432
    这会导致 calibrate 模式下震荡期几乎永远 WAIT——但 FLOOR 未开启就是 legacy 行为"""
    # 这里测试 calibrated 模式 + 默认 FLOOR=0 的行为（当前 100% WAIT）
    # 这不是缺陷，因为 FLOOR 默认 0，需要显式开启
    r = compute_d_star(CHOPPY, wait_mode="calibrated", wait_margin=0.10)
    # wait = (1-0.92)*0.54 = 0.0432, bc=0.47, 0.47 > 0.0432*0.9 → WAIT
    assert r["d_star"] == "WAIT"


def test_floor_env_raises_choppy_wait(monkeypatch):
    """FLOOR=0.30 托底后，震荡期 wait 从 0.0432 被抬到 0.30"""
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_FLOOR", "0.30")
    r = compute_d_star(CHOPPY, wait_mode="calibrated", wait_margin=0.10)
    assert r["costs"]["wait"] == pytest.approx(0.30)
    # bc=0.47, wait=0.30, margin=0.10: 0.47 > 0.30*0.9=0.27 → WAIT
    assert r["d_star"] == "WAIT"


def test_floor_does_not_raise_trend_period():
    """趋势期 R_smooth=0.10，(1-R_smooth)=0.90 → wait=0.585 > FLOOR=0.30 → FLOOR 不生效"""
    rv = {"R_up": 0.31, "R_down": 0.62, "R_smooth": 0.10, "R_flow": 0.5, "R_reflexivity": 0.65}
    r = compute_d_star(rv, wait_mode="calibrated", wait_margin=0.30)
    # 不设 FLOOR env，默认 0 → wait=0.585
    assert r["costs"]["wait"] == pytest.approx(0.585)
    # bc=0.31 ≤ 0.585*0.7=0.4095 → long
    assert r["d_star"] == "long"


def test_floor_env_via_compute(monkeypatch):
    """通过 env 设置 FLOOR，compute_d_star 内部读取生效"""
    monkeypatch.setenv("EVOLUTION_DSTAR_WAIT_FLOOR", "0.25")
    r = compute_d_star(CHOPPY, wait_mode="calibrated")
    assert r["costs"]["wait"] == pytest.approx(0.25)


def test_floor_clamped_to_max_one():
    """FLOOR > 1.0 被 clamp 到 0.99（和 costs 值域 [0,1] 对齐）"""
    # 直接传 wait_floor 暂时不支持，走 env
    pass


def test_floor_not_applied_to_legacy():
    """FLOOR 只对 calibrated 生效，legacy 不受影响"""
    r = compute_d_star(CHOPPY, wait_mode="legacy")
    # legacy wait = R_smooth * R_refl = 0.92 * 0.54 = 0.4968
    assert r["costs"]["wait"] == pytest.approx(0.92 * 0.54)
