#!/usr/bin/env python3
"""11 域口径收口回归：shadow 下「只产离场信号、不执行」。

硬约束（2026-12-18 用户确认）：
  11-易经推理系统 定位为「只产离场信号、不执行」。shadow_mode=True 时，
  所有离场写路径（ranked_tp 平仓 / s3_prep_exit 平仓+撤单 / 持仓同步 SL/TP 修复 /
  SL-TP 补挂巡检）一律**不得**调用交易所写方法，只把「本来要执行的动作」
  落到 runtime/exit_shadow_decisions-YYYYMMDD.jsonl 供 23/13 消费。

TDD: 先跑本文件应 AttributeError（_shadow_exit_decision 不存在），再实现。
"""

import json
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(
    0, str(__import__("pathlib").Path(__file__).resolve().parents[1])
)  # noqa: guard-sys-path

from scripts.memory_l4.polling_trader import PollingTrader

_INST = "UNI-USDT-SWAP"


def _shadow_dir(tmp_path) -> str:
    d = tmp_path / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    os.environ["YIJING_SHADOW_EXIT_DIR"] = str(d)
    return str(d)


def _read_records(shadow_dir: str):
    recs = []
    for name in sorted(os.listdir(shadow_dir)):
        if not name.startswith("exit_shadow_decisions-"):
            continue
        with open(os.path.join(shadow_dir, name), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    recs.append(json.loads(line))
    return recs


def _base_trader(shadow: bool = True) -> PollingTrader:
    t = PollingTrader.__new__(PollingTrader)
    t.shadow_mode = shadow
    t.execution_authority = "evolution_only"
    t._EXECUTION_AUTHORITY_ALLOWED = {"evolution"}
    t._cycle_idx = 7
    t.okx_client = MagicMock()
    t.okx_client.market_close_long.return_value = {"ok": True}
    t.okx_client.market_close_short.return_value = {"ok": True}
    t.okx_client.place_stop_loss_take_profit.return_value = {"ok": True}
    t.okx_client.cancel_algo_orders.return_value = {"ok": True, "canceled_count": 0}
    t._log = MagicMock()
    return t


def _ranked_tp_trader(shadow: bool) -> PollingTrader:
    t = _base_trader(shadow)
    t.enable_ranked_tp = True
    t.RANKED_TP_GAP_RATIO = 0.70
    t.RANKED_TP_MIN_PROFIT_USDT = 5.0
    t.EXIT_ACT_RANKED_TP = "ranked_tp"
    t.EXIT_CONFIRM_REQUIRED = 2
    t.POSITION_PROTECTION_HOURS = 6.0
    t.position_tracker = MagicMock()
    t.position_tracker.get_open_position.return_value = None
    t._exit_confirm = MagicMock(return_value=(True, 2))
    t._clear_exit_confirm = MagicMock()
    t._handle_close_position = MagicMock()
    return t


_POSITIONS = [
    {
        "coin": "UNI",
        "inst_id": _INST,
        "pos_side": "long",
        "upl": 30.0,
        "upl_ratio": 0.3,
        "mark_price": 11.0,
        "position_age_sec": 12 * 3600,
        "in_protection": False,
    },
    {
        "coin": "AAVE",
        "inst_id": "AAVE-USDT-SWAP",
        "pos_side": "long",
        "upl": 1.0,
        "upl_ratio": 0.01,
        "mark_price": 100.0,
        "position_age_sec": 12 * 3600,
        "in_protection": False,
    },
]


# ── 1. 统一闸门本身 ────────────────────────────────────────────────


def test_shadow_helper_returns_true_and_writes_jsonl(tmp_path):
    """shadow_mode=True → 返回 True（调用方必须跳过写操作）并落一条 shadow 记录。"""
    d = _shadow_dir(tmp_path)
    t = _base_trader(True)

    blocked = t._shadow_exit_decision(
        symbol=_INST, action="ranked_tp_close", reason="unit-test", pos_side="long"
    )

    assert blocked is True
    recs = _read_records(d)
    assert len(recs) == 1
    assert recs[0]["shadow"] is True
    assert recs[0]["action"] == "ranked_tp_close"
    assert recs[0]["symbol"] == _INST
    assert recs[0]["pos_side"] == "long"
    assert recs[0]["cycle"] == 7


def test_shadow_helper_returns_false_when_live(tmp_path):
    """非 shadow → 返回 False（要求真执行），且不落 shadow 记录。"""
    d = _shadow_dir(tmp_path)
    t = _base_trader(False)

    assert t._shadow_exit_decision(symbol=_INST, action="x", reason="y") is False
    assert _read_records(d) == []


def test_shadow_helper_throttles_same_decision(tmp_path):
    """同一 (symbol, action, reason) 在限频窗口内只落一条，避免每轮刷屏。"""
    d = _shadow_dir(tmp_path)
    t = _base_trader(True)

    for _ in range(5):
        assert t._shadow_exit_decision(symbol=_INST, action="a", reason="same") is True

    assert len(_read_records(d)) == 1


# ── 2. ranked_tp 平仓 ─────────────────────────────────────────────


def test_ranked_tp_shadow_does_not_touch_exchange(tmp_path):
    """shadow → 不调用 market_close_*，不记账，返回 shadow 标记 + 落 shadow 记录。"""
    d = _shadow_dir(tmp_path)
    t = _ranked_tp_trader(True)

    with patch(
        "scripts.memory_l4.trading_utils.RiskManager.calc_ranked_tp_gap",
        return_value={"top1_idx": 0, "gap_ratio": 0.95, "trigger": True},
    ):
        result = t._handle_ranked_tp_top1(list(_POSITIONS))

    t.okx_client.market_close_long.assert_not_called()
    t.okx_client.market_close_short.assert_not_called()
    t._handle_close_position.assert_not_called()
    assert result["shadow"] is True
    assert result["triggered"] is False
    assert any(r["action"] == "ranked_tp_close" for r in _read_records(d))
    # 不得刷 ERROR 日志
    assert not [c for c in t._log.call_args_list if len(c.args) > 1 and c.args[1] == "ERROR"]


def test_ranked_tp_live_still_executes(tmp_path):
    """非 shadow → 仍真实平仓并记账（回归保护，别把能力关掉）。"""
    _shadow_dir(tmp_path)
    t = _ranked_tp_trader(False)

    with patch(
        "scripts.memory_l4.trading_utils.RiskManager.calc_ranked_tp_gap",
        return_value={"top1_idx": 0, "gap_ratio": 0.95, "trigger": True},
    ):
        result = t._handle_ranked_tp_top1(list(_POSITIONS))

    t.okx_client.market_close_long.assert_called_once()
    t._handle_close_position.assert_called_once()
    assert result["triggered"] is True


# ── 3. SL/TP 补挂巡检 ─────────────────────────────────────────────


def test_sltp_reconcile_shadow_skips_write(tmp_path):
    """shadow → 补挂巡检不得 place_stop_loss_take_profit，只落 shadow 记录。"""
    d = _shadow_dir(tmp_path)
    t = _base_trader(True)

    t._sltp_reconcile_once()

    t.okx_client.place_stop_loss_take_profit.assert_not_called()
    t.okx_client.get_positions.assert_not_called()
    assert any(r["action"] == "sltp_reconcile" for r in _read_records(d))


# ── 4. 持仓同步 SL/TP 修复 ────────────────────────────────────────


def test_sync_repair_shadow_skips_write(tmp_path):
    """shadow → 持仓同步修复不得写交易所，只落 shadow 记录。"""
    d = _shadow_dir(tmp_path)
    t = _base_trader(True)

    t._sync_and_repair_sl_tp_for_position(
        "UNI", _INST, {"avg_px": 10.0, "pos_side": "long", "pos": 10}
    )

    t.okx_client.place_stop_loss_take_profit.assert_not_called()
    assert any(r["action"] == "sync_repair_sltp" for r in _read_records(d))
