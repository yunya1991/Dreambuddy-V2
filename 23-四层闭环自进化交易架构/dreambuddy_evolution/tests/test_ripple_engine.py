"""RippleEngine 放量门槛动态校准测试（20 日已实现波动率）。"""

import numpy as np
import pytest

from dreambuddy_evolution.engines.ripple_engine import RippleEngine


def _series(sigma_1h: float, n: int = 700, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0, sigma_1h, n)
    return 100.0 * np.exp(np.cumsum(rets))


def test_calibrate_low_vol_hits_floor():
    """低波动 → 门槛落到下限 1.30"""
    eng = RippleEngine()
    thr = eng.calibrate_vol_threshold(_series(0.0005))
    assert thr == pytest.approx(1.30, abs=0.02)


def test_calibrate_high_vol_raises_threshold():
    """高波动 → 门槛显著提高，且不超过上限 2.50"""
    eng = RippleEngine()
    low = eng.calibrate_vol_threshold(_series(0.0010))
    high = eng.calibrate_vol_threshold(_series(0.0060))
    assert high > low + 0.2
    assert high <= 2.50


def test_calibrate_insufficient_data_uses_default(monkeypatch):
    """数据不足 48 根 → 回退默认阈值"""
    monkeypatch.delenv("EVOLUTION_RIPPLE_VOL_RATIO", raising=False)
    eng = RippleEngine()
    assert eng.calibrate_vol_threshold([100.0, 101.0]) == pytest.approx(2.0)


def test_detect_uses_passed_threshold():
    """调用方传入的动态门槛优先于实例默认值"""
    eng = RippleEngine()
    src = {
        "r_vector": {"R_up": 0.3, "R_down": 0.7},
        "ess_top_direction": "long",
        "vol_5": 150.0,
        "vol_20": 100.0,  # ratio = 1.5
        "liq_index_change": 0.5,
        "liq_accel": 0.03,  # D 方案 A 路触发（≥0.02），让量比门槛成为决定项
        "scale_class": "Classical",
    }
    assert eng.detect_ripple_source(src, vol_ratio_threshold=1.4) is True
    assert eng.detect_ripple_source(src) is False  # 默认 2.0


# ==============================================================================
# D 方案：A(liq_accel) + C(vol_proxy) 双门禁 OR 逻辑 + 标签归因
# ==============================================================================
def _clear_ripple_env(monkeypatch) -> None:
    """清掉环境变量，保证阈值取代码默认值（A=0.02, C mult=1.2, vol=2.0, dir=strict）。"""
    for k in (
        "EVOLUTION_RIPPLE_VOL_RATIO",
        "EVOLUTION_RIPPLE_LIQ_CHANGE",
        "EVOLUTION_RIPPLE_LIQ_ACCEL",
        "EVOLUTION_RIPPLE_VOL_PROXY_MULT",
        "EVOLUTION_RIPPLE_QUANTUM_VOL_RATIO",
        "EVOLUTION_RIPPLE_INCLUDE_QUANTUM",
        "EVOLUTION_RIPPLE_DIR_MATCH_MODE",
        "EVOLUTION_RIPPLE_DIR_MISMATCH_VOL_MULT",
    ):
        monkeypatch.delenv(k, raising=False)


def _base_source(**overrides) -> dict:
    src = {
        "r_vector": {"R_up": 0.2, "R_down": 0.8},  # is_up = True
        "ess_top_direction": "long",  # dir_match = True
        "vol_5": 210.0,
        "vol_20": 100.0,  # ratio = 2.1（刚过 base 门槛 2.0，但 < 2.0*1.2=2.4）
        "liq_accel": 0.03,  # ≥ 0.02 → A 路通过
        "scale_class": "Classical",
    }
    src.update(overrides)
    return src


