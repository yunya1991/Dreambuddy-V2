"""13 域离场权威（22 域持仓管理）测试。

SPEC: .trae/specs/13域离场统一收口与实盘接入/ tasks.md Task 10（目标：22 域）

覆盖：
  1. 默认关闭：未显式开启时绝不读持仓 / 绝不下单（fail-safe）。
  2. HOLD 不动作。
  3. CLOSE 只平一次，且平仓意图经 22 Gateway（reduce-only）。
  4. kill 文件存在 → 整轮阻断。
  5. 幂等窗口内重复 tick 不重复平仓。
  6. 13 引擎异常 → fail-open，不抛错、不下单。
  7. 跨 tick 持久化 tracking 状态（mfe / trailing / px_window）。
  8. 13 域真实引擎可加载（集成冒烟）。
"""

from __future__ import annotations

import inspect
import json
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent.parent  # 22-执行引擎中心
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import exit_authority as ea  # noqa: E402


class _FakeOkx:
    def __init__(self, positions):
        self._positions = positions
        self.calls = 0

    def get_positions(self, inst_id=None):
        self.calls += 1
        return {"ok": True, "positions": self._positions}


class _FakeGateway:
    def __init__(self):
        self.submitted = []
        self.fills = []
        self._ledger = self

    def recent_fills(self, _limit=20):
        return list(self.fills)

    def submit(self, decision):
        self.submitted.append(decision)
        self.fills.append(
            {
                "decision_id": decision["decision_id"],
                "realized_pnl": -0.025947,
                "fee": 0.149947,
            }
        )
        return SimpleNamespace(
            executed=True,
            reason="",
            reason_code="OK",
            order_result={"avgPx": "110"},
        )


class _FakeEngine:
    def __init__(self, action="hold", reduce_frac=0.0, rule_name="take_profit_barrier"):
        self.action = action
        self.reduce_frac = reduce_frac
        self.rule_name = rule_name
        self.calls = []

    def check(self, position, market=None, context=None, extra=None, exit_regime=None):
        self.calls.append({"position": position, "exit_regime": exit_regime})
        return SimpleNamespace(
            action=self.action,
            priority="p0_l0" if self.action == "close" else "p3",
            reason="test-decision",
            reduce_frac=self.reduce_frac,
            details={"rule_name": self.rule_name} if self.action == "reduce" else {},
        )


class _RaisingEngine:
    def check(self, *args, **kwargs):
        raise RuntimeError("engine boom")


def _positions():
    opened_ms = int((time.time() - 3600) * 1000)
    return [
        {
            "inst_id": "BTC-USDT-SWAP",
            "pos_side": "long",
            "pos": 2.0,
            "avg_px": 100.0,
            "mark_px": 110.0,
            "upl_ratio": 0.3,
            "lever": "3",
            "liq_px": 50.0,
            "cTime": str(opened_ms),
        }
    ]


def _authority(
    tmp_path, *, action="hold", enabled=True, positions=None, engine=None, reduce_frac=0.0
):
    okx = _FakeOkx(_positions() if positions is None else positions)
    gateway = _FakeGateway()
    fake_engine = engine if engine is not None else _FakeEngine(action, reduce_frac)
    authority = ea.ExitAuthority(
        gateway,
        okx,
        engine=fake_engine,
        state_path=tmp_path / "state.json",
        audit_path=tmp_path / "audit.jsonl",
        kill_file=tmp_path / "KILL",
        enabled=enabled,
        live=True,
    )
    return authority, gateway, fake_engine, okx


def _audit_records(tmp_path):
    path = tmp_path / "audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ── 1. 默认关闭 ──────────────────────────────────────────────────────


def test_disabled_by_default_never_reads_or_trades(tmp_path, monkeypatch):
    monkeypatch.delenv("EXIT_AUTHORITY_ENABLED", raising=False)
    monkeypatch.delenv("EXIT_AUTHORITY_KILL", raising=False)
    monkeypatch.delenv("22_EXIT_AUTHORITY_ENABLED", raising=False)
    monkeypatch.delenv("22_EXIT_AUTHORITY_KILL", raising=False)
    authority, gateway, engine, okx = _authority(tmp_path, action="close", enabled=None)

    summary = authority.run_once()

    assert summary["skipped"] == "disabled"
    assert gateway.submitted == []
    assert okx.calls == 0, "关闭时不得读取持仓"
    assert engine.calls == []


