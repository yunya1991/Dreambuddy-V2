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
        self.kline_calls = 0
        self.last_bar = ""
        # 默认返回 30 根 1h K 线，ATR ≈ 1.0%（在 0.02 的基准之上）
        # 构造：收盘价从 100 缓慢上行，每根 H-L=1.0，TR 均值 ≈ 1.0
        self._fake_candles = self._make_candles(base=100.0, drift=0.0, hl_range=1.0, n=30)

    @staticmethod
    def _make_candles(base=100.0, drift=0.0, hl_range=1.0, n=30):
        candles = []
        close = base
        for i in range(n):
            prev_c = close
            close = base + drift * i
            high = close + hl_range / 2
            low = close - hl_range / 2
            candles.append(
                {"ts": i * 3600, "o": prev_c, "h": high, "l": low, "c": close, "vol": 1000}
            )
        # OKX candles 返回顺序：新的在前 → reverse 回来
        return list(reversed(candles))

    def get_positions(self, inst_id=None):
        self.calls += 1
        return {"ok": True, "positions": self._positions}

    def get_kline(self, inst_id=None, bar="1H", limit=100):
        self.kline_calls += 1
        self.last_bar = bar
        return {"ok": True, "inst_id": inst_id, "bar": bar, "candles": self._fake_candles}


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


def test_same_entry_price_new_round_resets_trailing_state(tmp_path):
    """均价相同但换了持仓轮次（cTime 变化）→ 旧 trailing 状态必须作废。

    2026-12-18 ARB：平仓后 8h 冷却到期重开，均价同为 0.11，旧的
    trailing_armed/trailing_stop_price（≈入场价）残留，新仓一开即"已武装"，
    价格微动就被 13 域跟踪止损平掉。
    """
    opened_ms = _positions()[0]["cTime"]
    stale = {
        "positions": {
            "BTC-USDT-SWAP|long": {
                "entry_price": 100.0,
                "opened_at": float(opened_ms) - 8 * 3600 * 1000,
                "mfe_pnl_pct": 0.5,
                "trailing_armed": True,
                "trailing_stop_price": 110.0,
                "px_window": [100.0, 130.0],
                "reduce_latched": ["reduce:take_profit_barrier"],
            }
        }
    }
    (tmp_path / "state.json").write_text(json.dumps(stale), encoding="utf-8")
    authority, _gateway, engine, _okx = _authority(tmp_path, action="hold")

    authority.run_once()

    position = engine.calls[0]["position"]
    assert position.trailing_armed is False
    assert position.trailing_stop_price == 0.0
    assert position.mfe_pnl_pct == 0.0
    assert position.metadata.get("_px_window") == []
    saved = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert abs(saved["positions"]["BTC-USDT-SWAP|long"]["opened_at"] - float(opened_ms)) < 2000


def test_legacy_state_without_opened_at_is_reset(tmp_path):
    """升级前写入的老状态没有 opened_at → 必须按陈旧状态作废。

    否则老 key（如 ARB-USDT-SWAP|long 的残留）在下一次开仓时
    带着 trailing_stop_price=入场价 复活，新仓一开就被平掉。
    """
    stale = {
        "positions": {
            "BTC-USDT-SWAP|long": {
                "entry_price": 100.0,
                "mfe_pnl_pct": 0.02,
                "trailing_armed": True,
                "trailing_stop_price": 100.0,
                "px_window": [100.0, 130.0],
            }
        }
    }
    (tmp_path / "state.json").write_text(json.dumps(stale), encoding="utf-8")
    authority, _gateway, engine, _okx = _authority(tmp_path, action="hold")

    authority.run_once()

    position = engine.calls[0]["position"]
    assert position.trailing_armed is False
    assert position.trailing_stop_price == 0.0
    assert position.mfe_pnl_pct == 0.0


def test_same_round_keeps_trailing_state(tmp_path):
    """同一持仓轮次（cTime 不变）不得误清跟踪状态。"""
    opened_ms = _positions()[0]["cTime"]
    state = {
        "positions": {
            "BTC-USDT-SWAP|long": {
                "entry_price": 100.0,
                "opened_at": float(opened_ms),
                "mfe_pnl_pct": 0.5,
                "trailing_armed": True,
                "trailing_stop_price": 105.0,
                "px_window": [100.0, 130.0],
            }
        }
    }
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    authority, _gateway, engine, _okx = _authority(tmp_path, action="hold")

    authority.run_once()

    position = engine.calls[0]["position"]
    assert position.trailing_armed is True
    assert position.trailing_stop_price == 105.0
    assert position.mfe_pnl_pct == 0.5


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
                # 同一持仓轮次（cTime 一致）才允许沿用跟踪状态
                "opened_at": float(positions[0]["cTime"]),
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


