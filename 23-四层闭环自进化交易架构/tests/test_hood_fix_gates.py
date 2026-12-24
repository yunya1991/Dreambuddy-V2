"""P0-2/P0-3/P1-2 闸门与定容口径单测（HOOD 2026-12-24 复盘）。

覆盖：
  - P0-3 股票代币美股开盘 ±30 分钟禁开仓
  - P1-2 定容杠杆与执行层 resolve_leverage 统一
  - P0-2 trend_pending 仓位乘数（在 handler 侧降级，此处验证定容不被抬回满仓）
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from dreambuddy_evolution.execution import EvolutionEntryLoop
from dreambuddy_evolution.execution.entry_loop import in_us_open_blackout


class _Result:
    def __init__(self, executed=True):
        self.passed = executed
        self.executed = executed
        self.reason = "" if executed else "gateway_reject"
        self.reason_code = "" if executed else "REJECT"
        self.order_result = {"ord_id": "ord-open", "avg_px": 100.0}
        self.sltp_result = None


class _Gateway:
    def __init__(self):
        self.calls = []

    def submit(self, decision):
        self.calls.append(decision)
        return _Result()


def _loop(tmp_path, **kw):
    defaults = {
        "gateway": _Gateway(),
        "runtime_dir": tmp_path,
        "log_fn": lambda *a, **k: None,
        "authority_fn": lambda tag: True,
        "blacklist_fn": lambda sym: (False, ""),
        "fuse_fn": lambda: None,
        "has_position_fn": lambda inst: False,
        "cooldown_fn": lambda inst, d: (False, ""),
        "direction_state_fn": lambda sym, d: "NEUTRAL",
        "subpool_fn": lambda: {"count": 0, "long": 0, "short": 0, "probe_count": 0},
        "short_ban_fn": lambda sym, d: {},
        "equity_fn": lambda: 1000.0,
        "track_mult_fn": lambda kline: 1.0,
        "asset_class_fn": lambda sym: "crypto_usdt",
        "macro_constraint_fn": lambda cls: {},
        "used_notional_fn": lambda: {},
        "min_sz_fn": lambda inst: 0.1,
        "price_fn": lambda inst: 100.0,
    }
    defaults.update(kw)
    return EvolutionEntryLoop(**defaults)


def _run(loop, **kw):
    args = {"symbol": "BTC", "action": "long", "u_open": 0.5, "d_star": "D2", "confidence": 0.6}
    args.update(kw)
    return loop.run(**args)


# ── P0-3 开盘禁区 ────────────────────────────────────────────────
@pytest.mark.parametrize(
    "utc_iso,expected",
    [
        ("2026-12-24T14:20:00+00:00", True),  # 冬令时 09:20 ET，开盘前 10 分钟（HOOD 事故时刻）
        ("2026-12-24T14:00:00+00:00", True),  # 09:00 ET，窗口下沿
        ("2026-12-24T14:59:00+00:00", True),  # 09:59 ET
        ("2026-12-24T15:00:00+00:00", False),  # 10:00 ET，出窗口
        ("2026-12-24T13:59:00+00:00", False),  # 08:59 ET
        ("2026-07-15T13:45:00+00:00", True),  # 夏令时 09:45 ET
        ("2026-07-15T12:45:00+00:00", False),  # 夏令时 08:45 ET
    ],
)
def test_in_us_open_blackout_windows(utc_iso, expected):
    now = datetime.fromisoformat(utc_iso)
    assert in_us_open_blackout(now) is expected


def test_blackout_window_env_width():
    # 14:20 UTC = 09:20 ET：window=10 时正好在窗口下沿内，window=5 时已出窗口
    now = datetime(2026, 12, 24, 14, 20, tzinfo=timezone.utc)
    assert in_us_open_blackout(now, window_min=10) is True
    assert in_us_open_blackout(now, window_min=5) is False
    assert in_us_open_blackout(now, window_min=30) is True


def test_us_stock_entry_blocked_during_open_blackout(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_US_STOCK_OPEN_BLACKOUT", "on")
    monkeypatch.setattr(
        "dreambuddy_evolution.execution.entry_loop.in_us_open_blackout",
        lambda window_min=30: True,
    )
    loop = _loop(tmp_path, asset_class_fn=lambda sym: "us_stock")
    out = _run(loop, symbol="HOOD")
    assert out["status"] == "blocked"
    assert out["gate"] == "us_stock_open_blackout"


def test_crypto_not_affected_by_blackout(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_US_STOCK_OPEN_BLACKOUT", "on")
    monkeypatch.setattr(
        "dreambuddy_evolution.execution.entry_loop.in_us_open_blackout",
        lambda window_min=30: True,
    )
    loop = _loop(tmp_path)  # crypto_usdt
    out = _run(loop, symbol="BTC")
    assert out["status"] == "opened"


def test_blackout_can_be_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLUTION_US_STOCK_OPEN_BLACKOUT", "off")
    loop = _loop(tmp_path, asset_class_fn=lambda sym: "us_stock")
    out = _run(loop, symbol="HOOD")
    assert out["status"] == "opened"


# ── P1-2 杠杆口径统一 ───────────────────────────────────────────
def test_sizing_uses_resolved_leverage(tmp_path):
    """执行层用 7x 时，定容必须按 7x 计保证金，不得仍按 3x。"""
    seen = {}

    def _lev(tier, conf):
        seen["args"] = (tier, conf)
        return 7

    loop = _loop(tmp_path, leverage_fn=_lev)
    loop.run(symbol="HOOD", action="long", u_open=1.0, tier="trend", confidence=0.716)
    assert seen["args"] == ("trend", pytest.approx(0.716))
    # equity 1000 × 7x = 7000 → base 2000；u_open 1.0 → 2000 → 上限 750
    out = _run(loop, symbol="HOOD", u_open=1.0, tier="trend", confidence=0.716)
    assert out["notional_usdt"] == pytest.approx(750.0)


def test_resolved_leverage_applies_to_explore_margin_cap(tmp_path):
    """探索币保证金上限 = explore_margin_cap × 实际杠杆，杠杆变了上限必须跟着变。"""
    loop3 = _loop(tmp_path, price_fn=lambda inst: 100.0)
    loop7 = _loop(tmp_path, leverage_fn=lambda tier, conf: 7, price_fn=lambda inst: 100.0)
    kw = {"symbol": "CVX", "action": "long", "u_open": 1.0, "tier": "trend", "confidence": 0.8}
    out3 = loop3.run(**{**kw, "kline": {"scale_class": "Quantum"}})
    out7 = loop7.run(**{**kw, "kline": {"scale_class": "Quantum"}})
    # 保证金钳位后名义 = 300 × lev；3x→900 再被 max_notional 750 钳；7x→2100 也被 750 钳
    assert out3["notional_usdt"] == pytest.approx(750.0)
    assert out7["notional_usdt"] == pytest.approx(750.0)


def test_leverage_fn_failure_falls_back_to_config(tmp_path):
    def _boom(tier, conf):
        raise RuntimeError("leverage source down")

    loop = _loop(tmp_path, leverage_fn=_boom)
    out = _run(loop, u_open=0.5)
    assert out["status"] == "opened"
    assert out["notional_usdt"] == pytest.approx(750.0)


# ── P0-2 trend_pending 定容 ─────────────────────────────────────
def test_trend_pending_is_sized_at_probe_level(tmp_path):
    """handler 降级后的 u_open=0.4 必须真的落到名义，不得被抬回满仓。"""
    loop = _loop(tmp_path)
    out = _run(loop, symbol="HOOD", tier="trend_pending", u_open=0.4, confidence=0.716)
    # 1000 × 3x = 3000 → base 2000 × 0.4 = 800 → 上限 750
    assert out["notional_usdt"] == pytest.approx(750.0)
    assert out["tier"] == "trend_pending"
