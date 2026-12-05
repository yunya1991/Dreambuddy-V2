"""test_close_intent.py — P1-3 平仓意图生成契约（SPEC-29 §4.4 / §6.0-§6.2）。

覆盖：逆向持仓命中、同向保留、强度边界、shadow 不产单、非 50 域忽略、
domain 缺失回退推断、类别无 target、批量限流与排序、decision_id 幂等键。
"""

from __future__ import annotations

from datetime import datetime, timezone

from event_driven.close_intent import enumerate_close_intents

NOW = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)


def _view(**overrides):
    payload = {
        "enforce": True,
        "mode": "live",
        "state": "active",
        "audit_id": "EG-TEST-0001",
        "threshold_on": 0.75,
        "targets": [
            {
                "asset_class": "crypto_l1l2",
                "direction": "long",
                "strength": 0.82,
                "event_ids": ["EV-20261130-01"],
            }
        ],
    }
    payload.update(overrides)
    return payload


def _pos(inst_id="BTC-USDT-SWAP", pos_side="short", qty=3.0, domain="50", avg_entry=100.0):
    return {
        "inst_id": inst_id,
        "pos_side": pos_side,
        "qty": qty,
        "domain": domain,
        "avg_entry": avg_entry,
    }


def test_reverse_position_generates_close_intent():
    intents = enumerate_close_intents(_view(), [_pos()], now=NOW)
    assert len(intents) == 1
    intent = intents[0]
    assert intent["source"] == "29-event-gate"
    assert intent["action"] == "close"
    assert intent["direction"] == "short"
    assert intent["pos_side"] == "short"
    assert intent["sz"] == 3.0
    assert intent["payload"]["reduce_only"] is True
    assert intent["payload"]["veto_audit_id"] == "EG-TEST-0001"
    assert intent["payload"]["event_ids"] == ["EV-20261130-01"]
    assert intent["decision_id"] == "29veto|BTC-USDT-SWAP|short|EV-20261130-01|20261130"
    assert "强度 0.82" in intent["reason"]


def test_same_direction_position_is_kept():
    assert enumerate_close_intents(_view(), [_pos(pos_side="long")], now=NOW) == []


def test_strength_below_threshold_is_kept():
    view = _view(targets=[{"asset_class": "crypto_l1l2", "direction": "long", "strength": 0.74}])
    assert enumerate_close_intents(view, [_pos()], now=NOW) == []


def test_shadow_mode_generates_nothing():
    assert enumerate_close_intents(_view(enforce=False), [_pos()], now=NOW) == []


def test_non_managed_domain_is_ignored():
    assert enumerate_close_intents(_view(), [_pos(domain="23")], now=NOW) == []


def test_missing_domain_falls_back_to_managed_symbols():
    inferred = enumerate_close_intents(
        _view(), [_pos(domain="")], now=NOW, managed_symbols={"BTC-USDT-SWAP"}
    )
    assert len(inferred) == 1
    assert inferred[0]["payload"]["source_inferred"] is True

    unknown = enumerate_close_intents(_view(), [_pos(domain="")], now=NOW, managed_symbols={"ETH"})
    assert unknown == []


def test_class_without_target_is_kept():
    positions = [_pos(inst_id="CL-USDT-SWAP", pos_side="short", qty=5.0)]
    assert enumerate_close_intents(_view(), positions, now=NOW) == []


def test_zero_qty_is_ignored():
    assert enumerate_close_intents(_view(), [_pos(qty=0.0)], now=NOW) == []


