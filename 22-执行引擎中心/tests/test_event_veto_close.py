"""22 事件门禁平仓执行器测试（SPEC-29 §4.4 / §6 / §7.4）。

覆盖：逆向持仓平仓 + 留痕、同向保留、shadow 不执行、5min 幂等、
超窗重试、失败重试 1 次并告警、kill-switch、持仓读取失败告警。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))

from event_veto_close import EventVetoCloseExecutor  # noqa: E402

NOW = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)


class _Result:
    def __init__(self, executed=True, reason="ok", reason_code="PASSED", order_result=None):
        self.executed = executed
        self.reason = reason
        self.reason_code = reason_code
        self.order_result = (
            order_result if order_result is not None else {"ok": True, "avg_px": 101.5}
        )


class _Gateway:
    def __init__(self, results=None):
        self.calls = []
        self.cancel_calls = []
        self._results = list(results or [])

    def cancel_algo_orders(self, inst_id=None, source=""):
        self.cancel_calls.append((inst_id, source))
        return {"ok": True}

    def submit(self, decision):
        self.calls.append(decision)
        if self._results:
            return self._results.pop(0)
        return _Result()


class _Ledger:
    def __init__(self, positions=None, error=None):
        self._positions = positions or []
        self._error = error

    def list_domain_positions(self, domain=None, include_closed=False):
        if self._error:
            raise RuntimeError(self._error)
        return [
            dict(item) for item in self._positions if not domain or item.get("domain") == domain
        ]


def _position(inst_id="BTC-USDT-SWAP", pos_side="short", qty=3.0, domain="50"):
    return {
        "inst_id": inst_id,
        "pos_side": pos_side,
        "qty": qty,
        "domain": domain,
        "avg_entry": 100.0,
    }


def _state_file(
    tmp_path,
    *,
    mode="live",
    state="active",
    strength=0.82,
    age_s=10,
    execution_hint=None,
    elapsed_h=None,
):
    moment = datetime.fromtimestamp(NOW.timestamp() - age_s, tz=timezone.utc)
    target = {
        "asset_class": "crypto_l1l2",
        "direction": "long",
        "strength": strength,
        "event_ids": ["EV-20261130-01"],
    }
    if elapsed_h is not None:
        target["pulse"] = {"elapsed_h": elapsed_h, "half_life_h": 24.0}
    payload = {
        "schema_version": "1.1",
        "updated_at": moment.isoformat(),
        "mode": mode,
        "state": state,
        "thresholds": {"on": 0.75, "off": 0.55},
        "targets": [target],
        "audit_id": "EG-TEST-22",
        "degraded": False,
    }
    if execution_hint is not None:
        payload["execution_hint"] = execution_hint
    path = tmp_path / "event_veto_state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _recorder(sink):
    def _fn(level, message, details=None):
        sink.append((level, message, details))

    return _fn


def _executor(tmp_path, gateway, ledger, alerts=None, *, state_path=None, **kwargs):
    return EventVetoCloseExecutor(
        gateway,
        ledger,
        state_path=state_path or _state_file(tmp_path),
        closes_path=tmp_path / "event_gate_closes.jsonl",
        audit_path=tmp_path / "event_gate_close_audit.jsonl",
        alert_fn=_recorder(alerts if alerts is not None else []),
        sleep_fn=lambda _s: None,
        **kwargs,
    )


def test_opposite_position_closed_and_recorded(tmp_path):
    gateway = _Gateway()
    alerts = []
    executor = _executor(tmp_path, gateway, _Ledger([_position()]), alerts)

    out = executor.run_once(now=NOW)

    assert out["closed"] == 1
    assert gateway.cancel_calls == [("BTC-USDT-SWAP", "29-event-gate")]
    assert len(gateway.calls) == 1
    decision = gateway.calls[0]
    assert decision["action"] == "close"
    assert decision["pos_side"] == "short"
    assert decision["sz"] == 3.0
    assert decision["payload"]["reduce_only"] is True

    lines = (tmp_path / "event_gate_closes.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["symbol"] == "BTC-USDT-SWAP"
    assert record["pos_side"] == "short"
    assert record["qty"] == 3.0
    assert record["entry_px"] == 100.0
    assert record["close_px"] == 101.5
    assert record["event_id"] == "EV-20261130-01"
    assert record["veto_strength"] == 0.82
    assert record["audit_id"] == "EG-TEST-22"
    assert record["decision_id"].startswith("29veto|BTC-USDT-SWAP|short|")
    assert record["latency_ms"] >= 0
    assert alerts and alerts[0][0] == "P2"


def test_close_record_carries_vol_linkage_trace(tmp_path):
    """G-05：平仓留痕必须带 vol_state_id/linkage_id/beta/rho/cap_round/tranche。"""
    hint = {
        "cap_round": 0.255,
        "vol_state_id": "vs-abc",
        "linkage_id": "lk-def",
        "beta": 1.2,
        "rho": 0.44,
    }
    state_path = _state_file(tmp_path, execution_hint=hint)
    executor = _executor(
        tmp_path, _Gateway(), _Ledger([_position()]), alerts=[], state_path=state_path
    )

    out = executor.run_once(now=NOW)
    assert out["closed"] == 1
    record = json.loads(
        (tmp_path / "event_gate_closes.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert record["cap_round"] == 0.255
    assert record["tranche"] == 1
    assert record["vol_state_id"] == "vs-abc"
    assert record["linkage_id"] == "lk-def"
    assert record["beta"] == 1.2
    assert record["rho"] == 0.44


def test_close_record_carries_event_elapsed_hours(tmp_path):
    """G-12：平仓留痕带 elapsed_h / event_time，供半衰期标定使用。"""
    state_path = _state_file(tmp_path, elapsed_h=6.0)
    executor = _executor(tmp_path, _Gateway(), _Ledger([_position()]), state_path=state_path)

    out = executor.run_once(now=NOW)

    assert out["closed"] == 1
    record = json.loads(
        (tmp_path / "event_gate_closes.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert record["elapsed_h"] == 6.0
    expected_event_time = NOW.replace(hour=4, minute=0).isoformat()
    assert record["event_time"] == expected_event_time


def test_same_direction_position_kept(tmp_path):
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position(pos_side="long")]))
    out = executor.run_once(now=NOW)
    assert out["closed"] == 0
    assert gateway.calls == []


def test_shadow_mode_does_not_close(tmp_path):
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position()]))
    executor.state_path = _state_file(tmp_path, mode="shadow")
    out = executor.run_once(now=NOW)
    assert out["skipped"] == "not_enforcing"
    assert gateway.calls == []


def test_idempotent_within_five_minutes(tmp_path):
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position()]))

    first = executor.run_once(now=NOW)
    second = executor.run_once(now=NOW)

    assert first["closed"] == 1
    assert second["closed"] == 0
    assert len(gateway.calls) == 1
    assert second["results"][0]["skipped"] == "idempotent"


def test_does_not_reclose_same_position_after_window(tmp_path):
    """账本未刷新时，同一决策/同一持仓只平一次，不再每 5min 重复下单+刷告警。"""
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position()]))
    executor.run_once(now=NOW)
    out = executor.run_once(now=NOW.replace(minute=10))
    assert out["closed"] == 0
    assert len(gateway.calls) == 1
    assert out["results"][0]["skipped"] == "already_closed"


def test_recloses_when_position_size_or_entry_changes(tmp_path):
    """仓位变大或开仓价变化 → 视为新仓，允许再次平仓。"""
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position()]))
    executor.run_once(now=NOW)
    executor.ledger = _Ledger([_position(qty=5.0)])
    out = executor.run_once(now=NOW.replace(minute=10))
    assert out["closed"] == 1
    assert len(gateway.calls) == 2


def test_failure_retries_once_and_alerts(tmp_path):
    gateway = _Gateway([_Result(executed=False, reason="boom", reason_code="X")] * 2)
    alerts = []
    executor = _executor(tmp_path, gateway, _Ledger([_position()]), alerts)

    out = executor.run_once(now=NOW)

    assert out["failed"] == 1
    assert len(gateway.calls) == 2
    assert any(item[0] == "P1" for item in alerts)
    assert (tmp_path / "event_gate_closes.jsonl").exists() is False
    audit = (tmp_path / "event_gate_close_audit.jsonl").read_text(encoding="utf-8")
    assert "close_failed" in audit


def test_kill_switch_blocks_execution(tmp_path, monkeypatch):
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position()]))
    monkeypatch.setenv("29_EVENT_GATE_KILL", "1")
    out = executor.run_once(now=NOW)
    assert out["skipped"] == "kill_switch"
    assert gateway.calls == []


def test_execution_hint_reads_and_only_tightens_batch(tmp_path):
    state_path = tmp_path / "event_veto_state.json"
    state_path.write_text(
        json.dumps({"execution_hint": {"close_batch_max": 2, "close_allowed": True}}),
        encoding="utf-8",
    )
    executor = EventVetoCloseExecutor(_Gateway(), _Ledger(), state_path=state_path, max_batch=5)
    hint = executor._execution_hint()
    assert hint["close_batch_max"] == 2
    assert executor._effective_max_batch(hint) == 2
    # hint 不能放大上限
    assert executor._effective_max_batch({"close_batch_max": 9}) == 5


def test_execution_hint_missing_is_fail_open(tmp_path):
    executor = EventVetoCloseExecutor(
        _Gateway(), _Ledger(), state_path=tmp_path / "missing.json", max_batch=4
    )
    assert executor._execution_hint() == {}
    assert executor._effective_max_batch({}) == 4


def test_notional_ratio_defaults_enabled():
    executor = EventVetoCloseExecutor(_Gateway(), _Ledger())
    assert executor.notional_ratio == 0.30
    assert executor.hard_cap == 10
    assert executor.max_batch == 10
    assert executor.adv_ratio == 0.05


def _five_positions():
    symbols = ["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP"]
    return [_position(inst_id=symbol, qty=1.0) for symbol in symbols]


def test_adv_provider_caps_round_notional(tmp_path):
    """ADV 5%（总 ADV 500 → 25）比敞口 100%（500）更紧 → 单轮只平 1 笔。"""
    executor = _executor(
        tmp_path,
        _Gateway(),
        _Ledger(_five_positions()),
        notional_ratio=1.0,
        adv_provider=lambda _symbol: 100.0,
        adv_ratio=0.05,
    )
    out = executor.run_once(now=NOW)
    assert out["closed"] == 1


def test_adv_provider_unavailable_fails_open(tmp_path):
    """ADV 取不到 → 不加 ADV 限流，敞口预算内全部平仓。"""
    executor = _executor(
        tmp_path,
        _Gateway(),
        _Ledger(_five_positions()),
        notional_ratio=1.0,
        adv_provider=lambda _symbol: None,
    )
    out = executor.run_once(now=NOW)
    assert out["closed"] == 3


def test_ledger_error_alerts_and_skips(tmp_path):
    alerts = []
    executor = _executor(tmp_path, _Gateway(), _Ledger(error="db down"), alerts)
    out = executor.run_once(now=NOW)
    assert out["closed"] == 0
    assert out["error"].startswith("ledger:")
    assert alerts and alerts[0][0] == "P1"


class _SequentialLedger:
    def __init__(self, batches):
        self._batches = list(batches)

    def list_domain_positions(self, domain=None, include_closed=False):
        batch = self._batches[0]
        if len(self._batches) > 1:
            self._batches.pop(0)
        return [dict(item) for item in batch if not domain or item.get("domain") == domain]


def test_position_gone_before_submit_skips(tmp_path):
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _SequentialLedger([[_position()], []]))
    out = executor.run_once(now=NOW)
    assert out["closed"] == 0
    assert gateway.calls == []
    assert out["results"][0]["skipped"] == "closed_by_sl"
    audit = (tmp_path / "event_gate_close_audit.jsonl").read_text(encoding="utf-8")
    assert "closed_by_sl" in audit


# ================================================================
# H4：实盘平仓测试 position 白名单（SPEC §4.2 / 硬约束 H4）
# ================================================================


def test_whitelist_env_allows_only_listed_positions(tmp_path, monkeypatch):
    """EVENT_VETO_CLOSE_WHITELIST 命中的逆向仓才被平；非白名单逆向仓保留。

    notional_ratio=None 关闭敞口限流，隔离白名单是唯一过滤器：
    无白名单时两笔都该平（closed=2），有白名单只平 BTC（closed=1）。
    """
    monkeypatch.setenv("EVENT_VETO_CLOSE_WHITELIST", "BTC-USDT-SWAP:short")
    positions = [
        _position(inst_id="BTC-USDT-SWAP", pos_side="short"),  # 白名单内
        _position(inst_id="ETH-USDT-SWAP", pos_side="short"),  # 逆向但不在白名单
    ]
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger(positions), notional_ratio=None)
    out = executor.run_once(now=NOW)
    assert out["closed"] == 1
    assert len(gateway.calls) == 1
    assert gateway.calls[0]["symbol"] == "BTC-USDT-SWAP"


def test_whitelist_env_empty_value_blocks_all_positions(tmp_path, monkeypatch):
    """env 设为空串 → 零平仓（灰度武装前安全默认）。"""
    monkeypatch.setenv("EVENT_VETO_CLOSE_WHITELIST", "")
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position()]))
    out = executor.run_once(now=NOW)
    assert out["closed"] == 0
    assert gateway.calls == []


def test_whitelist_env_unset_filters_nothing(tmp_path, monkeypatch):
    """env 未设置 → 生产模式，不按白名单过滤（行为不变）。"""
    monkeypatch.delenv("EVENT_VETO_CLOSE_WHITELIST", raising=False)
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position()]))
    out = executor.run_once(now=NOW)
    assert out["closed"] == 1


def test_allowed_keys_constructor_override_takes_precedence(tmp_path, monkeypatch):
    """构造器显式 allowed_keys 覆盖 env（测试注入优先）。"""
    monkeypatch.setenv("EVENT_VETO_CLOSE_WHITELIST", "BTC-USDT-SWAP:short")
    gateway = _Gateway()
    executor = _executor(tmp_path, gateway, _Ledger([_position()]), allowed_keys=set())
    out = executor.run_once(now=NOW)
    assert out["closed"] == 0
    assert gateway.calls == []


# ---------------------------------------------------------------- 影子模式（P2：平仓仍影子验证）


def _shadow_executor(tmp_path, gateway, ledger, **kwargs):
    """带 shadow 路径的执行器：影子记录写独立 jsonl，不触碰正式 closes。"""
    return EventVetoCloseExecutor(
        gateway,
        ledger,
        state_path=_state_file(tmp_path),
        closes_path=tmp_path / "event_gate_closes.jsonl",
        audit_path=tmp_path / "event_gate_close_audit.jsonl",
        shadow_path=tmp_path / "event_gate_close_shadow.jsonl",
        alert_fn=_recorder([]),
        sleep_fn=lambda _s: None,
        **kwargs,
    )


def test_shadow_mode_records_would_close_without_submitting(tmp_path, monkeypatch):
    """EVENT_VETO_CLOSE_SHADOW=1：枚举 would-close 写影子日志，绝不提交订单。"""
    monkeypatch.setenv("EVENT_VETO_CLOSE_SHADOW", "1")
    monkeypatch.delenv("EVENT_VETO_CLOSE_INJECT_VIEW", raising=False)
    monkeypatch.delenv("EVENT_VETO_CLOSE_WHITELIST", raising=False)
    gateway = _Gateway()
    executor = _shadow_executor(tmp_path, gateway, _Ledger([_position()]))

    out = executor.run_once(now=NOW)

    assert out["shadow"] is True
    assert out["would_close"] == 1
    assert gateway.calls == []
    shadow_lines = (
        (tmp_path / "event_gate_close_shadow.jsonl").read_text(encoding="utf-8").splitlines()
    )
    assert len(shadow_lines) == 1
    record = json.loads(shadow_lines[0])
    assert record["symbol"] == "BTC-USDT-SWAP"
    assert record["pos_side"] == "short"
    assert record["qty"] == 3.0
    assert record["shadow"] is True
    # 影子模式不写正式平仓留痕
    assert not (tmp_path / "event_gate_closes.jsonl").exists()


def test_shadow_mode_ignores_whitelist(tmp_path, monkeypatch):
    """影子模式只观察：即使白名单空串（生产零平仓），仍记录 would-close。"""
    monkeypatch.setenv("EVENT_VETO_CLOSE_SHADOW", "1")
    monkeypatch.setenv("EVENT_VETO_CLOSE_WHITELIST", "")
    gateway = _Gateway()
    executor = _shadow_executor(tmp_path, gateway, _Ledger([_position()]))

    out = executor.run_once(now=NOW)

    assert out["shadow"] is True
    assert out["would_close"] == 1
    assert gateway.calls == []


def test_shadow_disabled_by_default(tmp_path, monkeypatch):
    """未设 shadow env → 行为不变：白名单空串零平仓，且不产生影子文件。"""
    monkeypatch.delenv("EVENT_VETO_CLOSE_SHADOW", raising=False)
    monkeypatch.setenv("EVENT_VETO_CLOSE_WHITELIST", "")
    gateway = _Gateway()
    executor = _shadow_executor(tmp_path, gateway, _Ledger([_position()]))

    out = executor.run_once(now=NOW)

    assert out["closed"] == 0
    assert gateway.calls == []
    assert not (tmp_path / "event_gate_close_shadow.jsonl").exists()


def test_shadow_record_carries_event_elapsed_hours(tmp_path, monkeypatch):
    """G-12：影子留痕同样带 elapsed_h / event_time，可作标定输入。"""
    monkeypatch.setenv("EVENT_VETO_CLOSE_SHADOW", "1")
    monkeypatch.delenv("EVENT_VETO_CLOSE_INJECT_VIEW", raising=False)
    executor = EventVetoCloseExecutor(
        _Gateway(),
        _Ledger([_position()]),
        state_path=_state_file(tmp_path, elapsed_h=12.0),
        closes_path=tmp_path / "event_gate_closes.jsonl",
        audit_path=tmp_path / "event_gate_close_audit.jsonl",
        shadow_path=tmp_path / "event_gate_close_shadow.jsonl",
        alert_fn=_recorder([]),
        sleep_fn=lambda _s: None,
    )

    out = executor.run_once(now=NOW)

    assert out["would_close"] == 1
    record = json.loads(
        (tmp_path / "event_gate_close_shadow.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert record["elapsed_h"] == 12.0
    assert record["event_time"] == "2026-11-29T22:00:00+00:00"


# ================================================================
# M-A2 受控注入：env EVENT_VETO_CLOSE_INJECT_VIEW 指向 JSON 时替代真实 VetoState
# （不污染生产判定路径，驱动 L/S/N 用例）
# ================================================================


def _weak_state_file(tmp_path: Path) -> Path:
    """真实 VetoState 占位：enforce=false、无 targets，本身不会触发任何平仓。"""
    path = tmp_path / "weak_veto_state.json"
    path.write_text(
        json.dumps(
            {
                "enforce": False,
                "targets": {},
                "components": {},
                "execution_hint": {"close_allowed": True},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def test_injected_view_overrides_weak_real_state_and_closes(tmp_path, monkeypatch):
    """注入 enforce=true+long target 覆盖弱真实态 → 逆向空仓被平（L 用例）。"""
    inject = tmp_path / "inject_L.json"
    inject.write_text(
        json.dumps(
            {
                "enforce": True,
                # 与生产 VetoState schema 对齐：targets 是 list[dict]，每项带 asset_class
                "targets": [
                    {
                        "asset_class": "crypto_l1l2",
                        "direction": "long",
                        "strength": 0.9,
                        "event_ids": ["INJ-L-01"],
                    }
                ],
                "threshold_close": 0.85,
                "execution_hint": {"close_allowed": True},
                "reason": "injected_L",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("EVENT_VETO_CLOSE_INJECT_VIEW", str(inject))
    gateway = _Gateway()
    executor = _executor(
        tmp_path,
        gateway,
        _Ledger([_position(inst_id="BTC-USDT-SWAP", pos_side="short")]),
        state_path=_weak_state_file(tmp_path),
        notional_ratio=None,
        allowed_keys={"BTC-USDT-SWAP:short"},
    )
    out = executor.run_once(now=NOW)
    assert out["closed"] == 1
    assert gateway.calls[0]["symbol"] == "BTC-USDT-SWAP"


def test_injected_view_enforce_false_blocks_close(tmp_path, monkeypatch):
    """注入 enforce=false 覆盖强真实态 → 不平仓（降级/N 用例）。"""
    inject = tmp_path / "inject_block.json"
    inject.write_text(
        json.dumps({"enforce": False, "reason": "injected_degraded"}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setenv("EVENT_VETO_CLOSE_INJECT_VIEW", str(inject))
    gateway = _Gateway()
    executor = _executor(
        tmp_path, gateway, _Ledger([_position()]), allowed_keys={"BTC-USDT-SWAP:short"}
    )
    out = executor.run_once(now=NOW)
    assert out["closed"] == 0
    assert out.get("skipped") == "not_enforcing"


def test_injection_env_unset_uses_real_veto_state(tmp_path, monkeypatch):
    """env 未设置 → 走真实 VetoState（生产零影响），强真实态照常平仓。"""
    monkeypatch.delenv("EVENT_VETO_CLOSE_INJECT_VIEW", raising=False)
    gateway = _Gateway()
    executor = _executor(
        tmp_path, gateway, _Ledger([_position()]), allowed_keys={"BTC-USDT-SWAP:short"}
    )
    out = executor.run_once(now=NOW)
    assert out["closed"] == 1


def test_injected_execution_hint_close_allowed_false_blocks_close(tmp_path, monkeypatch):
    """注入 execution_hint.close_allowed=False（收紧）→ 即使强信号也不平仓。

    验证 _execution_hint 优先读注入 view，而非真实 VetoState 文件：
    真实弱文件 close_allowed=True，若 _execution_hint 不读注入会错误放行平仓。
    """
    inject = tmp_path / "inject_hint_block.json"
    inject.write_text(
        json.dumps(
            {
                "enforce": True,
                "targets": [
                    {
                        "asset_class": "crypto_l1l2",
                        "direction": "long",
                        "strength": 0.9,
                        "event_ids": ["INJ-H-01"],
                    }
                ],
                "threshold_close": 0.85,
                "execution_hint": {"close_allowed": False, "reason": "vol_linkage_insignificant"},
                "reason": "injected_hint_block",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("EVENT_VETO_CLOSE_INJECT_VIEW", str(inject))
    gateway = _Gateway()
    executor = _executor(
        tmp_path,
        gateway,
        _Ledger([_position(inst_id="BTC-USDT-SWAP", pos_side="short")]),
        state_path=_weak_state_file(tmp_path),  # 真实文件 close_allowed=True（对照）
        notional_ratio=None,
        allowed_keys={"BTC-USDT-SWAP:short"},
    )
    out = executor.run_once(now=NOW)
    assert out["closed"] == 0
    assert out.get("skipped") == "tighten_only"
