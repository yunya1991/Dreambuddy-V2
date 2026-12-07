"""test_event_arbiter_live.py — P1：逐桶提案、live 接入、标签、Kill 与 22 分桶消费。

覆盖用户口径（2026-12-05）：
    * 同一事件对不同资产影响不同：按 event_asset_matrix 逐桶差异化；
    * 只拦开仓：close 不启用；
    * live 需 ALLOW_LIVE；KILL 一键回退；异常 FAIL-OPEN；
    * append-only 标签可回溯；22 按桶消费，禁止跨桶外溢。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.event_arbiter_adapter import (
    build_asset_impacts,
    build_macro_proposals,
)
from event_driven.event_gate_runner import EventGateRunner
from event_driven.news_event_source import NewsTarget, NewsTrack
from event_driven.rate_expectation_chain import RISK_BUCKETS
from event_driven.veto_reader import check_open_block, evaluate_symbol_veto

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _payload(mode: str = "long", event_type: str = "cpi", direction: str = "short"):
    return {
        "view": {},
        "component": {
            "available": True,
            "event_type": event_type,
            "phase": "pre_event",
            "regime": "policy_dominant",
            "direction": direction,
            "strength": 0.80,
            "confidence": 0.70,
            "open_block": "none",
            "tighten_only": False,
            "reason": "test",
            "chain_trace": [],
            "release_at": NOW.isoformat(),
            "event_identity": f"{event_type}|2026-12",
            "expires_at": (NOW + timedelta(hours=72)).isoformat(),
        },
        "open_block": {
            "mode": mode,
            "reason": "test",
            "buckets": list(RISK_BUCKETS),
            "confidence": 0.70,
        },
    }


def _track(targets=None):
    return NewsTrack(
        targets={t.asset_class: t for t in (targets or [])},
        symbol_hits={},
        sentiment_score=0.0,
        as_of=NOW.isoformat(),
        event_meta={},
    )


def _target(bucket="crypto_l1l2", direction="long", strength=0.8):
    return NewsTarget(
        asset_class=bucket,
        direction=direction,
        strength=strength,
        score=strength,
        heat=1.0,
        symbols=("BTC",),
        event_ids=("EV-1",),
    )


def _runner(tmp_path, *, provider=None, mode="live"):
    return EventGateRunner(
        tmp_path / "event_veto_state.json",
        mode=mode,
        macro_provider=provider or (lambda now=None: _payload()),
    )


# ── 1) 逐桶差异化：CPI 热时 crypto/us_stock 强，us_index/us_etf 弱 ─────


def test_macro_proposals_are_bucket_differentiated():
    proposals = build_macro_proposals(_payload(mode="long"), NOW)
    by_bucket = {p.asset_bucket: p for p in proposals}
    # cpi_up：crypto_l1l2 / us_stock 矩阵 -2 → sensitivity 1.0；us_index/us_etf -1 → 0.5
    assert by_bucket["crypto_l1l2"].action == "block_long"
    assert by_bucket["us_stock"].action == "block_long"
    assert by_bucket["crypto_l1l2"].strength == pytest.approx(0.80)
    assert by_bucket["us_index"].strength == pytest.approx(0.40)
    assert by_bucket["us_etf"].strength == pytest.approx(0.40)


def test_asset_impacts_cover_all_buckets_with_blockable_flag():
    impacts = build_asset_impacts(_payload(mode="long"), None, None, NOW)
    assert len(impacts) == 12
    by_bucket = {row["bucket"]: row for row in impacts}
    assert by_bucket["crypto_l1l2"]["sensitivity"] == pytest.approx(1.0)
    assert by_bucket["us_index"]["sensitivity"] == pytest.approx(0.5)
    assert by_bucket["crypto_l1l2"]["block_side"] == "long"
    assert by_bucket["us_index"]["block_side"] == "none"  # 低敏感度只收紧，看板与裁决一致
    assert by_bucket["crypto_l1l2"]["blockable"] is True
    # 2026-12-07 用户确认：precious_metal 升级为可拦截桶（参与 both 模式拦截）
    assert by_bucket["precious_metal"]["blockable"] is True
    # 方向单边模式：矩阵 -1（敏感度0.5）强度折半 < on(0.75) → 只收紧（与 us_index 同口径）
    assert by_bucket["precious_metal"]["block_side"] == "none"
    assert by_bucket["rates_credit"]["blockable"] is False


def test_fomc_easing_blocks_short_side():
    proposals = build_macro_proposals(
        _payload(mode="short", event_type="fomc", direction="long"), NOW
    )
    by_bucket = {p.asset_bucket: p for p in proposals}
    assert by_bucket["crypto_l1l2"].action == "block_short"


def test_precious_metal_blocks_in_both_mode():
    impacts = build_asset_impacts(_payload(mode="both"), None, None, NOW)
    row = {item["bucket"]: item for item in impacts}["precious_metal"]
    assert row["blockable"] is True
    assert row["block_side"] == "both"


def test_precious_metal_blocks_long_under_tightening_direction():
    """加息方向（tightening，贵金属矩阵 -2）→ 只拦多、允许空。"""
    impacts = build_asset_impacts(
        _payload(mode="long", event_type="fomc", direction="short"),
        None,
        None,
        NOW,
    )
    row = {item["bucket"]: item for item in impacts}["precious_metal"]
    assert row["direction"] == "short"
    assert row["blockable"] is True
    assert row["block_side"] == "long"


def test_pm_directional_fallback_with_zero_strength_keeps_block():
    """PM 事前兜底 strength=0 时，看板仍按方向显示拦截（与 legacy open_block 一致）。"""
    payload = _payload(mode="long", event_type="fomc", direction="neutral")
    payload["component"]["strength"] = 0.0
    payload["component"]["confidence"] = 0.6
    payload["component"]["reason"] = "pm_pre_event:pm_hike_expected"
    impacts = build_asset_impacts(payload, None, None, NOW)
    by_bucket = {item["bucket"]: item for item in impacts}
    assert by_bucket["precious_metal"]["block_side"] == "long"
    assert by_bucket["crypto_l1l2"]["block_side"] == "long"


def test_b_news_tighten_is_not_flagged_as_conflict():
    """B 类基准降级为 tighten（无方向意见）时，不得与 A 的方向拦截判为冲突。"""
    impacts = build_asset_impacts(
        _payload(mode="both"),
        _track([_target(bucket="crypto_l1l2", direction="long", strength=0.5)]),
        {"crypto_l1l2": _target(bucket="crypto_l1l2", direction="long", strength=0.5)},
        NOW,
    )
    row = {item["bucket"]: item for item in impacts}["crypto_l1l2"]
    assert row["block_side"] == "both"
    assert row.get("conflict") is not True


# ── 2) live 接入：按桶冲突冻结，其他桶不受影响 ────────────────────────


def test_live_per_bucket_conflict_only_freezes_conflicting_bucket(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT_ARBITER_MODE", "live")
    monkeypatch.setenv("EVENT_ARBITER_ALLOW_LIVE", "1")
    runner = _runner(tmp_path)
    track = _track([_target(bucket="crypto_l1l2", direction="long", strength=0.8)])

    state = runner.update(track, now=NOW)
    block = state["open_block"]
    assert block["mode"] == "by_bucket"
    assert block["by_bucket"]["crypto_l1l2"]["mode"] == "both"  # A 拦多 vs B 利好→冲突
    assert block["by_bucket"]["us_stock"]["mode"] == "long"  # 其他桶不受 crypto 冲突影响
    assert "us_index" not in block["by_bucket"]  # 低敏感桶只收紧，不拦

    # 22 消费：crypto 双向拦；us_stock 只拦多；us_index 不拦
    path = tmp_path / "event_veto_state.json"
    assert evaluate_symbol_veto("BTC", "long", path=path, now=NOW)["vetoed"] is True
    assert evaluate_symbol_veto("BTC", "short", path=path, now=NOW)["vetoed"] is True
    assert evaluate_symbol_veto("AAPL", "long", path=path, now=NOW)["vetoed"] is True
    assert evaluate_symbol_veto("AAPL", "short", path=path, now=NOW)["vetoed"] is False


def test_shadow_keeps_legacy_open_block_and_writes_labels(tmp_path):
    runner = _runner(tmp_path)
    state = runner.update(_track(), now=NOW)
    assert state["open_block"]["mode"] == "long"  # 旧路径保持不变
    assert state["components"]["arbiter"]["applied"] is False
    label = tmp_path / "event_arbiter_decisions.jsonl"
    assert label.exists()
    assert "decision_id" in label.read_text(encoding="utf-8")


def test_live_without_allow_flag_stays_shadow(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT_ARBITER_MODE", "live")
    monkeypatch.delenv("EVENT_ARBITER_ALLOW_LIVE", raising=False)
    runner = _runner(tmp_path)
    state = runner.update(_track(), now=NOW)
    assert state["open_block"]["mode"] == "long"
    assert state["components"]["arbiter"]["reason"] == "live_blocked_by_flag"


def test_kill_switch_falls_back_to_legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT_ARBITER_MODE", "live")
    monkeypatch.setenv("EVENT_ARBITER_ALLOW_LIVE", "1")
    monkeypatch.setenv("EVENT_ARBITER_KILL", "1")
    runner = _runner(tmp_path)
    state = runner.update(_track(), now=NOW)
    assert state["open_block"]["mode"] == "long"
    assert state["components"]["arbiter"]["killed"] is True


def test_live_never_lifts_legacy_block_when_no_proposals(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT_ARBITER_MODE", "live")
    monkeypatch.setenv("EVENT_ARBITER_ALLOW_LIVE", "1")

    import event_driven.event_gate_runner as runner_mod

    monkeypatch.setattr(runner_mod, "build_proposals", lambda *a, **k: [])
    runner = _runner(tmp_path)
    state = runner.update(_track(), now=NOW)
    assert state["open_block"]["mode"] == "long"  # legacy 封锁不被解除
    assert state["components"]["arbiter"]["legacy_guarded"] is True


def test_live_does_not_downgrade_legacy_both(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT_ARBITER_MODE", "live")
    monkeypatch.setenv("EVENT_ARBITER_ALLOW_LIVE", "1")

    import event_driven.event_gate_runner as runner_mod

    monkeypatch.setattr(runner_mod, "build_proposals", lambda *a, **k: [])
    runner = EventGateRunner(
        tmp_path / "event_veto_state.json",
        mode="live",
        macro_provider=lambda now=None: _payload(mode="both"),
    )
    state = runner.update(_track(), now=NOW)
    assert state["open_block"]["mode"] == "both"
    assert state["components"]["arbiter"]["legacy_guarded"] is True


def test_legacy_direction_conflict_freezes_both(tmp_path):
    runner = _runner(tmp_path)
    block, guarded = runner._guard_legacy_block({"mode": "short"}, {"mode": "long"}, "A1")
    assert guarded is True
    assert block["mode"] == "both"
    assert block["reason"] == "legacy_direction_conflict"


def test_arbiter_exception_fails_open(tmp_path, monkeypatch):
    monkeypatch.setenv("EVENT_ARBITER_MODE", "live")
    monkeypatch.setenv("EVENT_ARBITER_ALLOW_LIVE", "1")

    import event_driven.event_gate_runner as runner_mod

    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(runner_mod, "build_proposals", _boom)
    runner = _runner(tmp_path)
    state = runner.update(_track(), now=NOW)
    assert state["open_block"]["mode"] == "long"  # 回退 legacy
    assert state["components"]["arbiter"]["error"] == "RuntimeError"


# ── 3) veto_reader 分桶消费 ─────────────────────────────────────────


def test_veto_reader_by_bucket_has_no_cross_bucket_spillover():
    view = {
        "enforce": True,
        "state": "active",
        "audit_id": "A1",
        "open_block": {
            "mode": "by_bucket",
            "by_bucket": {
                "crypto_l1l2": {
                    "mode": "both",
                    "reason": "conflict_freeze",
                    "decision_id": "d-crypto",
                },
                "us_stock": {
                    "mode": "long",
                    "reason": "directional_block_long",
                    "decision_id": "d-stock",
                },
            },
        },
    }
    hit = check_open_block(view, "BTC", "long", asset_class="crypto_l1l2")
    assert hit and hit["decision_id"] == "d-crypto"
    assert check_open_block(view, "BTC", "short", asset_class="crypto_l1l2")
    assert check_open_block(view, "AAPL", "long", asset_class="us_stock")
    assert check_open_block(view, "AAPL", "short", asset_class="us_stock") is None
    # 未列出的桶不拦（禁止外溢）
    assert check_open_block(view, "SPY", "long", asset_class="us_index") is None