# ── 真实 ATR 注入专项 ────────────────────────────────────────────────


def _atr_positions(inst_id="ARB-USDT-SWAP", side="long", entry=100.0, mark=101.0):
    return [
        {
            "inst_id": inst_id,
            "pos_side": side,
            "pos": "1",
            "avg_px": str(entry),
            "mark_px": str(mark),
            "lever": "1",
            "cTime": str(int(time.time() * 1000) - 3600_000),
            "liq_px": "0",
        }
    ]


def test_real_atr_disabled_by_default_keeps_constant_2pct(tmp_path):
    """开关默认 off，atr_pct 保持 0.02，okx_client 绝不被调用。"""
    fake_okx = _FakeOkx(_atr_positions())
    engine = _FakeEngine(action="hold")
    auth = ea.ExitAuthority(None, fake_okx, engine=engine, state_path=tmp_path / "s.json")
    auth._enabled_override = True
    # 强制让 _fetch_positions 返回（默认 live=False 时走 _enabled_override 已 bypass）
    auth.position_source = lambda: fake_okx.get_positions()

    auth.run_once()
    assert fake_okx.kline_calls == 0  # 不碰 klines
    pos = engine.calls[0]["position"]
    assert pos.atr_pct == 0.02
    assert pos.metadata.get("atr_source") == "default_constant_2pct"


def test_real_atr_enabled_fetches_klines_and_injects(tmp_path, monkeypatch):
    """开关 on + 有 client → 拉 klines 算 ATR，atr_source=okx_4h_atr14_sma。"""
    monkeypatch.setenv("EXIT_AUTHORITY_USE_REAL_ATR", "1")
    fake_okx = _FakeOkx(_atr_positions())
    engine = _FakeEngine(action="hold")
    auth = ea.ExitAuthority(None, fake_okx, engine=engine, state_path=tmp_path / "s.json")
    auth._enabled_override = True
    auth.position_source = lambda: fake_okx.get_positions()

    auth.run_once()
    assert fake_okx.kline_calls == 1
    assert fake_okx.last_bar == "4H"  # 默认周期为 4H（1H 单位波动偏低）
    pos = engine.calls[0]["position"]
    assert pos.atr_pct > 0  # 计算值 > 0
    assert pos.atr_pct < 0.20  # 合理性边界内
    assert pos.metadata.get("atr_source") == "okx_4h_atr14_sma"
    # state 持久化了新鲜度
    st = json.loads((tmp_path / "s.json").read_text())
    key = "ARB-USDT-SWAP|long"
    assert st["positions"][key]["atr_updated_at"] is not None
    assert st["positions"][key]["atr_source"] == "okx_4h_atr14_sma"


def test_real_atr_bar_env_override(tmp_path, monkeypatch):
    """ATR 周期可配：EXIT_AUTHORITY_ATR_BAR=1D 时按日线拉取并标注来源。"""
    monkeypatch.setenv("EXIT_AUTHORITY_USE_REAL_ATR", "1")
    monkeypatch.setenv("EXIT_AUTHORITY_ATR_BAR", "1D")
    fake_okx = _FakeOkx(_atr_positions())
    engine = _FakeEngine(action="hold")
    auth = ea.ExitAuthority(None, fake_okx, engine=engine, state_path=tmp_path / "s.json")
    auth._enabled_override = True
    auth.position_source = lambda: fake_okx.get_positions()

    auth.run_once()
    assert fake_okx.last_bar == "1D"
    pos = engine.calls[0]["position"]
    assert pos.metadata.get("atr_source") == "okx_1d_atr14_sma"


def test_real_atr_bar_invalid_falls_back_to_default(tmp_path, monkeypatch):
    """非法周期值 → 回退默认 4H，不把 OKX 打挂、不让来源标签失真。"""
    monkeypatch.setenv("EXIT_AUTHORITY_USE_REAL_ATR", "1")
    monkeypatch.setenv("EXIT_AUTHORITY_ATR_BAR", "37H")
    fake_okx = _FakeOkx(_atr_positions())
    engine = _FakeEngine(action="hold")
    auth = ea.ExitAuthority(None, fake_okx, engine=engine, state_path=tmp_path / "s.json")
    auth._enabled_override = True
    auth.position_source = lambda: fake_okx.get_positions()

    auth.run_once()
    assert fake_okx.last_bar == "4H"


