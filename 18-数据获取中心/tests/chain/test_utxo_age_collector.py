"""UTXO 年龄采集器：缺失盈利供给时禁止写 50 与固定比例派生值。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "data_center"
    / "collectors"
    / "chain"
    / "utxo_age_collector.py"
)
_SPEC = importlib.util.spec_from_file_location("utxo_age_collector_under_test", _MODULE_PATH)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)

Collector = _MODULE.UTXOAgeDistributionCollector


def test_missing_profit_supply_returns_no_record(monkeypatch):
    monkeypatch.setattr(Collector, "_fetch_utxo_count", staticmethod(lambda: 123))
    monkeypatch.setattr(Collector, "_fetch_profit_supply", staticmethod(lambda: None))

    assert Collector().fetch({}) == []


def test_fetch_profit_supply_does_not_default_to_50(monkeypatch):
    class _EmptySink:
        def query_records(self, **_kwargs):
            return []

    import data_center.storage.sink_postgres as sink_module

    monkeypatch.setattr(sink_module, "get_sink", lambda: _EmptySink())
    assert Collector._fetch_profit_supply() is None


def test_real_profit_supply_still_builds_explicit_derived_record(monkeypatch):
    monkeypatch.setattr(Collector, "_fetch_utxo_count", staticmethod(lambda: 123))
    monkeypatch.setattr(Collector, "_fetch_profit_supply", staticmethod(lambda: 43.6926))

    records = Collector().fetch({})

    assert len(records) == 1
    metrics = records[0].metrics
    assert metrics["profit_supply_pct"] == 43.69
    assert metrics["short_term_holder_supply_pct"] == 24.0
    assert records[0].raw["derived"] is True
    assert "not_independent" in records[0].raw["derivation"]


@pytest.mark.parametrize("bad_value", [None, float("nan"), -1.0, 101.0])
def test_invalid_profit_supply_returns_no_record(monkeypatch, bad_value):
    monkeypatch.setattr(Collector, "_fetch_utxo_count", staticmethod(lambda: 123))
    monkeypatch.setattr(Collector, "_fetch_profit_supply", staticmethod(lambda: bad_value))

    assert Collector().fetch({}) == []
