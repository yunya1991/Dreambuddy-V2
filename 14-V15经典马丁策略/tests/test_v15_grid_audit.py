"""加仓网格一致性巡检（P1-①）与连亏计数告警（P1-②）单测。

覆盖：应挂/实挂一致、缺失、孤儿、重复、查单失败降级、告警去重、链路日志字段。
"""

import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(BASE, "scripts"), os.path.join(BASE, "core"), os.path.join(BASE, "lib")):
    if p not in sys.path:
        # 理由：14-V15 子目录非合法包名（中文编号），测试按路径导入 core/v15_trader
        sys.path.insert(0, p)  # noqa: guard-sys-path

import pytest  # noqa: E402
import v15_trader as vt  # noqa: E402


class FakeClient:
    """最小持仓单查询桩：只实现 get_pending_orders。"""

    def __init__(self, orders=None, ok=True):
        self._orders = orders or []
        self._ok = ok

    def get_pending_orders(self, inst_id=None):
        if not self._ok:
            return {"ok": False, "error": "boom"}
        return {"ok": True, "orders": self._orders, "count": len(self._orders)}


def _order(ord_id, side="buy", pos_side="long", px=90.0, tag="v15addongrid", ord_type="limit"):
    return {
        "ord_id": ord_id,
        "side": side,
        "pos_side": pos_side,
        "ord_type": ord_type,
        "sz": 1.0,
        "px": px,
        "state": "live",
        "tag": tag,
    }


def _state(grid, direction="LONG", open_price=100.0):
    return {
        "positions": {
            "BTC": {
                "inst_id": "BTC-USDT-SWAP",
                "direction": direction,
                "open_price": open_price,
                "addon_pct": 0.08,
                "addon_grid": grid,
            }
        }
    }


def _grid(entries):
    return [
        {"tier": t, "ord_id": oid, "px": 100.0 * (1 - 0.08 * t), "status": st}
        for t, oid, st in entries
    ]


@pytest.fixture(autouse=True)
def _reset_globals(monkeypatch):
    vt._GRID_ALERT_DEDUP.clear()
    vt._GRID_POOL_SKIP_LOGGED.clear()
    vt._GRID_ENV_SKIP_LOGGED.clear()
    vt._CYCLE_GRID_AUDIT = {}
    # 交易池与配置解耦：默认池含 BTC/SOL，单测不依赖仓库 config/.env 实际取值
    monkeypatch.setattr(vt, "COINS", ["BTC", "SOL"])
    monkeypatch.setattr(vt, "MAX_ADDONS", 4)
    alerts = []
    monkeypatch.setattr(
        vt,
        "_feishu_alert_v15",
        lambda alert_type, level, message, details=None: alerts.append(
            {"type": alert_type, "level": level, "msg": message, "details": details}
        ),
    )
    return alerts


def test_grid_consistent_no_alert(_reset_globals):
    grid = _grid([(1, "o1", "pending"), (2, "o2", "pending")])
    client = FakeClient([_order("o1", px=92.0), _order("o2", px=84.0)])
    audit = vt._audit_addon_grid(client, _state(grid))
    rec = audit["BTC"]
    assert (rec["expected"], rec["actual"], rec["missing"], rec["orphan"], rec["dup"]) == (
        2,
        2,
        0,
        0,
        0,
    )
    assert _reset_globals == []
    assert vt._grid_gap_total(audit) == 0


def test_missing_tier_alerts_once(_reset_globals):
    grid = _grid([(1, "o1", "pending"), (2, "o2", "pending")])
    client = FakeClient([_order("o1", px=92.0)])  # o2 在交易所查不到 → 缺失
    audit = vt._audit_addon_grid(client, _state(grid), now=1000.0)
    assert audit["BTC"]["missing"] == 1
    assert len(_reset_globals) == 1
    assert _reset_globals[0]["type"] == "monitor"
    assert "缺失1" in _reset_globals[0]["msg"]

    # 同缺口 TTL 内重复巡检 → 不再重复告警
    vt._audit_addon_grid(client, _state(grid), now=1100.0)
    assert len(_reset_globals) == 1
    # 超过 TTL（默认 6h）→ 再次告警
    vt._audit_addon_grid(client, _state(grid), now=1000.0 + 7 * 3600)
    assert len(_reset_globals) == 2


def test_orphan_and_dup_detected(_reset_globals):
    grid = _grid([(1, "o1", "pending"), (2, "o1", "pending")])  # 同 ord_id 两档 → 重复1
    client = FakeClient([_order("o1", px=92.0), _order("oX", px=76.0)])  # oX 无主 → 孤儿1
    audit = vt._audit_addon_grid(client, _state(grid), now=1000.0)
    rec = audit["BTC"]
    assert rec["dup"] == 1
    assert rec["orphan"] == 1
    assert vt._grid_gap_total(audit) == 2
    assert _reset_globals and _reset_globals[0]["level"] == "warning"


def test_short_position_price_side(_reset_globals):
    """做空加仓单在开仓价上方（卖出）；下方挂的卖单不算加仓单。"""
    grid = [
        {"tier": 1, "ord_id": "s1", "px": 108.0, "status": "pending"},
        {"tier": 2, "ord_id": "s2", "px": 116.0, "status": "pending"},
    ]
    client = FakeClient(
        [
            _order("s1", side="sell", pos_side="short", px=108.0),
            _order("s2", side="sell", pos_side="short", px=116.0),
            _order("tp", side="sell", pos_side="short", px=96.0, tag=""),  # 止盈单，不算加仓
        ]
    )
    audit = vt._audit_addon_grid(client, _state(grid, direction="SHORT"), now=1000.0)
    assert audit["BTC"]["actual"] == 2
    assert audit["BTC"]["orphan"] == 0
    assert _reset_globals == []


