"""交易链路加固回归：撤单错误解析 / 成交记录 None 兜底 / 门禁日志口径。

背景（2026-12-28 云端实测）：
- 用户手动撤单后，bot 再撤同一 ordId 返回带 ``data=[{sMsg:...}]`` 的失败响应，
  旧实现按 dict 取 sMsg → ``'list' object has no attribute 'get'``（32 次噪音异常）
- 手动干预/对账缺失导致 ``exit_price`` 为 None → ``round(None)`` 抛错，成交记录整条丢失
"""

from __future__ import annotations

import json

BASE_DIR = None


def _client():
    from okx_client import OKXSimulatedClient

    return OKXSimulatedClient(
        {
            "api_key": "k",
            "secret_key": "s",
            "passphrase": "p",
            "simulated": False,
            "dry_run": False,
            "base_url": "https://www.okx.com",
        }
    )


def test_cancel_order_error_list_data_no_crash(monkeypatch):
    c = _client()
    monkeypatch.setattr(
        c,
        "_post",
        lambda *a, **k: {
            "code": "1",
            "msg": "All operations failed",
            "data": [{"sMsg": "Order does not exist", "sCode": "51400"}],
        },
    )
    r = c.cancel_order("BTC-USDT-SWAP", "123")
    assert r["ok"] is False
    assert "does not exist" in r["error"]


def test_cancel_order_error_dict_data_still_works(monkeypatch):
    c = _client()
    monkeypatch.setattr(
        c,
        "_post",
        lambda *a, **k: {"code": "1", "msg": "failed", "data": {"sMsg": "dup order id"}},
    )
    r = c.cancel_order("BTC-USDT-SWAP", "123")
    assert r["ok"] is False
    assert r["error"] == "dup order id"


def test_cancel_addon_grid_marks_cancelled_when_order_gone(monkeypatch):
    import v15_trader as vt

    monkeypatch.setattr(vt, "AUTO_EXECUTE", True)

    class _C:
        def cancel_order(self, inst, oid):
            return {"ok": False, "error": "Order does not exist", "code": "51400"}

    pos = {
        "inst_id": "BTC-USDT-SWAP",
        "addon_grid": [{"tier": 1, "status": "pending", "ord_id": "88"}],
    }
    vt._cancel_addon_grid_orders(_C(), "BTC", pos)
    assert pos["addon_grid"][0]["status"] == "cancelled"


def test_cancel_addon_grid_keeps_pending_on_real_failure(monkeypatch):
    import v15_trader as vt

    monkeypatch.setattr(vt, "AUTO_EXECUTE", True)

    class _C:
        def cancel_order(self, inst, oid):
            return {"ok": False, "error": "50011 Too Many Requests", "code": "50011"}

    pos = {
        "inst_id": "BTC-USDT-SWAP",
        "addon_grid": [{"tier": 1, "status": "pending", "ord_id": "88"}],
    }
    vt._cancel_addon_grid_orders(_C(), "BTC", pos)
    assert pos["addon_grid"][0]["status"] == "pending"


def test_save_trade_history_handles_none_exit_price(tmp_path, monkeypatch):
    import v15_trader as vt

    monkeypatch.setattr(vt, "TRADE_HISTORY_FILE", tmp_path / "trade_history.json")
    vt._save_trade_to_history(
        "BTC",
        {"entry_price": 100.0, "sz": 1, "direction": "LONG"},
        None,
        "manual_cancel",
        None,
    )
    rows = json.loads((tmp_path / "trade_history.json").read_text(encoding="utf-8"))
    assert len(rows) == 1
    assert rows[0]["exit_price"] == 0.0
    assert rows[0]["pnl_pct"] == 0.0


def test_save_trade_history_handles_none_ai_p_bust(tmp_path, monkeypatch):
    """生产实证（2026-12-28 云端 31 条）：Phase D 未启用 → state 里 ai_p_bust=None，
    ``round(None)`` 抛 TypeError，整条成交记录丢失、trade_history.json 从未生成。"""
    import v15_trader as vt

    monkeypatch.setattr(vt, "TRADE_HISTORY_FILE", tmp_path / "trade_history.json")
    pos = {
        "entry_price": 100.0,
        "sz": 1,
        "direction": "LONG",
        "open_time": "2026-12-20T00:00:00+00:00",
        "ai_p_bust": None,
        "confidence": None,
        "timing_score": None,
        "per_coin_budget": None,
        "addons": None,
    }
    vt._save_trade_to_history("BTC", pos, 101.0, "tp", 0.01)

    rows = json.loads((tmp_path / "trade_history.json").read_text(encoding="utf-8"))
    assert len(rows) == 1
    assert rows[0]["exit_price"] == 101.0
    assert rows[0]["pnl_pct"] == 0.01
    assert rows[0]["ai_p_bust"] == 0.0
    assert rows[0]["per_coin_budget"] == 0
    assert rows[0]["addons"] == 0