def test_real_atr_caches_state_does_not_refetch_while_fresh(tmp_path, monkeypatch):
    """state 里 ATR 新鲜（<10min）→ 第二次 tick 不再调 OKX。"""
    monkeypatch.setenv("EXIT_AUTHORITY_USE_REAL_ATR", "1")
    fake_okx = _FakeOkx(_atr_positions())
    engine = _FakeEngine(action="hold")
    auth = ea.ExitAuthority(None, fake_okx, engine=engine, state_path=tmp_path / "s.json")
    auth._enabled_override = True
    auth.position_source = lambda: fake_okx.get_positions()

    auth.run_once()
    first_kline = fake_okx.kline_calls
    auth.run_once()
    # 第二次 tick 不应再调（state 里新鲜）
    assert fake_okx.kline_calls == first_kline


def test_real_atr_no_client_falls_back_to_constant(tmp_path, monkeypatch):
    """开关 on + okx_client=None → 回退 0.02，不抛错。"""
    monkeypatch.setenv("EXIT_AUTHORITY_USE_REAL_ATR", "1")
    engine = _FakeEngine(action="hold")
    auth = ea.ExitAuthority(None, None, engine=engine, state_path=tmp_path / "s.json")
    auth._enabled_override = True
    fake_okx = _FakeOkx(_atr_positions())
    auth.position_source = lambda: fake_okx.get_positions()

    auth.run_once()
    pos = engine.calls[0]["position"]
    assert pos.atr_pct == 0.02
    assert pos.metadata.get("atr_source") == "default_constant_2pct"


def test_real_atr_bad_kline_falls_back(tmp_path, monkeypatch):
    """开关 on + klines 返回不足 15 根 → 回退 0.02，不抛错。"""
    monkeypatch.setenv("EXIT_AUTHORITY_USE_REAL_ATR", "1")
    fake_okx = _FakeOkx(_atr_positions())
    fake_okx._fake_candles = fake_okx._fake_candles[:5]  # 只剩 5 根，不够 ATR14
    engine = _FakeEngine(action="hold")
    auth = ea.ExitAuthority(None, fake_okx, engine=engine, state_path=tmp_path / "s.json")
    auth._enabled_override = True
    auth.position_source = lambda: fake_okx.get_positions()

    auth.run_once()
    pos = engine.calls[0]["position"]
    assert pos.atr_pct == 0.02


def test_real_atr_state_stale_refetches(tmp_path, monkeypatch):
    """开关 on + state 里 ATR 过期（TTL 外）→ 重拉 OKX。"""
    monkeypatch.setenv("EXIT_AUTHORITY_USE_REAL_ATR", "1")
    fake_okx = _FakeOkx(_atr_positions())
    engine = _FakeEngine(action="hold")
    auth = ea.ExitAuthority(None, fake_okx, engine=engine, state_path=tmp_path / "s.json")
    auth._enabled_override = True
    auth.position_source = lambda: fake_okx.get_positions()

    # 第一次：拉 klines
    auth.run_once()
    assert fake_okx.kline_calls == 1

    # 手动把 state 里的 atr_updated_at 推到 1h 前（过期）
    st = json.loads((tmp_path / "s.json").read_text())
    key = "ARB-USDT-SWAP|long"
    st["positions"][key]["atr_updated_at"] = time.time() - 3600  # 过期
    (tmp_path / "s.json").write_text(json.dumps(st))

    # 第二次：TTL 过期 → 重拉
    auth.run_once()
    assert fake_okx.kline_calls == 2


class _BelowLotGateway(_FakeGateway):
    def submit(self, decision):
        self.submitted.append(decision)
        return SimpleNamespace(
            executed=False,
            reason="sz_below_lot_size",
            reason_code="SZ_BELOW_LOT_SIZE",
        )


def test_reduce_below_lot_size_skipped_without_alert(tmp_path):
    """对齐后不足一手不属执行故障：记 skipped，不发 P1 告警，不计 failed。"""
    okx = _FakeOkx(_positions())
    gateway = _BelowLotGateway()
    alerts = []
    authority = ea.ExitAuthority(
        gateway,
        okx,
        engine=_FakeEngine(action="reduce", reduce_frac=0.5),
        state_path=tmp_path / "state.json",
        audit_path=tmp_path / "audit.jsonl",
        kill_file=tmp_path / "KILL",
        enabled=True,
        live=True,
        alert_fn=lambda level, message, details: alerts.append((level, message, details)),
    )

    summary = authority.run_once()

    assert summary["failed"] == 0
    assert summary["reduced"] == 0
    assert alerts == []
    assert any(rec.get("skipped") == "below_lot_size" for rec in _audit_records(tmp_path))