def test_enabled_env_switch_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("EXIT_AUTHORITY_ENABLED", "1")
    authority, gateway, engine, _okx = _authority(tmp_path, action="hold", enabled=None)

    summary = authority.run_once()

    assert "disabled" not in str(summary.get("skipped"))
    assert len(engine.calls) == 1
    assert gateway.submitted == []


# ── 2. HOLD 不动作 ───────────────────────────────────────────────────


def test_hold_does_not_close(tmp_path):
    authority, gateway, engine, _okx = _authority(tmp_path, action="hold")

    summary = authority.run_once()

    assert summary["closed"] == 0
    assert gateway.submitted == []
    assert len(engine.calls) == 1


# ── 3. CLOSE 只平一次且走 Gateway ────────────────────────────────────


def test_close_executes_once_with_reduce_only_intent(tmp_path):
    authority, gateway, engine, _okx = _authority(tmp_path, action="close")

    summary = authority.run_once()

    assert summary["closed"] == 1
    assert len(gateway.submitted) == 1
    intent = gateway.submitted[0]
    assert intent["action"] == "close"
    assert intent["source"] == "13-exit-authority"
    assert intent["symbol"] == "BTC-USDT-SWAP"
    assert intent["pos_side"] == "long"
    assert float(intent["sz"]) == 2.0
    assert intent["payload"]["reduce_only"] is True
    assert engine.calls[0]["exit_regime"] in ("trend", "chop", "default")
    decision = [r for r in _audit_records(tmp_path) if r.get("event") == "decision"][0]
    assert decision["net_pnl_after_fee"] == -0.025947
    assert decision["fee_total"] == 0.149947


# ── 3b. REDUCE 部分平仓 ──────────────────────────────────────────────


def test_reduce_executes_partial_sz(tmp_path):
    authority, gateway, _engine, _okx = _authority(tmp_path, action="reduce", reduce_frac=0.5)

    summary = authority.run_once()

    assert summary["reduced"] == 1
    assert summary["closed"] == 0
    intent = gateway.submitted[0]
    assert intent["action"] == "reduce"
    assert float(intent["sz"]) == 1.0  # 2.0 * 0.5
    assert intent["payload"]["reduce_only"] is True
    assert intent["payload"]["reduce_frac"] == 0.5


def test_reduce_once_per_signal_state(tmp_path):
    authority, gateway, _engine, _okx = _authority(tmp_path, action="reduce", reduce_frac=0.5)

    first = authority.run_once()
    second = authority.run_once()

    assert first["reduced"] == 1
    assert second["reduced"] == 0
    assert len(gateway.submitted) == 1
    records = _audit_records(tmp_path)
    assert any(rec.get("skipped") == "signal_latched" for rec in records)


def test_reduce_relatches_after_signal_clears(tmp_path):
    authority, gateway, engine, _okx = _authority(tmp_path, action="reduce", reduce_frac=0.5)
    assert authority.run_once()["reduced"] == 1

    engine.action = "hold"
    assert authority.run_once()["reduced"] == 0

    engine.action = "reduce"
    summary = authority.run_once()

    assert summary["reduced"] == 1
    assert len(gateway.submitted) == 2


def test_reduce_then_close_not_blocked(tmp_path):
    authority, gateway, engine, _okx = _authority(tmp_path, action="reduce", reduce_frac=0.5)
    assert authority.run_once()["reduced"] == 1

    engine.action = "close"
    summary = authority.run_once()

    assert summary["closed"] == 1
    assert len(gateway.submitted) == 2
    assert gateway.submitted[-1]["action"] == "close"
    assert float(gateway.submitted[-1]["sz"]) == 2.0


def test_invalid_reduce_frac_skipped(tmp_path):
    authority, gateway, _engine, _okx = _authority(tmp_path, action="reduce", reduce_frac=0.0)

    summary = authority.run_once()

    assert summary["reduced"] == 0
    assert gateway.submitted == []
    records = _audit_records(tmp_path)
    assert any(rec.get("skipped") == "invalid_reduce_frac" for rec in records)


# ── 4. kill 文件阻断 ─────────────────────────────────────────────────


