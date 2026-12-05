"""test_pm_overlay_runtime.py — 运行时 provider 工厂门控（RED）。

验证模式门控、enforce 门禁挡回 shadow、FAIL-OPEN、component 审计结构。
数据层用 fake fetcher 注入，不依赖真实 DAL。
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.pm_overlay_runtime as m

    return m


def _fake_fetcher(data):
    """返回固定数据的 fetcher；data=None 模拟无数据。"""

    def _fn(moment, macro_component):
        return data

    return _fn


def _boom_fetcher():
    def _fn(moment, macro_component):
        raise RuntimeError("dal down")

    return _fn


def _macro(direction="short", event_type="cpi"):
    return {
        "phase": "pre_event",
        "direction": direction,
        "event_type": event_type,
        "confidence": 0.7,
    }


# ── 模式门控 ─────────────────────────────────────────────────────────


def test_off_mode_hint_always_none():
    data = {"p_mkt": 0.85, "n_eff": 3.0, "disp": 0.02, "action": "below"}
    provider = _mod().make_pm_overlay_provider(mode="off", consensus_fetcher=_fake_fetcher(data))
    out = provider(NOW, _macro("short"))
    assert out["state"] == "off"
    assert out["veto_hint"]["mode"] == "none"
    assert out["component"]["p_mkt"] == 0.85  # 审计仍记录


def test_shadow_mode_hint_none_even_on_conflict():
    # below + p_mkt=0.85 → dir_mkt=-1；sys short → +1 → 反向 conflict block
    data = {"p_mkt": 0.85, "n_eff": 3.0, "disp": 0.02, "action": "below"}
    provider = _mod().make_pm_overlay_provider(mode="shadow", consensus_fetcher=_fake_fetcher(data))
    out = provider(NOW, _macro("short"))
    assert out["state"] == "shadow"
    assert out["veto_hint"]["mode"] == "none"  # shadow 不生效
    assert out["component"]["conflict"]["state"] == "conflict"


def test_enforce_allowed_passes_through_hint():
    data = {"p_mkt": 0.85, "n_eff": 3.0, "disp": 0.02, "action": "below"}
    provider = _mod().make_pm_overlay_provider(
        mode="enforce",
        allow_enforce=True,
        consensus_fetcher=_fake_fetcher(data),
    )
    out = provider(NOW, _macro("short"))
    assert out["state"] == "enforce"
    assert out["veto_hint"]["mode"] == "block"


# ── enforce 门禁（allow_enforce=False 挡回 shadow）───────────────────


def test_enforce_blocked_by_gate_downgrades_to_shadow():
    data = {"p_mkt": 0.85, "n_eff": 3.0, "disp": 0.02, "action": "below"}
    provider = _mod().make_pm_overlay_provider(
        mode="enforce",
        allow_enforce=False,
        consensus_fetcher=_fake_fetcher(data),
    )
    out = provider(NOW, _macro("short"))
    assert out["state"] == "enforce"  # 配置态仍是 enforce（审计可追溯）
    assert out["component"]["gate_blocked"] is True
    assert out["veto_hint"]["mode"] == "none"  # 实际不生效


def test_invalid_mode_fails_closed_to_off():
    data = {"p_mkt": 0.85, "n_eff": 3.0, "disp": 0.02, "action": "below"}
    provider = _mod().make_pm_overlay_provider(mode="bogus", consensus_fetcher=_fake_fetcher(data))
    out = provider(NOW, _macro("short"))
    assert out["state"] == "off"
    assert out["veto_hint"]["mode"] == "none"


# ── FAIL-OPEN ────────────────────────────────────────────────────────


def test_no_data_returns_insufficient():
    provider = _mod().make_pm_overlay_provider(
        mode="enforce",
        allow_enforce=True,
        consensus_fetcher=_fake_fetcher(None),
    )
    out = provider(NOW, _macro("short"))
    assert out["component"]["available"] is False
    assert out["veto_hint"]["mode"] == "none"


def test_fetcher_exception_fails_open():
    provider = _mod().make_pm_overlay_provider(
        mode="enforce",
        allow_enforce=True,
        consensus_fetcher=_boom_fetcher(),
    )
    out = provider(NOW, _macro("short"))
    assert out["component"]["degraded"] is True
    assert out["veto_hint"]["mode"] == "none"


def test_macro_without_direction_skips():
    data = {"p_mkt": 0.85, "n_eff": 3.0, "disp": 0.02, "action": "below"}
    provider = _mod().make_pm_overlay_provider(
        mode="enforce", allow_enforce=True, consensus_fetcher=_fake_fetcher(data)
    )
    out = provider(NOW, {"phase": "pre_event", "event_type": "cpi"})  # 无 direction
    assert out["component"]["available"] is False
    assert "no_macro_direction" in out["component"]["reason"]
    assert out["veto_hint"]["mode"] == "none"


def test_empty_macro_skips():
    provider = _mod().make_pm_overlay_provider(mode="shadow", consensus_fetcher=_fake_fetcher({}))
    out = provider(NOW, {})
    assert out["veto_hint"]["mode"] == "none"
