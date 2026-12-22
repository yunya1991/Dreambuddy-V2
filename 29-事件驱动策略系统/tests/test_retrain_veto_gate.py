"""retrain_m1_monthly._veto_gate 单元测试：开仓/平仓分档准入（A+C 口径）。

口径（2026-12-02 用户确认）：
    * 开仓（block）是准入项：覆盖 ≥30、命中 ≥55%、误拦 ≤45%、净收益为正、
      且净收益优于规则（按 net_after_cost 比较）。
    * 平仓（close）为 shadow-only：只记录、不阻断开仓放行。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "retrain_m1_monthly.py"

# 分块稳定性默认桩：老用例只关心单区间指标，稳定性另由专门用例覆盖
_PASS_STABILITY = {"passed": True, "consecutive_passed": 3, "required_run": 3, "per_block": []}


def _load_module():
    base = _SCRIPT.parents[1]
    for path in (_SCRIPT.parent, base):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    spec = importlib.util.spec_from_file_location("retrain_m1_monthly", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _veto(model_block, rule_block, model_close=None, block_stability=_PASS_STABILITY):
    return {
        "policies": {
            "rule": {"block": rule_block},
            "model": {"block": model_block, "close": model_close or {}},
        },
        "block_stability": block_stability,
    }


def _block(n, hit, false, net):
    return {"n": n, "hit_rate": hit, "false_block_rate": false, "net_after_cost": net}


def test_veto_gate_rejects_model_below_both_hit_and_net():
    mod = _load_module()
    veto = _veto(
        _block(113, 0.5310, 0.4690, 0.1283),
        _block(322, 0.5497, 0.4503, 0.5944),
        _block(23, 0.6522, 0.3478, 0.0888),
    )
    report = mod._veto_gate(veto)
    assert report["passed"] is False
    assert report["checks"]["model_block_hit_ge_0.55"] is False
    assert report["checks"]["model_block_beats_rule_net"] is False
    assert report["close_evaluated"] is True


def test_veto_gate_opening_passes_on_economic_edge_even_if_hit_below_rule():
    """开仓按经济净收益判定：命中略低于规则但净收益更高仍放行。"""
    mod = _load_module()
    veto = _veto(
        _block(337, 0.5549, 0.4451, 0.7983),
        _block(282, 0.5674, 0.4326, 0.5295),
    )
    report = mod._veto_gate(veto)
    assert report["passed"] is True
    assert report["checks"]["model_block_beats_rule_net"] is True
    # 命中低于规则只记录、不阻断
    assert report["hit_beats_rule_informational"] is False


def test_veto_gate_ignores_close_when_coverage_thin():
    mod = _load_module()
    veto = _veto(
        _block(60, 0.60, 0.40, 0.20),
        _block(322, 0.55, 0.45, 0.10),
        _block(5, 0.20, 0.80, -1.0),  # 样本不足 10，不参与判定
    )
    report = mod._veto_gate(veto)
    assert report["passed"] is True
    assert report["close_evaluated"] is False
    assert report["close_passed"] is None
    assert report["close_shadow_only"] is True


def test_veto_gate_close_failure_does_not_block_opening():
    """平仓档崩了不能拖累开仓放行（shadow-only）。"""
    mod = _load_module()
    bad_close = mod._veto_gate(
        _veto(
            _block(60, 0.60, 0.40, 0.20),
            _block(322, 0.55, 0.45, 0.10),
            _block(117, 0.4530, 0.5470, -0.1450),
        )
    )
    assert bad_close["passed"] is True  # 开仓仍放行
    assert bad_close["close_evaluated"] is True
    assert bad_close["close_passed"] is False
    assert bad_close["close_shadow_only"] is True
    # 平仓检查仍在 close_checks 里可审计
    assert bad_close["close_checks"]["model_close_net_positive"] is False


def test_veto_gate_rejects_thin_opening_coverage():
    mod = _load_module()
    thin = mod._veto_gate(_veto(_block(12, 0.90, 0.10, 0.50), _block(322, 0.55, 0.45, 0.10)))
    assert thin["passed"] is False
    assert thin["checks"]["model_block_n_ge_30"] is False


def test_veto_gate_requires_consecutive_block_stability():
    """单区间全过但尾部连续块不足 3 块 → 仍不放行。"""
    mod = _load_module()
    veto = _veto(
        _block(337, 0.5549, 0.4451, 0.7983),
        _block(282, 0.5674, 0.4326, 0.5295),
        block_stability={
            "passed": False,
            "consecutive_passed": 2,
            "required_run": 3,
            "per_block": [],
        },
    )
    report = mod._veto_gate(veto)
    assert report["checks"]["model_block_consecutive_blocks_ge_3"] is False
    assert report["passed"] is False


def test_veto_gate_fails_closed_without_block_stability():
    """旧产物无 block_stability 字段时按不达标处理（宁可继续关闸）。"""
    mod = _load_module()
    veto = {
        "policies": {
            "rule": {"block": _block(282, 0.5674, 0.4326, 0.5295)},
            "model": {"block": _block(337, 0.5549, 0.4451, 0.7983), "close": {}},
        }
    }
    report = mod._veto_gate(veto)
    assert report["checks"]["model_block_consecutive_blocks_ge_3"] is False
    assert report["passed"] is False
