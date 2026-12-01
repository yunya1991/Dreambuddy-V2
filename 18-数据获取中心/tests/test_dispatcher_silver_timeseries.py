"""Dispatcher Silver 出口回补 timeseries 的回归测试。

背景：Silver 重建（cleaned_df_to_records）对非 OHLCV 的 chain 记录会丢
timeseries（defillama fees 日序列、protocols 列表等），导致 11 基本面
E1/E3/E4 读到空序列。dispatcher 在 Silver 出口按 sub_category 回补。
"""

from datetime import datetime, timezone
from types import SimpleNamespace

from data_center.core.contract import DataRecord
from data_center.core.dispatcher import DataCenter
from data_center.core.registry import Registry


def _record() -> DataRecord:
    return DataRecord(
        source="defillama",
        category="chain",
        sub_category="fees_uniswap",
        timestamp=datetime.now(timezone.utc).isoformat(),
        metrics={"fees_24h": 100.0, "fees_30d": 3000.0, "points": 3},
        events=[],
        timeseries=[
            {"date": "2026-11-29", "fees_usd": 90.0},
            {"date": "2026-11-30", "fees_usd": 110.0},
            {"date": "2026-12-01", "fees_usd": 100.0},
        ],
        raw={"url": "/summary/fees/uniswap"},
    )


def _rebuilt_without_ts(records, **kwargs):
    """模拟 Silver 重建结果：metadata 保留、timeseries 丢失。"""
    return [
        DataRecord(
            source=kwargs["source"],
            category=kwargs["category"],
            sub_category="fees_uniswap",
            timestamp=datetime.now(timezone.utc).isoformat(),
            metrics={"fees_24h": 100.0, "fees_30d": 3000.0},
            events=[],
            timeseries=[],
            raw={},
        )
    ]


class _StaticCollector:
    def __init__(self, config=None):
        pass

    def fetch(self, params):
        return [_record()]


class _FakePipeline:
    def __init__(self, *args, **kwargs):
        pass

    def clean(self, records, source, category):
        return SimpleNamespace(gate_passed=True, df=object(), quality_report=[])


class _NoopDalSink:
    def write_silver(self, *args, **kwargs):
        return None


def test_silver_rebuild_keeps_timeseries(monkeypatch):
    monkeypatch.setenv("EN_SILVER", "true")
    monkeypatch.setenv("SILVER_FAIL_OPEN", "false")
    monkeypatch.setattr("data_cleaning.pipeline.DataCleaningPipeline", _FakePipeline)
    monkeypatch.setattr("data_cleaning.adapters.cleaned_df_to_records", _rebuilt_without_ts)
    monkeypatch.setattr("data_cleaning.dal_sink.DalSink", _NoopDalSink)

    registry = Registry()
    registry.register("chain", "fixture", _StaticCollector)
    dc = DataCenter(registry=registry, env_path="")

    out = dc.fetch("chain", source="fixture")

    assert len(out) == 1
    assert out[0].sub_category == "fees_uniswap"
    assert len(out[0].timeseries) == 3
    assert out[0].timeseries[0]["fees_usd"] == 90.0
    assert out[0].raw.get("url") == "/summary/fees/uniswap"
