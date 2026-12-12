"""40 caps 口径 A（占权益名义、禁乘杠杆）+ 资产分类 SSoT + bias 地板回归测试。

用户确认 2026-12-12：caps.pct = 占账户权益的**名义**比例，消费方禁止再乘杠杆；
23 配额 quota[cls] = 权益 × per_class_pct（不再 ×leverage、不再 ×allocation 权重）。
"""

from __future__ import annotations

import pytest
from dreambuddy_evolution.engines.asset_class_mapper import get_coarse_class
from dreambuddy_evolution.execution import EvolutionEntryLoop


class _Result:
    def __init__(self, executed=True):
        self.passed = executed
        self.executed = executed
        self.reason = ""
        self.reason_code = ""
        self.order_result = {"ord_id": "ord-open", "avg_px": 100.0}
        self.sltp_result = None


class _Gateway:
    def __init__(self):
        self.calls = []

    def submit(self, decision):
        self.calls.append(decision)
        return _Result()


def _loop(tmp_path, **kw):
    logs = []
    defaults = {
        "gateway": _Gateway(),
        "runtime_dir": tmp_path,
        "log_fn": lambda msg, level="INFO": logs.append(msg),
        "authority_fn": lambda tag: True,
        "blacklist_fn": lambda sym: (False, ""),
        "fuse_fn": lambda: None,
        "has_position_fn": lambda inst: False,
        "cooldown_fn": lambda inst, d: (False, ""),
        "direction_state_fn": lambda sym, d: "NEUTRAL",
        "subpool_fn": lambda: {"count": 0, "long": 0, "short": 0, "probe_count": 0},
        "short_ban_fn": lambda sym, d: {},
        "equity_fn": lambda: 2741.3,
        "track_mult_fn": lambda kline: 1.0,
        "asset_class_fn": lambda sym: "crypto_usdt",
        "macro_constraint_fn": lambda cls: {},
        "used_notional_fn": lambda: {},
        "min_sz_fn": lambda inst: 0.1,
        "price_fn": lambda inst: 100.0,
    }
    defaults.update(kw)
    return EvolutionEntryLoop(**defaults), logs


def _run(loop, **kw):
    args = {"symbol": "BTC", "action": "long", "u_open": 0.5, "d_star": "D2", "confidence": 0.6}
    args.update(kw)
    return loop.run(**args)


# ── 资产分类：22 注册表为唯一事实源 ──────────────────────────────────────
def test_coarse_class_prefers_22_registry():
    # 曾被误判为 crypto_usdt（本域股票集合缺 NFLX/ARM），套错 bias range 与配额
    assert get_coarse_class("NFLX") == "us_stock"
    assert get_coarse_class("ARM") == "us_stock"
    assert get_coarse_class("GOOGL") == "us_stock"
    assert get_coarse_class("BNB") == "crypto_usdt"
    assert get_coarse_class("ETH") == "crypto_usdt"
    assert get_coarse_class("XAU") == "precious_metal"


# ── 口径 A：配额 = 权益 × per_class_pct（禁乘杠杆 / 禁乘 allocation 权重）──
_MC_A = {
    "mode": "live",
    "source": "40-macro-constraint",
    "band_upper_pct": 20.0,
    "exposure_hint": 1.0,
    "allocation": {"crypto_usdt": 0.4, "us_stock": 0.3, "precious_metal": 0.3},
}


def test_class_quota_has_no_leverage_and_no_allocation_weight(tmp_path):
    loop, logs = _loop(
        tmp_path,
        macro_constraint_fn=lambda cls: dict(_MC_A),
        used_notional_fn=lambda: {"crypto_usdt": 2000.0},
    )
    out = _run(loop)

    assert out["status"] == "blocked"
    assert out["gate"] == "block_over_quota"
    # 2741.3 × 20% = 548U；若乘 5x 得 2741U、若再乘 0.4 得 219U，均与 548U 不符
    assert "quota=548U" in " ".join(logs)


def test_class_quota_room_clamps_notional(tmp_path):
    loop, _logs = _loop(
        tmp_path,
        macro_constraint_fn=lambda cls: dict(_MC_A),
        used_notional_fn=lambda: {"crypto_usdt": 224.0},
    )
    out = _run(loop)

    assert out["status"] == "opened"
    # 548.26 − 224 = 324.26U（被类配额钳位，而非 750U 上限）
    assert out["notional_usdt"] == pytest.approx(324.26, abs=0.5)


def test_deadlock_warning_when_class_quota_below_floor(tmp_path):
    mc = dict(_MC_A, band_upper_pct=5.0)  # 2741.3 × 5% = 137U < 200U 地板
    loop, logs = _loop(tmp_path, macro_constraint_fn=lambda cls: mc)
    _run(loop)

    assert any("DEADLOCK" in line for line in logs)


# ── bias 钳位压到地板以下时按地板下单 ────────────────────────────────────
def test_bias_clip_below_floor_is_lifted_to_floor(tmp_path):
    mc = dict(_MC_A, direction_bias_range={"crypto_usdt": [-0.3, 0.2]})
    loop, logs = _loop(tmp_path, macro_constraint_fn=lambda cls: mc)
    # 2000 × 0.2 = 400U → bias 0.2/0.76 = 0.263 → 105U < 200U 地板
    out = _run(loop, u_open=0.2, confidence=0.76)

    assert out["status"] == "opened"
    assert out["notional_usdt"] == pytest.approx(200.0, abs=0.5)
    assert any("按地板下单" in line for line in logs)
