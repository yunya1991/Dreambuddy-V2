"""23 独立开仓 runner 测试（不依赖 11、不触网）。"""

from __future__ import annotations

import logging

from dreambuddy_evolution.scripts import entry_runner as er
from dreambuddy_evolution.scripts.entry_runner import (
    DataCenterMarketClient,
    EntryRunner,
    _authority,
)


# ── 休眠心跳（防长静默被监控误判） ────────────────────────────────────
def test_sleep_with_heartbeat_emits_every_300s(monkeypatch, caplog):
    monkeypatch.setattr(er, "_STOP", False)
    monkeypatch.setattr(er.time, "sleep", lambda _s: None)
    with caplog.at_level(logging.INFO, logger="entry23"):
        er._sleep_with_heartbeat(600, heartbeat=300)
    beats = [r.getMessage() for r in caplog.records if "休眠心跳" in r.getMessage()]
    assert len(beats) == 1 and "剩余 300s" in beats[0]


def test_sleep_with_heartbeat_stops_on_signal(monkeypatch, caplog):
    monkeypatch.setattr(er, "_STOP", False)
    monkeypatch.setattr(er, "_STOP", True)
    monkeypatch.setattr(er.time, "sleep", lambda _s: None)
    with caplog.at_level(logging.INFO, logger="entry23"):
        er._sleep_with_heartbeat(600, heartbeat=300)
    assert not [r for r in caplog.records if "休眠心跳" in r.getMessage()]


def test_sleep_with_heartbeat_exits_within_one_slice(monkeypatch):
    """SIGTERM 后必须 ≤5s 退出，不能卡在 300s 长睡里。"""
    monkeypatch.setattr(er, "_STOP", False)
    calls: list[int] = []

    def _sleep(step):
        calls.append(step)
        if len(calls) >= 2:
            monkeypatch.setattr(er, "_STOP", True)

    monkeypatch.setattr(er.time, "sleep", _sleep)
    er._sleep_with_heartbeat(600, heartbeat=300)
    assert len(calls) == 2 and all(step <= 5 for step in calls)


# ── 18 行情源包装 ─────────────────────────────────────────────────────
def test_to_ccxt_symbol_accepts_okx_inst():
    assert DataCenterMarketClient.to_ccxt_symbol("BTC-USDT-SWAP") == "BTC/USDT:USDT"
    assert DataCenterMarketClient.to_ccxt_symbol("eth") == "ETH/USDT:USDT"


def test_get_kline_converts_ascending_to_okx_descending():
    _asc = [
        {"ts": 1, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "vol": 10.0},
        {"ts": 2, "o": 1.5, "h": 2.5, "l": 1.0, "c": 2.0, "vol": 20.0},
    ]
    client = DataCenterMarketClient(candles_fn=lambda sym, bar, limit: _asc)
    out = client.get_kline("BTC-USDT-SWAP", bar="1H", limit=2)
    assert out["ok"] is True
    assert [c["ts"] for c in out["candles"]] == [2, 1]


def test_real_data_center_order_reaches_okx_adapter_as_ascending(monkeypatch):
    from data_center.compat import market_compat

    from dreambuddy_evolution.adapters.okx_market import OKXMarketAdapter

    raw_ccxt_rows = [
        [1_700_000_000_000, 100.0, 101.0, 99.0, 100.0, 1.0],
        [1_700_003_600_000, 100.0, 103.0, 100.0, 102.0, 1.0],
        [1_700_007_200_000, 102.0, 105.0, 101.0, 104.0, 1.0],
    ]

    class _Exchange:
        def fetch_ohlcv(self, *args, **kwargs):
            return raw_ccxt_rows

    monkeypatch.setattr(market_compat.ccxt, "okx", lambda: _Exchange())
    market = DataCenterMarketClient()
    response = market.get_kline("BTC-USDT-SWAP", limit=3)
    assert [c["ts"] for c in response["candles"]] == [
        1_700_007_200,
        1_700_003_600,
        1_700_000_000,
    ]

    class _NoExtraMarketCalls:
        def get_kline(self, *args, **kwargs):
            return response

        def get_ticker(self, *args, **kwargs):
            return {"ok": False}

    data = OKXMarketAdapter(_NoExtraMarketCalls()).fetch("BTC", "BTC-USDT-SWAP", limit=3)
    assert data["close"].tolist() == [100.0, 102.0, 104.0]
    assert data["close"][-1] == 104.0


