"""原文类 sub_category（fed_text）绕过 Silver 的回归测试。

Fed 原文的 metrics 以 body_ref/url 等字符串为主，Silver 的数值 DF 模型会将其
压成 NaN；因此 dispatcher 需在 Silver 前整体放行，原文由 19 mm_texts 同步脚本
单独入库。
"""

from datetime import datetime, timezone
from types import SimpleNamespace

from data_center.core.contract import DataRecord
from data_center.core.dispatcher import DataCenter
from data_center.core.registry import Registry


def _text_records() -> list[DataRecord]:
    return [
        DataRecord(
            source="federalreserve",
            category="macro",
            sub_category="fed_text",
            timestamp=datetime(2025, 12, 10, 19, 0, tzinfo=timezone.utc).isoformat(),
            metrics={
                "document_type": "statement",
                "body_ref": "bodies.jsonl#abc123",
                "date": "2025-12-10",
                "is_chair": 1,
                "date_precision": "minute",
            },
            events=[],
            timeseries=[],
            raw={},
        )
    ]


class _TextCollector:
    def __init__(self, config=None):
        pass

    def fetch(self, params):
        return _text_records()


class _FailPipeline:
    called = 0

    def __init__(self, *args, **kwargs):
        pass

    def clean(self, records, source, category):
        type(self).called += 1
        return SimpleNamespace(gate_passed=True, df=object(), quality_report=[])


class _NoopDalSink:
    def write_silver(self, *args, **kwargs):
        return None


def test_fed_text_records_bypass_silver(monkeypatch):
    _FailPipeline.called = 0
    monkeypatch.setenv("EN_SILVER", "true")
    monkeypatch.setenv("SILVER_FAIL_OPEN", "false")
    monkeypatch.setattr("data_cleaning.pipeline.DataCleaningPipeline", _FailPipeline)
    monkeypatch.setattr("data_cleaning.dal_sink.DalSink", _NoopDalSink)

    registry = Registry()
    registry.register("macro", "federalreserve", _TextCollector)
    dc = DataCenter(registry=registry, env_path="")

    out = dc.fetch("macro", source="federalreserve", type="fomc")

    assert _FailPipeline.called == 0, "fed_text 不应进入 Silver 清洗链"
    assert len(out) == 1
    assert out[0].metrics["body_ref"] == "bodies.jsonl#abc123"
