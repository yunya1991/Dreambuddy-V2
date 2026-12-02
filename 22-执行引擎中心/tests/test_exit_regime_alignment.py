"""regime 对齐与观测（B 落地）测试。

覆盖：
  1. 账本标的并集：``_ledger_symbols`` 读全部 inst_id 基础币种（让 regime 覆盖训练标的）。
  2. regime 开仓冻结：state 已有非 default regime 时不被后续解析覆盖（键稳定）。
  3. default 可升级：state 为 default 时采用新解析到的真实 regime。
  4. params_source 观测：无 active 快照=baseline，有=snapshot。
"""

from __future__ import annotations

import importlib.util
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


class _FakeGw:
    def __init__(self):
        self.submitted = []

    def submit(self, decision):
        self.submitted.append(decision)
        return SimpleNamespace(executed=True, reason="", reason_code="OK", order_result={})


class _FakeEngine:
    def __init__(self, action="hold"):
        self.action = action
        self.calls = []

    def check(self, position, market=None, context=None, extra=None, exit_regime=None):
        self.calls.append({"exit_regime": exit_regime})
        return SimpleNamespace(
            action=self.action,
            priority="p3",
            reason="test",
            reduce_frac=0.0,
            details={},
        )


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


def _auth(tmp_path, engine=None):
    okx = _FakeOkx(_positions())
    gw = _FakeGw()
    eng = engine if engine is not None else _FakeEngine()
    authority = ea.ExitAuthority(
        gw,
        okx,
        engine=eng,
        state_path=tmp_path / "state.json",
        audit_path=tmp_path / "audit.jsonl",
        kill_file=tmp_path / "KILL",
        enabled=True,
        live=False,
    )
    return authority, gw, eng


def _decisions(tmp_path):
    path = tmp_path / "audit.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
    return [r for r in rows if r.get("event") == "decision"]


def _seed_state(tmp_path, regime):
    (tmp_path / "state.json").write_text(
        json.dumps({"positions": {"BTC-USDT-SWAP|long": {"exit_regime": regime}}}),
        encoding="utf-8",
    )


def test_ledger_symbols_union(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "refresh_regime_cache_from_positions",
        HERE / "scripts" / "refresh_regime_cache_from_positions.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    db = tmp_path / "ledger.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE position_lots (inst_id TEXT)")
    conn.executemany(
        "INSERT INTO position_lots VALUES (?)",
        [("BNB-USDT-SWAP",), ("NVDA-USDT-SWAP",), ("DOT-USDT",)],
    )
    conn.commit()
    conn.close()

    assert mod._ledger_symbols(db) == {"BNB", "NVDA", "DOT"}


def test_regime_frozen_when_state_has_non_default(tmp_path, monkeypatch):
    authority, _gw, eng = _auth(tmp_path)
    _seed_state(tmp_path, "trend")
    monkeypatch.setattr(authority, "_resolve_regime", lambda modules, inst_id: "chop")

    authority.run_once()

    rec = _decisions(tmp_path)[0]
    assert rec["exit_regime"] == "trend", "已有非 default regime 应冻结，不被覆盖"
    assert eng.calls[0]["exit_regime"] == "trend"


def test_default_upgrades_to_resolved_regime(tmp_path, monkeypatch):
    authority, _gw, eng = _auth(tmp_path)
    _seed_state(tmp_path, "default")
    monkeypatch.setattr(authority, "_resolve_regime", lambda modules, inst_id: "trend")

    authority.run_once()

    rec = _decisions(tmp_path)[0]
    assert rec["exit_regime"] == "trend", "default 应升级为真实 regime"
    assert eng.calls[0]["exit_regime"] == "trend"


def test_params_source_baseline_then_snapshot(tmp_path):
    authority, _gw, _eng = _auth(tmp_path)
    authority._provider = SimpleNamespace(for_position=lambda p, r: {})
    authority.run_once()
    assert _decisions(tmp_path)[0]["params_source"] == "baseline"

    (tmp_path / "audit.jsonl").unlink()
    authority._provider = SimpleNamespace(for_position=lambda p, r: {"trailing_stop": {}})
    authority.run_once()
    assert _decisions(tmp_path)[0]["params_source"] == "snapshot"