def test_get_kline_empty_is_fail_open():
    client = DataCenterMarketClient(candles_fn=lambda sym, bar, limit: [])
    out = client.get_kline("BTC-USDT-SWAP")
    assert out["ok"] is False


def test_get_ticker_uses_latest_price_and_exchange_event_time():
    client = DataCenterMarketClient(
        ticker_fn=lambda sym: {"last": 123.0, "timestamp": 1_700_000_123_000}
    )
    out = client.get_ticker("BTC-USDT-SWAP")
    assert out["ok"] is True and out["last"] == 123.0
    assert out["market_event_time"] == 1_700_000_123_000


def test_okx_market_exposes_ticker_event_time_without_changing_spread():
    from dreambuddy_evolution.adapters.okx_market import OKXMarketAdapter

    class _Client:
        def get_kline(self, inst_id, bar="1H", limit=200):
            return {"ok": False}

        def get_ticker(self, inst_id):
            return {
                "ok": True,
                "last": 123.0,
                "bid": 122.9,
                "ask": 123.1,
                "ts": 1_700_000_123_000,
            }

    data = OKXMarketAdapter(_Client()).fetch("BTC", "BTC-USDT-SWAP")
    assert data["market_event_time"] == 1_700_000_123_000
    assert data["bid_ask_spread_bps"] > 0


def test_get_positions_returns_long_short_ratio_from_22_ledger():
    rows = [
        {"inst_id": "BTC-USDT-SWAP", "qty": 0.1, "pos_side": "long", "avg_entry": 60000.0},
        {"inst_id": "ETH-USDT-SWAP", "qty": 1.0, "pos_side": "short", "avg_entry": 2000.0},
        {"inst_id": "SOL-USDT-SWAP", "qty": 0.0, "pos_side": "long", "avg_entry": 100.0},
    ]
    client = DataCenterMarketClient(positions_fn=lambda: rows)
    out = client.get_positions("BTC-USDT-SWAP")
    assert out["ok"] is True
    # notional: long=6000, short=2000 → 0.75 / 0.25
    assert out["positions"]["long"] == 0.75
    assert out["positions"]["short"] == 0.25


def test_get_positions_without_source_is_fail_open():
    out = DataCenterMarketClient().get_positions()
    assert out["ok"] is False


# ── 执行权闸门 ────────────────────────────────────────────────────────
def test_authority_blocks_all_in_dry_run():
    fn = _authority(True, ("23-evolution",))
    assert fn("23-evolution") is False


def test_authority_allows_only_whitelisted_tags_live():
    fn = _authority(False, ("23-evolution", "evolution"))
    assert fn("23-evolution") is True
    assert fn("evolution") is True
    assert fn("legacy-11") is False


def test_authority_respects_global_kill_switch(monkeypatch):
    monkeypatch.setenv("EVOLUTION_ENTRY23_ENABLED", "off")
    fn = _authority(False, ("23-evolution",))
    assert fn("23-evolution") is False


# ── runner 编排 ───────────────────────────────────────────────────────
class _Adapter:
    def __init__(self, n_bars: int = 30):
        self.n_bars = n_bars
        self.calls = []

    def assemble(self, symbol: str, inst_id: str):
        self.calls.append((symbol, inst_id))
        return {"close": [100.0] * self.n_bars, "top_ftc_track": "exploit"}


class _Handler:
    def __init__(self):
        self._build_position_callback = None
        self.seen = []

    def on_kline_close(self, kline_data, alpha=0.0, beta=0.0, gamma=0.0):
        self.seen.append(kline_data)
        return {"symbol": kline_data["symbol"], "action": "long", "ri": 0.8, "tier": "standard"}


