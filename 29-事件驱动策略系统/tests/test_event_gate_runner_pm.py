"""test_event_gate_runner_pm.py — PM overlay 接入 EventGateRunner（RED）。

SPEC-29 PM 接入事件风控 v0.1 §3.2 / 评审 G1。验证：
  * provider 默认 None → 零侵入（无 pm_overlay 字段）
  * off/shadow → 只写 components.pm_overlay，open_block/targets/execution_hint 不变
  * enforce block → open_block 变 both（仅 none→both，不解除已有封锁）
  * enforce tighten → execution_hint.tighten_only=True
  * provider 异常 / insufficient → FAIL-OPEN，不改决策
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

NOW = datetime(2026, 12, 5, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.event_gate_runner as m

    return m


def _target(bucket="crypto_l1l2", direction="short", strength=0.8, symbols=("BTC",)):
    from event_driven.news_event_source import NewsTarget

    return NewsTarget(
        asset_class=bucket,
        direction=direction,
        strength=strength,
        score=-strength,
        heat=1.0,
        symbols=tuple(symbols),
        event_ids=("EV-1",),
    )


def _track(targets=None):
    from event_driven.news_event_source import NewsTrack

    return NewsTrack(
        targets={t.asset_class: t for t in (targets or [])},
        symbol_hits={},
        sentiment_score=0.3,
        as_of=NOW.isoformat(),
    )


def _macro_provider(direction="short", open_block_mode="none"):
    def _fn(moment):
        return {
            "component": {"phase": "pre_event", "direction": direction, "confidence": 0.7},
            "open_block": {"mode": open_block_mode},
            "view": {},
        }

    return _fn


def _pm_provider(state="shadow", hint_mode="none", reason="test", degraded=False):
    def _fn(moment, macro_component):
        return {
            "state": state,
            "component": {
                "available": True,
                "degraded": degraded,
                "state": state,
                "reason": reason,
            },
            "veto_hint": {"mode": hint_mode, "reason": reason},
            "degraded": degraded,
        }

    return _fn


def _runner(tmp_path, **kwargs):
    return _mod().EventGateRunner(tmp_path / "event_veto_state.json", **kwargs)


# ── 零侵入 / off / shadow ───────────────────────────────────────────


def test_no_provider_means_no_pm_overlay_key(tmp_path):
    state = _runner(tmp_path).update(_track([_target()]), now=NOW)
    assert "pm_overlay" not in state["components"]
    assert state["open_block"]["mode"] == "none"


def test_off_mode_writes_component_but_does_not_block(tmp_path):
    calls = {}

    def provider(moment, macro_component):
        calls["macro_dir"] = macro_component.get("direction")
        return _pm_provider(state="off", hint_mode="block")(moment, macro_component)

    state = _runner(
        tmp_path,
        macro_provider=_macro_provider("short"),
        pm_overlay_provider=provider,
    ).update(_track([_target()]), now=NOW)
    assert calls["macro_dir"] == "short"
    assert state["components"]["pm_overlay"]["state"] == "off"
    # off 不拦截
    assert state["open_block"]["mode"] == "none"
    assert "execution_hint" not in state or not state["execution_hint"].get("tighten_only")


def test_shadow_mode_does_not_change_open_block(tmp_path):
    state = _runner(
        tmp_path,
        macro_provider=_macro_provider("short"),
        pm_overlay_provider=_pm_provider(state="shadow", hint_mode="block"),
    ).update(_track([_target()]), now=NOW)
    assert state["components"]["pm_overlay"]["state"] == "shadow"
    assert state["open_block"]["mode"] == "none"


# ── enforce ──────────────────────────────────────────────────────────


def test_enforce_block_sets_open_block_both(tmp_path):
    state = _runner(
        tmp_path,
        macro_provider=_macro_provider("short"),
        pm_overlay_provider=_pm_provider(state="enforce", hint_mode="block", reason="opposite"),
    ).update(_track([_target()]), now=NOW)
    assert state["components"]["pm_overlay"]["state"] == "enforce"
    assert state["open_block"]["mode"] == "both"
    assert "pm_conflict" in state["open_block"]["reason"]


def test_enforce_tighten_sets_tighten_only(tmp_path):
    state = _runner(
        tmp_path,
        macro_provider=_macro_provider("short"),
        pm_overlay_provider=_pm_provider(state="enforce", hint_mode="tighten"),
    ).update(_track([_target()]), now=NOW)
    assert state["open_block"]["mode"] == "none"  # tighten 不 block
    assert state["execution_hint"]["tighten_only"] is True


def test_enforce_does_not_unblock_existing_both(tmp_path):
    # 已有 macro open_block=both，enforce 但 hint=none → 保持 both（不解除）
    state = _runner(
        tmp_path,
        macro_provider=_macro_provider("short", open_block_mode="both"),
        pm_overlay_provider=_pm_provider(state="enforce", hint_mode="none"),
    ).update(_track([_target()]), now=NOW)
    assert state["open_block"]["mode"] == "both"


def test_enforce_insufficient_does_not_block(tmp_path):
    state = _runner(
        tmp_path,
        macro_provider=_macro_provider("short"),
        pm_overlay_provider=_pm_provider(state="enforce", hint_mode="none", reason="insufficient"),
    ).update(_track([_target()]), now=NOW)
    assert state["open_block"]["mode"] == "none"


# ── FAIL-OPEN ────────────────────────────────────────────────────────


def test_provider_exception_fails_open(tmp_path):
    def boom(moment, macro_component):
        raise RuntimeError("pm provider down")

    state = _runner(
        tmp_path,
        macro_provider=_macro_provider("short"),
        pm_overlay_provider=boom,
    ).update(_track([_target()]), now=NOW)
    comp = state["components"]["pm_overlay"]
    assert comp["available"] is False
    assert comp["degraded"] is True
    assert state["open_block"]["mode"] == "none"


def test_enforce_degraded_does_not_block(tmp_path):
    state = _runner(
        tmp_path,
        macro_provider=_macro_provider("short"),
        pm_overlay_provider=_pm_provider(state="enforce", hint_mode="block", degraded=True),
    ).update(_track([_target()]), now=NOW)
    assert state["open_block"]["mode"] == "none"


def test_skips_when_macro_component_missing(tmp_path):
    # 无 macro_component 时不调用 pm provider（无 dir_sys 可比）
    called = {"n": 0}

    def provider(moment, macro_component):
        called["n"] += 1
        return _pm_provider(state="enforce", hint_mode="block")(moment, macro_component)

    state = _runner(tmp_path, pm_overlay_provider=provider).update(_track([_target()]), now=NOW)
    assert called["n"] == 0
    assert "pm_overlay" not in state["components"]