def test_kill_file_blocks_all_actions(tmp_path):
    authority, gateway, engine, _okx = _authority(tmp_path, action="close")
    (tmp_path / "KILL").write_text("stop", encoding="utf-8")

    summary = authority.run_once()

    assert summary["skipped"] == "kill_switch"
    assert gateway.submitted == []
    assert engine.calls == []


# ── 5. 幂等窗口 ──────────────────────────────────────────────────────


def test_idempotent_window_prevents_duplicate_close(tmp_path):
    authority, gateway, _engine, _okx = _authority(tmp_path, action="close")

    first = authority.run_once()
    second = authority.run_once()

    assert first["closed"] == 1
    assert second["closed"] == 0
    assert len(gateway.submitted) == 1


# ── 6. 引擎异常 fail-open ────────────────────────────────────────────


def test_engine_exception_fails_open(tmp_path):
    authority, gateway, _engine, _okx = _authority(
        tmp_path, engine=_RaisingEngine(), action="close"
    )

    summary = authority.run_once()

    assert summary["ok"] is True
    assert summary["closed"] == 0
    assert gateway.submitted == []
    records = _audit_records(tmp_path)
    assert any(rec.get("event") == "decision_error" for rec in records)


# ── 7. 跨 tick 状态持久化 ────────────────────────────────────────────


def test_trailing_state_persisted_across_ticks(tmp_path):
    authority, _gateway, _engine, _okx = _authority(tmp_path, action="hold")

    authority.run_once()

    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    row = state["positions"]["BTC-USDT-SWAP|long"]
    assert row["last_px"] == 110.0
    assert "mfe_pnl_pct" in row
    assert "px_window" in row


def test_entry_change_resets_tracking_state(tmp_path):
    stale = {
        "positions": {
            "BTC-USDT-SWAP|long": {
                "entry_price": 90.0,
                "mfe_pnl_pct": 0.5,
                "trailing_armed": True,
                "trailing_stop_price": 120.0,
                "px_window": [90.0, 130.0],
                "reduce_latched": ["reduce:take_profit_barrier"],
            }
        }
    }
    (tmp_path / "state.json").write_text(json.dumps(stale), encoding="utf-8")
    authority, _gateway, engine, _okx = _authority(tmp_path, action="hold")

    authority.run_once()

    position = engine.calls[0]["position"]
    assert position.entry_price == 100.0
    assert position.mfe_pnl_pct == 0.0
    assert position.trailing_armed is False
    assert position.trailing_stop_price == 0.0
    assert position.metadata.get("_px_window") == []
    saved = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert saved["positions"]["BTC-USDT-SWAP|long"]["reduce_latched"] == []


def test_open_lot_strategy_is_unique_and_read_only(tmp_path):
    db_path = tmp_path / "ledger.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE position_lots (inst_id TEXT, pos_side TEXT, source_detail TEXT, "
        "remaining_qty REAL, status TEXT)"
    )
    conn.executemany(
        "INSERT INTO position_lots VALUES (?, ?, ?, ?, ?)",
        [
            ("BTC-USDT-SWAP", "long", "50-nn", 1.0, "open"),
            ("BTC-USDT-SWAP", "long", "50-nn", 0.5, "open"),
            ("BTC-USDT-SWAP", "long", "23-evolution", 1.0, "closed"),
        ],
    )
    conn.commit()
    conn.close()
    assert hasattr(ea, "resolve_position_strategy"), "缺少 open lot 只读策略归属"
    assert ea.resolve_position_strategy("BTC-USDT-SWAP", "long", db_path=db_path) == "50-nn"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO position_lots VALUES ('BTC-USDT-SWAP', 'long', '23-evolution', 1, 'open')"
    )
    conn.commit()
    conn.close()
    assert ea.resolve_position_strategy("BTC-USDT-SWAP", "long", db_path=db_path) == "unknown"


def test_authority_attaches_resolved_strategy_to_position(tmp_path):
    assert "strategy_resolver" in inspect.signature(ea.ExitAuthority).parameters
    engine = _FakeEngine("hold")
    authority = ea.ExitAuthority(
        _FakeGateway(),
        _FakeOkx(_positions()),
        engine=engine,
        state_path=tmp_path / "state.json",
        audit_path=tmp_path / "audit.jsonl",
        kill_file=tmp_path / "KILL",
        enabled=True,
        live=False,
        strategy_resolver=lambda _inst, _side: "50-nn",
    )
    authority.run_once()
    assert engine.calls[0]["position"].metadata["strategy_id"] == "50-nn"