class _Loop:
    def __init__(self):
        self.runs = []

    def run(self, **kwargs):
        self.runs.append(kwargs)
        return {"status": "opened", "symbol": kwargs.get("symbol")}


def _runner(adapter=None, handler=None, loop=None, symbols=("BTC",)):
    return EntryRunner(
        adapter=adapter or _Adapter(),
        handler=handler or _Handler(),
        loop=loop or _Loop(),
        symbols=list(symbols),
    )


def test_run_once_assembles_symbol_and_invokes_handler():
    adapter = _Adapter()
    handler = _Handler()
    runner = _runner(adapter=adapter, handler=handler)
    report = runner.run_once()
    assert adapter.calls == [("BTC", "BTC-USDT-SWAP")]
    assert handler.seen[0]["symbol"] == "BTC"
    assert report["signal"] == 1 and report["failed"] == 0


def test_run_once_skips_short_history():
    handler = _Handler()
    runner = _runner(adapter=_Adapter(n_bars=5), handler=handler)
    report = runner.run_once()
    assert handler.seen == []
    assert report["failed"] == 1


def test_on_signal_forwards_cached_kline_to_entry_loop():
    loop = _Loop()
    runner = _runner(loop=loop)
    runner._klines["BTC"] = {"symbol": "BTC", "close": [1.0, 2.0]}
    runner.on_signal(
        symbol="BTC-USDT-SWAP",
        action="long",
        u_open=0.8,
        d_star="long",
        confidence=0.7,
        tier="standard",
        source_tag="23-evolution",
        signal={"decision_id": "dec-1"},
    )
    run = loop.runs[0]
    assert run["symbol"] == "BTC"
    assert run["kline"]["close"] == [1.0, 2.0]
    assert run["signal"]["decision_id"] == "dec-1"


# ── 动态币池 ──────────────────────────────────────────────────────────
class _Provider:
    def __init__(self, pool=None, exc: Exception | None = None):
        self.pool = pool or []
        self.exc = exc
        self.last_source = "scan"
        self.calls = 0

    def get(self):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return list(self.pool)


def test_run_once_refreshes_pool_from_provider():
    adapter = _Adapter()
    provider = _Provider(["ETH", "AVAX"])
    runner = EntryRunner(
        adapter=adapter,
        handler=_Handler(),
        loop=_Loop(),
        symbols=["BTC"],
        symbol_provider=provider,
    )
    report = runner.run_once()
    assert [c[0] for c in adapter.calls] == ["ETH", "AVAX"]
    assert report["pool_source"] == "scan"


def test_run_once_keeps_previous_pool_on_provider_error():
    adapter = _Adapter()
    provider = _Provider(exc=RuntimeError("scan down"))
    runner = EntryRunner(
        adapter=adapter,
        handler=_Handler(),
        loop=_Loop(),
        symbols=["BTC"],
        symbol_provider=provider,
    )
    report = runner.run_once()
    assert [c[0] for c in adapter.calls] == ["BTC"]
    assert report["pool_source"] == "fixed"


def test_run_once_keeps_previous_pool_on_empty_scan():
    adapter = _Adapter()
    runner = EntryRunner(
        adapter=adapter,
        handler=_Handler(),
        loop=_Loop(),
        symbols=["BTC"],
        symbol_provider=_Provider([]),
    )
    runner.run_once()
    assert [c[0] for c in adapter.calls] == ["BTC"]


# ── 40 宏观约束定容输入 ───────────────────────────────────────────────
def test_coarse_asset_class_maps_coin_and_inst_id():
    assert er._coarse_asset_class("XAU-USDT-SWAP") == "precious_metal"
    assert er._coarse_asset_class("xag") == "precious_metal"
    assert er._coarse_asset_class("MSTR") == "us_stock"
    assert er._coarse_asset_class("BTC-USDT-SWAP") == "crypto_usdt"
    assert er._coarse_asset_class("UNKNOWNCOIN") == "crypto_usdt"