def test_save_trade_history_handles_none_sz_and_entry(tmp_path, monkeypatch):
    """sz / entry_price 为 None 时不得因乘法或 round 抛错丢记录。"""
    import v15_trader as vt

    monkeypatch.setattr(vt, "TRADE_HISTORY_FILE", tmp_path / "trade_history.json")
    pos = {"entry_price": None, "sz": None, "direction": "SHORT"}
    vt._save_trade_to_history("ETH", pos, None, "external_close", None)

    rows = json.loads((tmp_path / "trade_history.json").read_text(encoding="utf-8"))
    assert len(rows) == 1
    assert rows[0]["entry_price"] == 0.0
    assert rows[0]["pnl_usdt"] == 0.0


def test_reconcile_external_close_with_none_current_price(tmp_path, monkeypatch):
    """对账外部平仓：state.current_price=None 时不得抛 TypeError，且要落账+清仓。"""
    import v15_trader as vt

    monkeypatch.setattr(vt, "TRADE_HISTORY_FILE", tmp_path / "trade_history.json")
    monkeypatch.setattr(vt, "_feishu_alert_v15", lambda *a, **k: None)
    monkeypatch.setattr(vt, "_register_martin_trade_to_l4", lambda **k: None)
    monkeypatch.setattr(vt, "_cancel_addon_grid_orders", lambda *a, **k: None)

    class _C:
        def get_all_positions(self):
            return {"ok": True, "positions": {}}

    state = {
        "positions": {
            "BTC": {
                "inst_id": "BTC-USDT-SWAP",
                "direction": "LONG",
                "entry_price": 100.0,
                "current_price": None,
                "sz": 1,
                "ai_p_bust": None,
            }
        },
        "consecutive_losses": 0,
        "total_wins": 0,
    }
    closed, opened, api_ok = vt.reconcile_positions_with_exchange(_C(), state)
    assert api_ok is True
    assert closed == {"BTC"}
    assert opened == set()
    assert state["positions"] == {}

    rows = json.loads((tmp_path / "trade_history.json").read_text(encoding="utf-8"))
    assert len(rows) == 1
    assert rows[0]["exit_reason"] == "external_close"


def test_sl_display_distinguishes_btc_windvane_from_no_sl():
    """非BTC加密币种 sl_price=None 是设计（BTC风向标控盘），日志不能写成“仅止盈”。"""
    import v15_trader as vt

    assert vt._sl_display("BTC_WINDVANE", None) == "无(BTC风向标控盘)"
    assert vt._sl_display("MA200", 46069.32) == "$46069.3200"
    assert vt._sl_display("MA200", None) == "无"


def test_open_fill_summary_carries_evidence_fields():
    """开仓成功日志必须能复核成交：ord_id/数量/名义/保证金/杠杆/TP/SL。"""
    import v15_trader as vt

    txt = vt._open_fill_summary(
        coin="BTC",
        resp={"ok": True, "ord_id": "3123456"},
        direction="LONG",
        sz=0.36,
        price=48165.3,
        notional_usd=1733.95,
        margin_usd=346.79,
        tp_pct=0.044,
        sl_type="MA200",
        sl_price=46069.32,
        leverage=5,
    )
    for token in (
        "ord_id=3123456",
        "sz=0.36张",
        "名义=$1733.95",
        "保证金=$346.79",
        "杠杆=5x",
        "TP=4.40%",
        "SL=MA200@$46069.3200",
    ):
        assert token in txt


def test_anthropic_registered_as_tradable_stock():
    """ANTHROPIC（OKX 股权类永续）必须注册并能过 OKX 支持 + 马丁风控，否则白名单会被静默剔除。"""
    from symbol_mapper import get_category, is_martin_safe, is_supported

    assert is_supported("ANTHROPIC", "okx") is True
    assert is_martin_safe("ANTHROPIC", "mid", 365) is True
    assert get_category("ANTHROPIC").value == "stock"


def test_signal_priority_prescan_orders_by_conf(monkeypatch):
    """方案B：优先币组（ZEC/ANTHROPIC）→ conf 降序 → 白名单原序。"""
    import v15_trader as vt

    dec = {
        "BTC": {"action": "OPEN_BULL", "confidence": 90},
        "ETH": {"action": "WAIT", "confidence": 40},
        "ZEC": {"action": "OPEN_BULL", "confidence": 62},
        "ANTHROPIC": {"action": "OPEN_BULL", "confidence": 75},
    }
    monkeypatch.setattr(vt, "COINS", ["BTC", "ETH", "ZEC", "ANTHROPIC"], raising=False)
    monkeypatch.setattr(vt, "V15_PRIORITY_COINS", "ZEC,ANTHROPIC", raising=False)
    monkeypatch.setattr(vt, "_SIGNAL_PRIORITY_ORDER", None, raising=False)
    monkeypatch.setattr(vt, "_poll_decisions", {}, raising=False)
    monkeypatch.setattr(vt, "get_v15_decision", lambda c: dec[c])
    monkeypatch.setattr(vt, "_log", lambda *a, **k: None)

    vt._prescan_signal_priority({"positions": {}})
    # 优先组内部按 conf 降序（ANTHROPIC 75 > ZEC 62），组外按 conf 降序（BTC 90 > ETH 40）
    assert vt._SIGNAL_PRIORITY_ORDER == ["ANTHROPIC", "ZEC", "BTC", "ETH"]
    assert vt._iterate_coins() == ["ANTHROPIC", "ZEC", "BTC", "ETH"]