def test_batch_limit_and_sort_by_strength_times_notional():
    positions = [
        _pos(inst_id="DOGE-USDT-SWAP", qty=1.0),
        _pos(inst_id="AVAX-USDT-SWAP", qty=10.0),
        _pos(inst_id="PEPE-USDT-SWAP", qty=5.0),
    ]
    view = _view(
        targets=[
            {
                "asset_class": "crypto_l3l4",
                "direction": "long",
                "strength": 0.9,
                "event_ids": ["EV-L4"],
            }
        ]
    )
    # 幂等键含 inst_id，不同标的不会互相去重
    intents = enumerate_close_intents(view, positions, now=NOW, max_batch=2)
    assert [item["symbol"] for item in intents] == ["AVAX-USDT-SWAP", "PEPE-USDT-SWAP"]
    assert len({item["decision_id"] for item in intents}) == 2


def test_duplicate_position_rows_are_deduplicated():
    row = _pos()
    intents = enumerate_close_intents(_view(), [row, dict(row)], now=NOW)
    assert len(intents) == 1


# ── REVIEW P1-6：敞口比例限流 ─────────────────────────────────


def _five_positions(qty: float = 1.0, avg_entry: float = 100.0) -> list[dict]:
    symbols = ["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "BNB-USDT-SWAP", "XRP-USDT-SWAP"]
    return [_pos(inst_id=symbol, qty=qty, avg_entry=avg_entry) for symbol in symbols]


def test_notional_ratio_limits_cumulative():
    intents = enumerate_close_intents(_view(), _five_positions(), now=NOW, max_notional_ratio=0.30)
    # 总敞口 500，预算 150，单笔 100 → 只允许第一笔
    assert len(intents) == 1


def test_notional_ratio_allows_first_intent_even_if_over_budget():
    intents = enumerate_close_intents(
        _view(), _five_positions(qty=10.0), now=NOW, max_notional_ratio=0.30
    )
    assert len(intents) == 1  # 单笔 1000 > 预算 900，但至少平一笔


def test_notional_ratio_none_keeps_max_batch():
    intents = enumerate_close_intents(_view(), _five_positions(), now=NOW, max_batch=2)
    assert len(intents) == 2


def test_hard_cap_bounds_ratio_mode():
    intents = enumerate_close_intents(
        _view(), _five_positions(), now=NOW, max_notional_ratio=1.0, max_batch=20, hard_cap=3
    )
    assert len(intents) == 3


# ================================================================
# ADV：单轮名义 ≤ 5% × 候选标的近 20 日均量（名义额）
# ================================================================


def test_adv_ratio_limits_round_notional():
    """敞口预算宽松(100%)时，ADV 5% 成为更紧约束：总敞口 500 / ADV 500 → 只平 1 笔。"""
    adv = {item["inst_id"]: 100.0 for item in _five_positions()}
    intents = enumerate_close_intents(
        _view(),
        _five_positions(),
        now=NOW,
        max_notional_ratio=1.0,
        max_adv_ratio=0.05,
        adv_by_symbol=adv,
    )
    assert len(intents) == 1


def test_adv_missing_falls_back_to_exposure_only():
    """ADV 数据缺失 → 不施加 ADV 限流（FAIL-OPEN），按敞口预算放行全部候选。"""
    intents = enumerate_close_intents(
        _view(),
        _five_positions(),
        now=NOW,
        max_notional_ratio=1.0,
        max_adv_ratio=0.05,
        adv_by_symbol=None,
    )
    assert len(intents) == 3  # BTC/ETH/SOL 三个 crypto 桶候选全部放行


def test_exposure_budget_takes_min_over_adv():
    """敞口预算 150 比 ADV 预算 500 更紧 → 取敞口预算，只平 1 笔。"""
    adv = {item["inst_id"]: 100.0 for item in _five_positions()}
    intents = enumerate_close_intents(
        _view(),
        _five_positions(),
        now=NOW,
        max_notional_ratio=0.30,
        max_adv_ratio=1.0,
        adv_by_symbol=adv,
    )
    assert len(intents) == 1


def test_adv_ratio_none_keeps_exposure_budget():
    adv = {item["inst_id"]: 1.0 for item in _five_positions()}
    intents = enumerate_close_intents(
        _view(),
        _five_positions(),
        now=NOW,
        max_notional_ratio=1.0,
        max_adv_ratio=None,
        adv_by_symbol=adv,
    )
    assert len(intents) == 3


# ================================================================
# G-05：tranche + 执行留痕字段 + cap_round 限流
# ================================================================


def test_intent_carries_tranche_and_trace_fields():
    hint = {
        "cap_round": 0.255,
        "vol_state_id": "vs-abc",
        "linkage_id": "lk-def",
        "beta": 1.2,
        "rho": 0.44,
    }
    intents = enumerate_close_intents(_view(execution_hint=hint), [_pos()], now=NOW, tranche=2)
    intent = intents[0]
    assert intent["tranche"] == 2
    payload = intent["payload"]
    assert payload["cap_round"] == 0.255
    assert payload["tranche"] == 2
    assert payload["vol_state_id"] == "vs-abc"
    assert payload["linkage_id"] == "lk-def"
    assert payload["beta"] == 1.2
    assert payload["rho"] == 0.44


def test_cap_round_from_view_limits_round_notional():
    """cap_round=15% → 总敞口 500 时预算 75，单轮只允许第一笔（防死锁）。"""
    intents = enumerate_close_intents(
        _view(execution_hint={"cap_round": 0.15}), _five_positions(), now=NOW
    )
    assert len(intents) == 1


# ================================================================
# H4：实盘平仓测试 position 白名单（SPEC §4.2 / 硬约束 H4）
# 白名单键 = f"{inst_id}:{pos_side}"；None=不过滤（生产），空集=零平仓（安全默认）
# ================================================================


def test_allowed_keys_none_keeps_current_behavior():
    """allowed_keys=None（默认）= 生产模式，不按白名单过滤，逆向仓照常命中。"""
    intents = enumerate_close_intents(_view(), [_pos()], now=NOW, allowed_keys=None)
    assert len(intents) == 1


def test_allowed_keys_empty_set_blocks_every_position():
    """白名单显式空集 → 零平仓意图（灰度/测试武装前的安全默认）。"""
    positions = [_pos(inst_id="BTC-USDT-SWAP"), _pos(inst_id="ETH-USDT-SWAP")]
    assert enumerate_close_intents(_view(), positions, now=NOW, allowed_keys=set()) == []


def test_allowed_keys_keeps_only_whitelisted_positions():
    """只放行白名单键命中的逆向持仓；非白名单逆向仓一律保留（不被平）。"""
    whitelist = {"BTC-USDT-SWAP:short", "ETH-USDT-SWAP:short"}
    positions = [
        _pos(inst_id="BTC-USDT-SWAP", pos_side="short"),  # 命中
        _pos(inst_id="ETH-USDT-SWAP", pos_side="short"),  # 命中
        _pos(inst_id="SOL-USDT-SWAP", pos_side="short"),  # 逆向但不在白名单 → 保留
    ]
    intents = enumerate_close_intents(_view(), positions, now=NOW, allowed_keys=whitelist)
    assert {item["symbol"] for item in intents} == {"BTC-USDT-SWAP", "ETH-USDT-SWAP"}
    # SOL 逆向仓未被平
    assert all(item["symbol"] != "SOL-USDT-SWAP" for item in intents)


def test_allowed_keys_matches_inst_id_and_pos_side_jointly():
    """同标的反向边不命中：白名单 BTC:short 不放行 BTC:long。"""
    whitelist = {"BTC-USDT-SWAP:short"}
    positions = [
        _pos(inst_id="BTC-USDT-SWAP", pos_side="short"),  # 命中
        _pos(inst_id="BTC-USDT-SWAP", pos_side="long"),  # 同向（target=long）本就保留
    ]
    intents = enumerate_close_intents(_view(), positions, now=NOW, allowed_keys=whitelist)
    assert len(intents) == 1
    assert intents[0]["pos_side"] == "short"