def test_used_notional_by_class_accumulates_qty_avg_entry_ct_val():
    rows = [
        {
            "inst_id": "XAU-USDT-SWAP",
            "qty": 2.0,
            "avg_entry": 100.0,
            "ct_val": 1.0,
            "source": "23-evolution",
        },
        {
            "inst_id": "XAG-USDT-SWAP",
            "qty": 1.0,
            "avg_entry": 50.0,
            "ct_val": 2.0,
            "source": "23-evolution",
        },
        {
            "inst_id": "BTC-USDT-SWAP",
            "qty": 1.0,
            "avg_entry": 300.0,
            "ct_val": 1.0,
            "source": "23-evolution",
        },
        {
            "inst_id": "BTC-USDT-SWAP",
            "qty": 0.0,
            "avg_entry": 300.0,
            "ct_val": 1.0,
            "source": "23-evolution",
        },
        {
            "inst_id": "ETH-USDT-SWAP",
            "qty": 1.0,
            "avg_entry": None,
            "ct_val": 1.0,
            "source": "23-evolution",
        },
    ]
    used = er._used_notional_by_class(rows)
    assert used["precious_metal"] == 300.0
    assert used["crypto_usdt"] == 300.0
    assert "us_stock" not in used


def test_used_notional_by_class_empty_is_zero():
    assert er._used_notional_by_class(None) == {}
    assert er._used_notional_by_class([]) == {}


def test_used_notional_by_class_filters_non_23_domain():
    """非 23 域仓位（50-nn 等）不得计入 used。"""
    rows = [
        {
            "inst_id": "BTC-USDT-SWAP",
            "qty": 1.0,
            "avg_entry": 300.0,
            "ct_val": 1.0,
            "source": "23-evolution",
        },
        {
            "inst_id": "AMZN-USDT-SWAP",
            "qty": 1.18,
            "avg_entry": 253.57,
            "ct_val": 1.0,
            "source": "50-nn",
        },
        {
            "inst_id": "NVDA-USDT-SWAP",
            "qty": 0.56,
            "avg_entry": 134.04,
            "ct_val": 1.0,
            "source": "50-nn",
        },
        {
            "inst_id": "XAU-USDT-SWAP",
            "qty": 197.0,
            "avg_entry": 3791.3,
            "ct_val": 1.0,
            "source": "50-nn",
        },
        {"inst_id": "ETH-USDT-SWAP", "qty": 1.0, "avg_entry": 200.0, "ct_val": 1.0, "source": ""},
    ]
    used = er._used_notional_by_class(rows)
    assert used["crypto_usdt"] == 300.0  # 仅 23-evolution 的 BTC
    assert "us_stock" not in used  # 50-nn 的 AMZN/NVDA 被排除
    assert "precious_metal" not in used  # 50-nn 的 XAU 被排除


def test_positions_snapshot_filters_non_23_domain():
    """_positions_snapshot 同样只统计 23 域仓位。"""
    rows = [
        {
            "inst_id": "BTC-USDT-SWAP",
            "qty": 1.0,
            "avg_entry": 300.0,
            "ct_val": 1.0,
            "source": "23-evolution",
            "pos_side": "long",
        },
        {
            "inst_id": "AMZN-USDT-SWAP",
            "qty": 1.18,
            "avg_entry": 253.57,
            "ct_val": 1.0,
            "source": "50-nn",
            "pos_side": "long",
        },
        {
            "inst_id": "LINK-USDT-SWAP",
            "qty": 40.8,
            "avg_entry": 7.337,
            "ct_val": 1.0,
            "source": "50-nn",
            "pos_side": "long",
        },
    ]
    snap = er._positions_snapshot(rows)
    assert snap["by_class"]["crypto_usdt"] == 300.0
    assert "us_stock" not in snap["by_class"]
    assert snap["gross"] == 300.0
    assert snap["by_direction"]["long"] == 300.0


