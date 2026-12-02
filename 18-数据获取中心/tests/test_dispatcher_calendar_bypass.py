"""日历类 sub_category 绕过 Silver 清洗转换的回归测试。

背景（FIXLIST-cross-validation-mult-degraded-20261202 #2 第三环）：
fomc_calendar 53 条会议记录过 QualityGate 后，Silver 清洗链的 DF 转换
把 53 行压成 1 行全 NaN（timestamp=1970），cleaned_df_to_records 重建出
{'asset': ''} 废记录 —— Silver DF 模型面向数值型/OHLCV 指标，无法承载
「多行独立事件、无数值 value 列」的日历数据。
修复：dispatcher 对 CALENDAR_SUB_CATEGORIES 跳过 Silver 清洗链，
原始 records 直接落库（质量检查仍由 scheduler 侧 QualityChecker 告警承担）。
"""

from datetime import datetime, timezone
from types import SimpleNamespace

from data_center.core.contract import DataRecord
from data_center.core.dispatcher import DataCenter
from data_center.core.registry import Registry


def _cal_records() -> list[DataRecord]:
    return [
        DataRecord(
            source="cme",
            category="macro",
            sub_category="fomc_calendar",
            timestamp=dt.isoformat(),
            metrics={"timestamp": dt.timestamp(), "date": dt.strftime("%Y-%m-%d")},
            events=[],
            timeseries=[],
            raw={"meeting_date": dt.strftime("%Y-%m-%d")},
        )
        for dt in (
            datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc),
            datetime(2027, 1, 27, 19, 0, tzinfo=timezone.utc),
        )
    ]


class _CalendarCollector:
    def __init__(self, config=None):
        pass

    def fetch(self, params):
        return _cal_records()


class _FlattenPipeline:
    """模拟线上 Silver 行为：53 行日历被压成 1 行 NaN。被调用即标记。"""

    called = 0

    def __init__(self, *args, **kwargs):
        pass

    def clean(self, records, source, category):
        type(self).called += 1
        return SimpleNamespace(gate_passed=True, df=object(), quality_report=[])


class _NoopDalSink:
    def write_silver(self, *args, **kwargs):
        return None


def _make_dc() -> DataCenter:
    registry = Registry()
    registry.register("macro", "cme", _CalendarCollector)
    return DataCenter(registry=registry, env_path="")


def test_calendar_records_bypass_silver(monkeypatch):
    """日历类记录必须原样返回，且不进入 Silver 清洗链。"""
    _FlattenPipeline.called = 0
    monkeypatch.setenv("EN_SILVER", "true")
    monkeypatch.setenv("SILVER_FAIL_OPEN", "false")
    monkeypatch.setattr("data_cleaning.pipeline.DataCleaningPipeline", _FlattenPipeline)
    monkeypatch.setattr("data_cleaning.dal_sink.DalSink", _NoopDalSink)

    dc = _make_dc()
    out = dc.fetch("macro", source="cme", type="fomc_calendar")

    assert _FlattenPipeline.called == 0, "日历记录不应进入 Silver 清洗链"
    assert len(out) == 2, f"日历记录被 Silver 压扁: {len(out)} 条"
    assert {r.metrics["date"] for r in out} == {"2026-12-09", "2027-01-27"}


def test_non_calendar_macro_still_goes_through_silver(monkeypatch):
    """对照：非日历 macro 记录仍走 Silver（豁免不扩散）。"""
    _FlattenPipeline.called = 0
    monkeypatch.setenv("EN_SILVER", "true")
    monkeypatch.setenv("SILVER_FAIL_OPEN", "true")
    monkeypatch.setattr("data_cleaning.pipeline.DataCleaningPipeline", _FlattenPipeline)
    monkeypatch.setattr("data_cleaning.dal_sink.DalSink", _NoopDalSink)

    registry = Registry()
    registry.register("macro", "cme", _CalendarCollector)
    dc = DataCenter(registry=registry, env_path="")
    # 非日历 sub_category（fedwatch）走同一 collector 但改 sub_category
    orig = _CalendarCollector.fetch

    def _fedwatch(self, params):
        recs = orig(self, params)
        for r in recs:
            r.sub_category = "fedwatch"
        return recs

    monkeypatch.setattr(_CalendarCollector, "fetch", _fedwatch)
    dc.fetch("macro", source="cme", type="fedwatch")
    assert _FlattenPipeline.called == 1, "非日历 macro 记录仍应走 Silver 清洗链"