def test_build_engine_accepts_position_scoped_snapshot_provider():
    assert "param_provider" in inspect.signature(ea.build_exit_engine).parameters

    class Provider:
        def __init__(self):
            self.calls = 0

        def for_position(self, _position, _regime):
            self.calls += 1
            return {"stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.30}}

    provider = Provider()
    engine = ea.build_exit_engine(param_provider=provider)
    assert engine.exit_engine.param_provider is provider
    modules = ea._load_13_exit()
    position = modules["PositionState"](
        coin="BTC-USDT-SWAP",
        side=modules["Direction"].LONG,
        entry_price=100.0,
        current_price=85.0,
        unrealized_pnl_pct=-0.15,
        leverage=1.0,
        metadata={"strategy_id": "50-nn"},
    )
    result = engine.check_exit(position, exit_regime="trend")
    assert result.action == modules["ExitAction"].HOLD
    assert provider.calls == 1


# ── 8. 13 域真实引擎集成冒烟 ─────────────────────────────────────────


def test_real_13_exit_engine_loads():
    engine = ea.build_exit_engine()
    assert engine is not None, "13 域离场引擎应可加载"
    assert engine.exit_engine.param_provider.__class__.__name__ == "SnapshotParamProvider"

    modules = ea._load_13_exit()
    assert modules is not None
    PositionState = modules["PositionState"]
    Direction = modules["Direction"]
    position = PositionState(
        coin="BTC-USDT-SWAP",
        side=Direction.LONG,
        entry_price=100.0,
        current_price=110.0,
        unrealized_pnl_pct=0.10,
        leverage=3.0,
    )
    result = engine.check_exit(position, exit_regime="trend")
    assert ea._action_value(result) in ("hold", "close", "reduce", "raise_tp")


def test_real_13_profit_does_not_emit_max_loss_close(tmp_path):
    positions = _positions()
    positions[0].update(mark_px=120.0, upl_ratio=0.20, lever="3")
    authority, gateway, _engine, _okx = _authority(
        tmp_path, positions=positions, engine=ea.build_exit_engine()
    )

    summary = authority.run_once()

    assert summary["closed"] == 0
    assert all(intent["action"] != "close" for intent in gateway.submitted)
    decisions = [r for r in _audit_records(tmp_path) if r.get("event") == "decision"]
    assert decisions[0]["action"] != "close"
    assert "最大亏损" not in decisions[0]["reason"]


def test_real_13_p3_trailing_close_reaches_gateway(tmp_path):
    positions = _positions()
    positions[0].update(mark_px=98.0, upl_ratio=-0.02, lever="1")
    state = {
        "positions": {
            "BTC-USDT-SWAP|long": {
                "entry_price": 100.0,
                "exit_regime": "trend",
                "mfe_pnl_pct": 0.10,
                "trailing_armed": True,
                "trailing_stop_price": 99.0,
                "px_window": [100.0, 105.0, 110.0],
            }
        }
    }
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    authority, gateway, _engine, _okx = _authority(
        tmp_path, positions=positions, engine=ea.build_exit_engine()
    )

    summary = authority.run_once()

    assert summary["closed"] == 1
    assert len(gateway.submitted) == 1
    assert gateway.submitted[0]["action"] == "close"
    assert gateway.submitted[0]["payload"]["reduce_only"] is True
    decisions = [r for r in _audit_records(tmp_path) if r.get("event") == "decision"]
    assert decisions[0]["priority"] == "p3"
    decision = decisions[0]
    assert decision["mfe_pnl_pct"] == 0.10
    assert abs(decision["trailing_stop_price"] - 104.12) < 1e-9
    assert abs(decision["candidate_stop_price"] - 104.12) < 1e-9
    assert decision["atr_pct"] == 0.02
    assert decision["atr_source"] == "default_constant_2pct"
    assert decision["window_period"] == "60s_service_tick"
    assert decision["window_samples"] == 4
    assert decision["net_pnl_after_fee"] == -0.025947