def test_signal_priority_held_coins_go_last(monkeypatch):
    """已持仓币不参与名额竞争，排最后只做管理。"""
    import v15_trader as vt

    dec = {
        "BTC": {"action": "OPEN_BULL", "confidence": 99},
        "ZEC": {"action": "WAIT", "confidence": 30},
        "ANTHROPIC": {"action": "OPEN_BEAR", "confidence": 61},
    }
    monkeypatch.setattr(vt, "COINS", ["BTC", "ZEC", "ANTHROPIC"], raising=False)
    monkeypatch.setattr(vt, "V15_PRIORITY_COINS", "ZEC,ANTHROPIC", raising=False)
    monkeypatch.setattr(vt, "_SIGNAL_PRIORITY_ORDER", None, raising=False)
    monkeypatch.setattr(vt, "_poll_decisions", {}, raising=False)
    monkeypatch.setattr(vt, "get_v15_decision", lambda c: dec[c])
    monkeypatch.setattr(vt, "_log", lambda *a, **k: None)

    vt._prescan_signal_priority({"positions": {"BTC": {"side": "LONG"}}})
    assert vt._SIGNAL_PRIORITY_ORDER == ["ANTHROPIC", "ZEC", "BTC"]


def test_signal_priority_uses_tech_rating_when_enabled(monkeypatch):
    """开启技术评级后，同组内按评级降序（评级优先于 conf）。"""
    import v15_trader as vt

    dec = {
        "BTC": {"action": "OPEN_BULL", "confidence": 95},
        "ZEC": {"action": "OPEN_BULL", "confidence": 70},
        "ANTHROPIC": {"action": "OPEN_BULL", "confidence": 62},
    }
    ratings = {"BTC": 40.0, "ZEC": 88.0, "ANTHROPIC": 55.0}
    monkeypatch.setattr(vt, "COINS", ["BTC", "ZEC", "ANTHROPIC"], raising=False)
    monkeypatch.setattr(vt, "V15_PRIORITY_COINS", "ZEC,ANTHROPIC", raising=False)
    monkeypatch.setattr(vt, "V15_TECH_RATING_ENABLED", True, raising=False)
    monkeypatch.setattr(vt, "_SIGNAL_PRIORITY_ORDER", None, raising=False)
    monkeypatch.setattr(vt, "_poll_decisions", {}, raising=False)
    monkeypatch.setattr(vt, "get_v15_decision", lambda c: dict(dec[c]))
    monkeypatch.setattr(vt, "_tech_rating_of", lambda c: {"score": ratings[c]})
    monkeypatch.setattr(vt, "_log", lambda *a, **k: None)

    vt._prescan_signal_priority({"positions": {}})
    # 优先组 ZEC(88) > ANTHROPIC(55)，组外 BTC(40)
    assert vt._SIGNAL_PRIORITY_ORDER == ["ZEC", "ANTHROPIC", "BTC"]
    assert vt._poll_decisions["ZEC"]["tech_rating"] == 88.0


def test_signal_priority_empty_group_orders_purely_by_rating(monkeypatch):
    """V15_PRIORITY_COINS 显式置空：8 币无优先组，纯按技评降序。"""
    import v15_trader as vt

    dec = {
        "BTC": {"action": "OPEN_BULL", "confidence": 80},
        "ZEC": {"action": "OPEN_BULL", "confidence": 70},
        "PUMP": {"action": "OPEN_BULL", "confidence": 62},
    }
    ratings = {"BTC": 55.0, "ZEC": 42.1, "PUMP": 60.5}
    monkeypatch.setattr(vt, "COINS", ["BTC", "ZEC", "PUMP"], raising=False)
    monkeypatch.setattr(vt, "V15_PRIORITY_COINS", "", raising=False)
    monkeypatch.setattr(vt, "V15_TECH_RATING_ENABLED", True, raising=False)
    monkeypatch.setattr(vt, "_SIGNAL_PRIORITY_ORDER", None, raising=False)
    monkeypatch.setattr(vt, "_poll_decisions", {}, raising=False)
    monkeypatch.setattr(vt, "get_v15_decision", lambda c: dict(dec[c]))
    monkeypatch.setattr(vt, "_tech_rating_of", lambda c: {"score": ratings[c]})
    monkeypatch.setattr(vt, "_log", lambda *a, **k: None)

    vt._prescan_signal_priority({"positions": {}})
    assert vt._SIGNAL_PRIORITY_ORDER == ["PUMP", "BTC", "ZEC"]


def test_priority_coins_explicit_empty_stays_empty(monkeypatch):
    """配置键存在但为空字符串时不得回退默认 ZEC,ANTHROPIC。"""
    import importlib

    import v15_trader as vt

    monkeypatch.setattr(vt, "_PRIO_COINS_CFG", None, raising=False)
    monkeypatch.setenv("V15_PRIORITY_COINS", "")
    importlib.reload(vt)
    assert vt.V15_PRIORITY_COINS == ""
