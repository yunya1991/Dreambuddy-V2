"""Legacy 11 bridge must not double-learn while exit23 is the owner."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from polling_trader import PollingTrader


def _trader(monkeypatch, *, allow: str = "0"):
    monkeypatch.setenv("YIJING_ALLOW_LEGACY_EVOLUTION_MIGRATION", allow)
    trader = PollingTrader.__new__(PollingTrader)
    trader._log = MagicMock()
    trader._data_pipeline = MagicMock()
    trader._data_pipeline.get_ftc_orchestrator.return_value = MagicMock()
    trader._data_pipeline._ess = MagicMock()
    trader._data_pipeline._trad_fin._perf.summary.return_value = {}
    return trader


def _trade():
    return SimpleNamespace(
        source_tag="evolution",
        inst_id="BTC-USDT-SWAP",
        pnl=1.0,
        pnl_pct=0.01,
        direction="long",
        market_snapshot={"ftc_id": "FTC-1"},
        decision_id="up-1",
        trade_id="trade-1",
    )


def test_legacy_ess_and_ftc_learning_disabled_by_default(monkeypatch):
    trader = _trader(monkeypatch)
    ess_settle = MagicMock(return_value={"ess_delta": 1.0, "cs": 0.8})
    ftc_settle = MagicMock(return_value={})

    with (
        patch(
            "dreambuddy_evolution.engines.trade_settlement_bridge." "TradeSettlementBridge",
        ) as bridge_cls,
        patch(
            "dreambuddy_evolution.adapters.ftc_evolution_bridge."
            "FTCEvolutionBridge.on_trade_settlement",
            ftc_settle,
        ),
    ):
        bridge_cls.return_value.on_trade_settled = ess_settle
        trader._trigger_evolution_reflection(_trade())

    bridge_cls.assert_not_called()
    ess_settle.assert_not_called()
    ftc_settle.assert_not_called()
    # Traditional performance stats are not the duplicated ESS/FTC learner.
    trader._data_pipeline.record_trade_result.assert_called_once()


def test_explicit_legacy_migration_still_calls_bridge(monkeypatch):
    trader = _trader(monkeypatch, allow="1")
    ess_settle = MagicMock(return_value={"ess_delta": 0.0, "cs": 0.8})

    with patch(
        "dreambuddy_evolution.engines.trade_settlement_bridge."
        "TradeSettlementBridge.on_trade_settled",
        ess_settle,
    ):
        trader._trigger_evolution_reflection(_trade())

    ess_settle.assert_called_once()