def test_query_failure_degrades_silently(_reset_globals):
    grid = _grid([(1, "o1", "pending")])
    audit = vt._audit_addon_grid(FakeClient(ok=False), _state(grid), now=1000.0)
    assert audit == {}
    assert _reset_globals == []


def test_coin_outside_pool_not_audited(_reset_globals, monkeypatch):
    """白名单/币种池外的遗留仓（如已移出白名单的 SOL）不纳入巡检、不告警。"""
    monkeypatch.setattr(vt, "COINS", ["BTC"])
    state = {
        "positions": {
            "SOL": {
                "inst_id": "SOL-USDT-SWAP",
                "direction": "LONG",
                "open_price": 72.0,
                "addon_pct": 0.08,
                "addon_grid": _grid([(1, "4201301519059824641", "pending")]),
            }
        }
    }
    audit = vt._audit_addon_grid(FakeClient([]), state, now=1000.0)
    assert audit == {}
    assert _reset_globals == []
    assert "SOL" in vt._GRID_POOL_SKIP_LOGGED


def test_stale_tier_beyond_max_addons_not_missing(_reset_globals, monkeypatch):
    """配置缩档（4→3）后 state 里的第 4 档属历史残留，不计缺口、不告警。"""
    monkeypatch.setattr(vt, "MAX_ADDONS", 3)
    grid = _grid(
        [(1, "o1", "pending"), (2, "o2", "pending"), (3, "o3", "pending"), (4, "o4", "pending")]
    )
    client = FakeClient([_order("o1", px=92.0), _order("o2", px=84.0), _order("o3", px=76.0)])
    audit = vt._audit_addon_grid(client, _state(grid), now=1000.0)
    rec = audit["BTC"]
    assert (rec["expected"], rec["actual"], rec["stale"]) == (3, 3, 1)
    assert (rec["missing"], rec["orphan"], rec["dup"]) == (0, 0, 0)
    assert _reset_globals == []


def test_stale_tier_still_live_reports_orphan(_reset_globals, monkeypatch):
    """残留档若仍挂在交易所 → 以孤儿形式暴露（需撤单），不能静默。"""
    monkeypatch.setattr(vt, "MAX_ADDONS", 3)
    grid = _grid(
        [(1, "o1", "pending"), (2, "o2", "pending"), (3, "o3", "pending"), (4, "o4", "pending")]
    )
    client = FakeClient(
        [
            _order("o1", px=92.0),
            _order("o2", px=84.0),
            _order("o3", px=76.0),
            _order("o4", px=68.0),
        ]
    )
    audit = vt._audit_addon_grid(client, _state(grid), now=1000.0)
    assert audit["BTC"]["orphan"] == 1
    assert _reset_globals and "孤儿1" in _reset_globals[0]["msg"]


def test_env_mismatch_paper_client_vs_real_ord_ids_skips(_reset_globals):
    """paper 客户端 + state 里实盘 ord_id（state 被另一环境覆盖）→ 跳过巡检不告警。"""

    class PaperFakeClient(FakeClient):
        pass

    grid = _grid(
        [
            (1, "4201301519059824641", "pending"),
            (2, "4201301527716868097", "pending"),
        ]
    )
    client = PaperFakeClient([_order("paper_lmt_1786888581359"), _order("paper_lmt_1786888581360")])
    audit = vt._audit_addon_grid(client, _state(grid), now=1000.0)
    assert audit == {}
    assert _reset_globals == []
    assert "BTC" in vt._GRID_ENV_SKIP_LOGGED


def test_chain_record_carries_grid_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(vt, "V15_MONITOR_DIR", tmp_path, raising=False)
    monkeypatch.setattr(
        vt, "_CYCLE_GRID_AUDIT", {"BTC": {"expected": 2, "actual": 1, "missing": 1}}
    )
    vt._emit_chain_record({"positions": {"BTC": {}}})
    rec = json.loads(
        (tmp_path / f"chain_{vt.datetime.now().strftime('%Y%m%d')}.jsonl")
        .read_text(encoding="utf-8")
        .strip()
        .splitlines()[-1]
    )
    assert rec["grid"]["BTC"]["missing"] == 1
    assert rec["grid_gap"] == 1


def test_consecutive_loss_counter_alerts(_reset_globals, monkeypatch):
    state = {"consecutive_losses": 0, "daily_pnl": -1.0}
    monkeypatch.setattr(vt, "MAX_CONSECUTIVE_LOSSES_REBUILD", 99)
    monkeypatch.setattr(vt, "get_config_int", lambda k, d=0: 6)
    consec, triggered = vt._on_loss_trade(state, "BTC", "止损")
    assert (consec, triggered) == (1, False)
    assert state["consecutive_losses"] == 1
    assert len(_reset_globals) == 1 and _reset_globals[0]["level"] == "info"

    # 盈利 → 连亏清零并通知
    wins, reset = vt._on_win_trade(state, "BTC", "止盈")
    assert reset == 0 and state["consecutive_losses"] == 0
    assert len(_reset_globals) == 2
    assert "清零" in _reset_globals[1]["msg"]
