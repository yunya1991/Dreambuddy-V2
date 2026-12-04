"""宏观轨武装档位（open-block-only）单元测试。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §4.2
阶段：先实现拒绝开仓（open_block 生产生效），平仓仍影子。
"""

from __future__ import annotations

from event_driven.macro_arming import resolve_macro_provider


def _raw() -> dict:
    return {
        "view": {"crypto_l1l2": {"direction": "short"}},
        "component": {"direction": "short", "phase": "pre_event", "confidence": 0.3},
        "open_block": {"mode": "both", "reason": "no_consensus", "buckets": ["crypto_l1l2"]},
    }


def test_full_live_returns_raw_provider():
    raw = _raw()
    provider = resolve_macro_provider(
        raw_provider=lambda _moment: raw,
        mode="live",
        macro_live=True,
        open_block_live=False,
    )
    payload = provider(None)
    assert payload["view"] == raw["view"]
    assert payload["open_block"] == raw["open_block"]


def test_open_block_only_keeps_block_but_drops_direction():
    raw = _raw()
    provider = resolve_macro_provider(
        raw_provider=lambda _moment: raw,
        mode="live",
        macro_live=False,
        open_block_live=True,
    )
    payload = provider(None)
    # open_block 真实保留 → 50/22 开仓拦截生效
    assert payload["open_block"] == raw["open_block"]
    # 方向信号置空 → 不产生驱动平仓的 targets
    assert payload["view"] == {}
    assert payload["component"]["audit_only"] is False
    assert payload["component"]["direction_audit_only"] is True
    # 审计字段仍保留，便于复盘
    assert payload["component"]["direction"] == "short"


def test_default_audit_only_when_not_armed():
    raw = _raw()
    provider = resolve_macro_provider(
        raw_provider=lambda _moment: raw,
        mode="live",
        macro_live=False,
        open_block_live=False,
    )
    payload = provider(None)
    assert payload["open_block"] == {"mode": "none", "reason": "macro_live_not_armed"}
    assert payload["view"] == {}
    assert payload["component"]["audit_only"] is True


def test_shadow_mode_never_arms_open_block():
    raw = _raw()
    provider = resolve_macro_provider(
        raw_provider=lambda _moment: raw,
        mode="shadow",
        macro_live=True,
        open_block_live=True,
    )
    payload = provider(None)
    assert payload["open_block"]["mode"] == "none"


def test_input_payload_not_mutated():
    raw = _raw()
    snapshot = {
        "view": dict(raw["view"]),
        "component": dict(raw["component"]),
        "open_block": dict(raw["open_block"]),
    }
    provider = resolve_macro_provider(
        raw_provider=lambda _moment: raw,
        mode="live",
        macro_live=False,
        open_block_live=True,
    )
    provider(None)
    assert raw == snapshot