class TestRippleSourceDualGate:
    """A(liq_accel≥0.02) ∨ C(vol≥threshold×1.2) → is_source，带路径归因标签。"""

    def test_liq_accel_path_triggers_source(self, monkeypatch):
        """A 路：liq_accel≥0.02 + 量过 base 门槛 → source，归因 liq_accel"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        out = eng.detect_ripple_source_tagged(_base_source())
        assert out["is_source"] is True
        assert out["ripple_source_path"] == "liq_accel"
        assert out["liq_floor_hit"] is True
        assert out["vol_proxy_hit"] is False
        assert out["dir_match"] is True
        assert out["blocked_reason"] is None

    def test_vol_proxy_path_triggers_when_liq_low(self, monkeypatch):
        """C 路：liq_accel<0.02 但 vol≥threshold×1.2 → source，归因 vol_proxy"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        # vol 2.5 ≥ 2.0*1.2 = 2.4 → C 路通过；liq 0.005 < 0.02 → A 路不通过
        src = _base_source(vol_5=250.0, liq_accel=0.005)
        out = eng.detect_ripple_source_tagged(src)
        assert out["is_source"] is True
        assert out["ripple_source_path"] == "vol_proxy"
        assert out["liq_floor_hit"] is False
        assert out["vol_proxy_hit"] is True

    def test_both_paths_tagged_both(self, monkeypatch):
        """A、C 两路同时通过 → path=both"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        src = _base_source(vol_5=250.0, liq_accel=0.03)  # vol 2.5, liq 0.03
        out = eng.detect_ripple_source_tagged(src)
        assert out["is_source"] is True
        assert out["ripple_source_path"] == "both"

    def test_neither_path_returns_none(self, monkeypatch):
        """A、C 都不通过 → is_source=False, path=none"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        # vol 2.1 ≥ 2.0 (base ok) 但 < 2.4 (C 不过)；liq 0.005 < 0.02 (A 不过)
        src = _base_source(vol_5=210.0, liq_accel=0.005)
        out = eng.detect_ripple_source_tagged(src)
        assert out["is_source"] is False
        assert out["ripple_source_path"] == "none"
        assert out["liq_floor_hit"] is False
        assert out["vol_proxy_hit"] is False

    def test_dir_mismatch_blocks_all_paths(self, monkeypatch):
        """方向不一致 → 无论 vol/liq 如何都阻断，归因 dir_mismatch"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        src = _base_source(ess_top_direction="short", vol_5=250.0, liq_accel=0.03)
        out = eng.detect_ripple_source_tagged(src)
        assert out["is_source"] is False
        assert out["ripple_source_path"] == "none"
        assert out["dir_match"] is False
        assert out["blocked_reason"] == "dir_mismatch"

    def test_missing_liq_accel_defaults_to_zero(self, monkeypatch):
        """source 缺 liq_accel → 按 0.0 处理，A 路不触发（不崩溃）"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        src = _base_source()
        src.pop("liq_accel")
        out = eng.detect_ripple_source_tagged(src)
        # vol 2.1 < 2.4 且 liq=0 → 都不过
        assert out["is_source"] is False
        assert out["liq_floor_hit"] is False

    def test_legacy_bool_method_delegates_to_tagged(self, monkeypatch):
        """旧 bool API detect_ripple_source 仍可用，返回值与 tagged.is_source 一致"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        assert eng.detect_ripple_source(_base_source()) is True
        assert eng.detect_ripple_source(_base_source(vol_5=210.0, liq_accel=0.005)) is False

    def test_quantum_tagged_uses_lower_threshold_for_a_path(self, monkeypatch):
        """Quantum 档 base 门槛降到 1.5：vol 1.6 + liq≥0.02 → A 路通过"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        src = _base_source(vol_5=160.0, vol_20=100.0, liq_accel=0.03, scale_class="Quantum")
        out = eng.detect_ripple_source_tagged(src)
        assert out["is_source"] is True
        assert out["ripple_source_path"] == "liq_accel"
        # 同一输入在 Classical 下 base 门槛 2.0，1.6 < 2.0 且 < 2.4 → 都不过
        out_c = eng.detect_ripple_source_tagged({**src, "scale_class": "Classical"})
        assert out_c["is_source"] is False