class _ExplorationStore:
    def __init__(self):
        self.bindings = []
        self.notionals = []

    def bind_execution(self, upstream, execution):
        if (upstream, execution) not in self.bindings:
            self.bindings.append((upstream, execution))
        return True

    def record_execution_notional(self, upstream, notional):
        self.notionals.append((upstream, notional))

    def execution_ids(self, upstream):
        return [execution for up, execution in self.bindings if up == upstream]


def test_on_opened_binds_execution_and_records_ledger_notional():
    store = _ExplorationStore()
    on_opened = er._bind_exploration_execution(store, notional_fn=lambda execution: 20.0)
    ctx = {
        "signal": {
            "decision_id": "upstream-1",
            "payload": {"upstream_decision_id": "upstream-1"},
        }
    }

    on_opened(ctx, {"decision_id": "execution-1", "executed": True})

    assert store.bindings == [("upstream-1", "execution-1")]
    assert store.notionals == [("upstream-1", 20.0)]


def test_on_opened_without_reliable_notional_does_not_use_target_as_actual():
    store = _ExplorationStore()
    on_opened = er._bind_exploration_execution(store, notional_fn=lambda execution: None)
    ctx = {
        "signal": {"payload": {"upstream_decision_id": "upstream-1"}},
        "notional_usdt": 200.0,
    }

    on_opened(ctx, {"decision_id": "execution-1", "executed": True})

    assert store.bindings == [("upstream-1", "execution-1")]
    assert store.notionals == []


def test_on_opened_sums_notional_across_all_execution_ids_of_upstream():
    store = _ExplorationStore()
    notionals = {"exec-1": 20.0, "exec-2": 30.0}
    on_opened = er._bind_exploration_execution(
        store, notional_fn=lambda execution: notionals[execution]
    )
    ctx = {"signal": {"payload": {"upstream_decision_id": "upstream-1"}}}

    on_opened(ctx, {"decision_id": "exec-1"})
    on_opened(ctx, {"decision_id": "exec-2"})
    on_opened(ctx, {"decision_id": "exec-1"})

    assert store.notionals[-1] == ("upstream-1", 50.0)


def test_execution_notional_sums_actual_open_lots_with_contract_value():
    rows = [
        {"decision_id": "execution-1", "qty": 2.0, "px": 100.0},
        {"decision_id": "other-execution", "qty": 99.0, "px": 100.0},
    ]

    class _Ledger:
        def list_lots(self, only_open=False):
            assert only_open is False
            return rows

    class _Gateway:
        _ledger = _Ledger()

    notional_fn = er._execution_notional_fn(_Gateway(), ct_val_fn=lambda _symbol: 0.1)

    assert notional_fn("execution-1") == 20.0
    assert notional_fn("missing") is None


def test_entry_and_exit_share_default_exploration_state_paths(monkeypatch):
    from dreambuddy_evolution.scripts import exit_runner as xr

    monkeypatch.delenv("EVOLUTION_EXPLORATION_DB", raising=False)
    monkeypatch.delenv("EVOLUTION_FTC_STATE_DB", raising=False)

    entry_db = er._default_exploration_db()
    assert entry_db == xr._HERE / "runtime" / "exploration_decisions.sqlite3"
    assert er._default_ftc_state_db() == entry_db.with_name("ftc_state.sqlite3")


def test_execution_notional_initializes_lazy_gateway_ledger():
    rows = [{"decision_id": "execution-lazy", "qty": 1.0, "px": 100.0}]

    class _Ledger:
        def list_lots(self, only_open=False):
            return rows

    class _Gateway:
        _ledger = None

        def __init__(self):
            self.loaded = 0

        def _get_ledger(self):
            self.loaded += 1
            self._ledger = _Ledger()
            return self._ledger

    gateway = _Gateway()
    notional_fn = er._execution_notional_fn(gateway, ct_val_fn=lambda _symbol: 1.0)

    assert notional_fn("execution-lazy") == 100.0
    assert gateway.loaded == 1
