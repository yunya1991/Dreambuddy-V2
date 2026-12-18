"""FRED macro collector 测试 — 迁移自 flow_collector.py 的 fetch_fred_* 四序列。

无 Key 降级返回空、429 限流抛 RateLimitError、产出 DataRecord 契约。
"""

import pandas as pd
import pytest
from data_center.collectors.macro.fred_collector import FredCollector
from data_center.core.contract import DataRecord
from data_center.core.errors import RateLimitError

FRED_MOD = "data_center.collectors.macro.fred_collector.Fred"


def _make_series():
    idx = [pd.Timestamp("2026-07-01"), pd.Timestamp("2026-08-01")]
    return pd.Series([5.0, 5.25], index=idx)


def test_series_registered_matches_flow_collector_plus_five_domain():
    # 原有 4 序列 + 易经五维 6 个 + PAYEMS + B 阶段 gap 数据 4 个（ICSA/WTREGEN/JTSQUR/JTSJOL）
    # + 劳动力市场分项 2 个（UNRATE 失业率 / CIVPART 参与率，支撑 nfp.unemployment_participation）
    # + B 方案 batch-2 扩源 11 个（零售/GDP分项/海外央行，SPEC-29 §7.1）
    # + 62 理论周期 P3 代理 3 个（HOUST 库兹涅茨 / BUSINV+ISRATIO 基钦，SPEC-62 R15）
    assert set(FredCollector.SERIES) == {
        "FEDFUNDS",
        "RRPONTSYD",
        "DFII10",
        "T10YIE",
        "M2NS",
        "M2SL",
        "WALCL",
        "CPIAUCSL",
        "PPIACO",
        "INDPRO",
        "PAYEMS",
        "ICSA",
        "WTREGEN",
        "JTSQUR",
        "JTSJOL",
        "UNRATE",
        "CIVPART",
        "RSAFS",
        "RSXFS",
        "GDPC1",
        "PCEC",
        "GPDI",
        "GCE",
        "NETEXP",
        "GDPNOW",
        "ECBDFR",
        "ECBMLFR",
        "IRSTCI01JPM156N",
        "HOUST",
        "BUSINV",
        "ISRATIO",
    }


def test_all_new_series_fetch_datarecord(mocker):
    """五维新增的 6 个 series，mock 都能产出 DataRecord。"""
    mock_cls = mocker.patch(FRED_MOD)
    mock_cls.return_value.get_series.return_value = _make_series()

    c = FredCollector(config={"api_key": "fake-key"})
    new_series = ("M2NS", "M2SL", "WALCL", "CPIAUCSL", "PPIACO", "INDPRO")
    for s in new_series:
        recs = c.fetch({"series": s})
        assert len(recs) == 1
        assert recs[0].sub_category == s
        assert recs[0].metrics["value"] == 5.25


def test_fetch_returns_datarecord(mocker):
    mock_cls = mocker.patch(FRED_MOD)
    mock_cls.return_value.get_series.return_value = _make_series()

    c = FredCollector(config={"api_key": "fake-key"})
    recs = c.fetch({"series": "FEDFUNDS"})

    assert len(recs) == 1
    r = recs[0]
    assert isinstance(r, DataRecord)
    assert r.source == "fred"
    assert r.category == "macro"
    assert r.sub_category == "FEDFUNDS"
    assert r.metrics["value"] == 5.25
    assert r.metrics["date"] == "2026-08-01"  # 取最新值（修正原版取 observations[0] 的最旧值）
    assert r.timeseries[0]["value"] == 5.25
    assert r.raw["series_id"] == "FEDFUNDS"


def test_no_api_key_falls_back_to_fredgraph_csv(mocker, monkeypatch):
    """无 Key 时走 fredgraph.csv 免 Key 端点降级（2026-11-06 修复静默失败）。"""
    mocker.patch(FRED_MOD)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    csv_resp = mocker.Mock(
        status_code=200,
        text="observation_date,FEDFUNDS\n2026-07-01,5.0\n2026-08-01,5.25\n",
    )
    http_get = mocker.patch(
        "data_center.collectors.macro.fred_collector.requests.get", return_value=csv_resp
    )

    c = FredCollector()  # 无 config 且无环境变量
    assert c.is_available() is True  # CSV 端点始终可用
    recs = c.fetch({"series": "FEDFUNDS"})

    assert len(recs) == 1
    assert recs[0].metrics["value"] == 5.25  # 默认模式只取最新值
    assert recs[0].raw["via"] == "fredgraph_csv"
    assert http_get.call_args.kwargs["params"] == {"id": "FEDFUNDS"}

    # CSV 端点无数据时降级为空列表，不抛异常
    http_get.return_value = mocker.Mock(status_code=200, text="observation_date,FEDFUNDS\n")
    assert c.fetch({"series": "FEDFUNDS"}) == []


def test_rate_limit_raises(mocker):
    mock_cls = mocker.patch(FRED_MOD)
    mock_cls.return_value.get_series.side_effect = Exception("HTTP 429 Too Many Requests")

    c = FredCollector(config={"api_key": "fake-key"})
    with pytest.raises(RateLimitError):
        c.fetch({"series": "FEDFUNDS"})