# ==============================================================================
# C 方案（P1-B）：dir_match 从硬前置 AND 软化为加权条件
#   strict（默认）: dir_mismatch → 阻断，blocked_reason="dir_mismatch"
#   soft         : dir_mismatch → 不阻断，继续 A/C 路；但 C 路 vol_proxy 门槛
#                  由 _vol_proxy_mult(1.2) 收紧为 _dir_mismatch_vol_mult(1.25)；
#                  新增 dir_mismatch_penalty=True 供下游 ri 打折
# ==============================================================================
class TestDirMatchSoftMode:
    """EVOLUTION_RIPPLE_DIR_MATCH_MODE=soft 时 dir_mismatch 不阻断但提门槛。"""

    def test_soft_dir_mismatch_a_path_still_triggers(self, monkeypatch):
        """soft + dir_mismatch：A 路达标 → 仍判 source，打 penalty，不阻断"""
        _clear_ripple_env(monkeypatch)
        monkeypatch.setenv("EVOLUTION_RIPPLE_DIR_MATCH_MODE", "soft")
        eng = RippleEngine()
        # base: is_up=True(R_up<R_down), ess="short" → dir_mismatch；
        #       vol 2.1 ≥ base 门槛 2.0，liq 0.03 ≥ 0.02 → A 路通过
        src = _base_source(ess_top_direction="short", vol_5=210.0, liq_accel=0.03)
        out = eng.detect_ripple_source_tagged(src)
        assert out["dir_match"] is False
        assert out["is_source"] is True
        assert out["ripple_source_path"] == "liq_accel"
        assert out["dir_mismatch_penalty"] is True
        assert out["blocked_reason"] is None

    def test_soft_dir_mismatch_tightens_vol_proxy_threshold(self, monkeypatch):
        """soft + dir_mismatch：C 路门槛从 threshold×1.2 收紧到 threshold×1.25"""
        _clear_ripple_env(monkeypatch)
        monkeypatch.setenv("EVOLUTION_RIPPLE_DIR_MATCH_MODE", "soft")
        eng = RippleEngine()
        # vol 2.45：正常 C 门槛 2.0×1.2=2.4 → 过；soft+dir_mismatch 门槛 2.0×1.25=2.5 → 不过
        # liq 0.005 < 0.02 → A 路不过 → is_source=False, vol_proxy_hit=False
        src = _base_source(ess_top_direction="short", vol_5=245.0, vol_20=100.0, liq_accel=0.005)
        out = eng.detect_ripple_source_tagged(src)
        assert out["dir_match"] is False
        assert out["is_source"] is False
        assert out["vol_proxy_hit"] is False
        assert out["dir_mismatch_penalty"] is True
        # 对照：dir_match 时同样 vol 2.45 → C 路过（2.45 ≥ 2.4）
        out_match = eng.detect_ripple_source_tagged(_base_source(vol_5=245.0, liq_accel=0.005))
        assert out_match["vol_proxy_hit"] is True
        assert out_match["dir_mismatch_penalty"] is False

    def test_soft_dir_mismatch_c_path_triggers_when_vol_strong(self, monkeypatch):
        """soft + dir_mismatch：vol 足够大（≥threshold×1.25）→ C 路仍触发"""
        _clear_ripple_env(monkeypatch)
        monkeypatch.setenv("EVOLUTION_RIPPLE_DIR_MATCH_MODE", "soft")
        eng = RippleEngine()
        # vol 2.6 ≥ 2.0×1.25=2.5 → C 路过；liq 0.005 → A 不过 → path=vol_proxy
        src = _base_source(ess_top_direction="short", vol_5=260.0, vol_20=100.0, liq_accel=0.005)
        out = eng.detect_ripple_source_tagged(src)
        assert out["is_source"] is True
        assert out["vol_proxy_hit"] is True
        assert out["dir_mismatch_penalty"] is True
        assert out["ripple_source_path"] == "vol_proxy"

    def test_soft_empty_ess_dir_not_blocked(self, monkeypatch):
        """soft + ess_dir 为空：FAIL-OPEN，不阻断（比 strict 空→全失败更合理）"""
        _clear_ripple_env(monkeypatch)
        monkeypatch.setenv("EVOLUTION_RIPPLE_DIR_MATCH_MODE", "soft")
        eng = RippleEngine()
        src = _base_source(ess_top_direction="", vol_5=210.0, liq_accel=0.03)
        out = eng.detect_ripple_source_tagged(src)
        assert out["blocked_reason"] is None
        assert out["is_source"] is True
        assert out["dir_mismatch_penalty"] is True

    def test_soft_dir_mismatch_vol_mult_configurable(self, monkeypatch):
        """EVOLUTION_RIPPLE_DIR_MISMATCH_VOL_MULT 可覆盖 C 路收紧系数"""
        _clear_ripple_env(monkeypatch)
        monkeypatch.setenv("EVOLUTION_RIPPLE_DIR_MATCH_MODE", "soft")
        monkeypatch.setenv("EVOLUTION_RIPPLE_DIR_MISMATCH_VOL_MULT", "1.5")
        eng = RippleEngine()
        # threshold 2.0×1.5=3.0；vol 2.8 < 3.0 → C 不过；liq 0.005 → A 不过 → False
        src = _base_source(ess_top_direction="short", vol_5=280.0, vol_20=100.0, liq_accel=0.005)
        out = eng.detect_ripple_source_tagged(src)
        assert out["dir_match"] is False
        assert out["dir_mismatch_penalty"] is True
        assert out["is_source"] is False
        assert out["vol_proxy_hit"] is False

    def test_strict_mode_blocks_dir_mismatch_like_default(self, monkeypatch):
        """strict 模式（含显式 env）行为与默认一致：dir_mismatch 阻断，无 penalty"""
        _clear_ripple_env(monkeypatch)
        monkeypatch.setenv("EVOLUTION_RIPPLE_DIR_MATCH_MODE", "strict")
        eng = RippleEngine()
        src = _base_source(ess_top_direction="short", vol_5=260.0, liq_accel=0.03)
        out = eng.detect_ripple_source_tagged(src)
        assert out["is_source"] is False
        assert out["blocked_reason"] == "dir_mismatch"
        assert out["dir_mismatch_penalty"] is False

    def test_default_mode_is_strict(self, monkeypatch):
        """不设 env 时默认 strict：dir_mismatch 阻断（回归 test_dir_mismatch_blocks_all_paths）"""
        _clear_ripple_env(monkeypatch)
        eng = RippleEngine()
        src = _base_source(ess_top_direction="short", vol_5=260.0, liq_accel=0.03)
        out = eng.detect_ripple_source_tagged(src)
        assert out["is_source"] is False
        assert out["blocked_reason"] == "dir_mismatch"
        assert out["dir_mismatch_penalty"] is False
