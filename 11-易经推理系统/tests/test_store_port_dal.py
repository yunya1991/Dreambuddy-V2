# -*- coding: utf-8 -*-
"""P0-01 19-DAL 只读后端测试。"""

import json
import sqlite3

import pytest
from force_vector import _store_port as sp
from force_vector.coin_fundamental_valuation_query import query_valuation_percentile
from force_vector.sector_waterline import compute_sector_waterline


def _seed(db_path, extra_rows=None):
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    rows = []
    # 10 天市值序列：当前值处于历史中位附近
    for i in range(10):
        ts = 1_760_000_000 + i * 86400
        mc = 100.0 + i * 5.0
        rows.append(("coingecko", "chart_bitcoin", "market_cap", mc, ts))
        rows.append(("coingecko", "chart_bitcoin", "price", 1.0 + i * 0.01, ts))
        rows.append(("coingecko", "chart_bitcoin", "volume", 10.0, ts))
    rows.extend(
        [
            ("coingecko", "bitcoin", "market_cap_usd", 145.0, 1_760_900_000),
            ("coingecko", "bitcoin", "current_price_usd", 1.09, 1_760_900_000),
            ("coingecko", "bitcoin", "circulating_supply", 19_000_000.0, 1_760_900_000),
            ("coingecko", "bitcoin", "max_supply", 21_000_000.0, 1_760_900_000),
            ("defillama", "fees_uniswap", "fees_30d", 58_000_000.0, 1_760_900_000),
            ("defillama", "fees_uniswap", "fees_7d", 19_000_000.0, 1_760_900_000),
            ("defillama", "fees_uniswap", "fees_usd", 1_000_000.0, 1_760_803_200),
            ("defillama", "fees_uniswap", "fees_usd", 1_200_000.0, 1_760_889_600),
            ("defillama", "fees_uniswap", "holder_revenue_usd", 250_000.0, 1_760_889_600),
        ]
    )
    # DEX 赛道成员：造 5 条不同趋势，保证 waterline 可用
    for idx, slug in enumerate(
        ["uniswap", "curve-dao-token", "sushi", "pancakeswap-token", "1inch"]
    ):
        for i in range(10):
            ts = 1_760_000_000 + i * 86400
            mc = 100.0 + idx * 20 + i * (idx + 1)
            rows.append(("coingecko", "chart_" + slug, "market_cap", mc, ts))
            rows.append(("coingecko", "chart_" + slug, "price", 1.0 + i * 0.01, ts))
            rows.append(("coingecko", "chart_" + slug, "volume", 5.0, ts))
    conn.executemany(
        "INSERT INTO mm_metrics VALUES (?, ?, ?, ?, ?)",
        [*rows, *(extra_rows or [])],
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def dal_env(tmp_path, monkeypatch):
    db_path = tmp_path / "dal.db"
    _seed(db_path)
    monkeypatch.setenv("FV_STORE_BACKEND", "dal")
    monkeypatch.setenv("FV_DAL_DB_PATH", str(db_path))
    return str(db_path)


def test_dal_backend_available_without_18db(dal_env):
    assert sp.dal_enabled() is True
    assert sp.store_available("/nonexistent/18.db") is True


def test_chart_timeseries_is_daily(dal_env):
    payload = sp.fetch_chart_timeseries_json("bitcoin", "/nonexistent/18.db")
    series = json.loads(payload)
    assert len(series) == 10
    assert series[-1]["market_cap"] == 145.0
    dates = [item["date"] for item in series]
    assert len(dates) == len(set(dates))


def test_latest_record_synthesizes_metrics(dal_env):
    row = sp.fetch_latest_record(
        "/nonexistent/18.db",
        "defillama",
        "protocol",
        "fees_uniswap",
        "CRYPTO",
        columns="metrics, timeseries",
    )
    metrics = json.loads(row["metrics"])
    assert metrics["fees_30d"] == 58_000_000.0
    series = json.loads(row["timeseries"])
    assert [item["fees_usd"] for item in series] == [1_000_000.0, 1_200_000.0]
    assert series[-1]["holder_revenue_usd"] == 250_000.0
    assert all("fees_30d" not in item and "fees_7d" not in item for item in series)


def test_coin_info_metrics(dal_env):
    row = sp.fetch_latest_record(
        "/nonexistent/18.db",
        "coingecko",
        "coin",
        "bitcoin",
        "CRYPTO",
        columns="metrics",
    )
    metrics = json.loads(row["metrics"])
    assert metrics["market_cap_usd"] == 145.0
    assert metrics["max_supply"] == 21_000_000.0


def test_valuation_percentile_and_waterline_use_dal(dal_env):
    pct = query_valuation_percentile("BTC")
    assert 0.0 <= pct <= 100.0
    assert pct != 50.0

    waterline = compute_sector_waterline("DEX")
    assert waterline is not None
    assert waterline.member_count >= 3
    assert 0.0 <= waterline.median_percentile <= 100.0


def test_compute_all_attaches_valuation_percentile_only_when_enabled(monkeypatch):
    import force_vector.coin_fundamental_valuation_query as vq
    from force_vector.coin_fundamental_crypto import _attach_valuation_percentile

    monkeypatch.setattr(vq, "query_valuation_percentile", lambda *_args, **_kwargs: 23.4)

    result = {}
    monkeypatch.delenv("ENABLE_VALUATION_V2", raising=False)
    _attach_valuation_percentile(result, "BTC", "ignored")
    assert "valuation_percentile" not in result

    monkeypatch.setenv("ENABLE_VALUATION_V2", "1")
    _attach_valuation_percentile(result, "BTC", "ignored")
    assert result["valuation_percentile"] == 23.4


def test_valuation_v2_dal_switch_does_not_change_legacy_backend(tmp_path, monkeypatch):
    dal_path = tmp_path / "valuation-only.db"
    _seed(dal_path)
    legacy_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_path)
    conn.execute(
        "CREATE TABLE records (source TEXT, category TEXT, sub_category TEXT, "
        "timestamp INTEGER, timeseries TEXT)"
    )
    conn.commit()
    conn.close()

    monkeypatch.delenv("FV_STORE_BACKEND", raising=False)
    monkeypatch.setenv("FV_DAL_DB_PATH", str(dal_path))
    monkeypatch.setenv("VALUATION_V2_DAL", "1")

    assert sp.dal_enabled() is False
    assert sp.dal_enabled("VALUATION_V2") is True
    assert (
        sp.fetch_chart_timeseries_json("bitcoin", str(legacy_path), switch="VALUATION_V2")
        is not None
    )
    assert sp.fetch_chart_timeseries_json("bitcoin", str(legacy_path), switch="CHART") is None

    # 历史序列也必须识别 VALUATION_V2_DAL，否则传统资产适配器全部读到空。
    rows = sp.fetch_all_records(str(legacy_path), "fred", "macro", "DFII10", switch="VALUATION_V2")
    assert rows == []  # 该库无 DFII10，但证明走 DAL 而非 legacy 缺表


def test_fetch_all_records_valuation_switch_reads_dal(tmp_path, monkeypatch):
    dal_path = tmp_path / "valuation-series.db"
    _seed(
        dal_path,
        extra_rows=[
            ("fred", "DFII10", "value", 2.0, 1_760_803_200),
            ("fred", "DFII10", "value", 2.1, 1_760_889_600),
        ],
    )
    monkeypatch.delenv("FV_STORE_BACKEND", raising=False)
    monkeypatch.setenv("FV_DAL_DB_PATH", str(dal_path))
    monkeypatch.setenv("VALUATION_V2_DAL", "1")

    rows = sp.fetch_all_records(
        "/nonexistent/legacy.db", "fred", "macro", "DFII10", switch="VALUATION_V2"
    )

    assert len(rows) == 2
    assert [json.loads(row["metrics"])["value"] for row in rows] == [2.0, 2.1]


def test_fetch_all_records_explicit_dal_path_needs_no_global_switch(tmp_path, monkeypatch):
    dal_path = tmp_path / "explicit-readonly.db"
    _seed(
        dal_path,
        extra_rows=[("fred", "DFII10", "value", -1.25, 1_760_803_200)],
    )
    monkeypatch.delenv("FV_STORE_BACKEND", raising=False)
    monkeypatch.delenv("VALUATION_V2_DAL", raising=False)
    monkeypatch.setenv("FV_DAL_DB_PATH", str(tmp_path / "must-not-use.db"))

    rows = sp.fetch_all_records(
        "/nonexistent/legacy.db",
        "",
        "",
        "DFII10",
        switch="VALUATION_V2",
        dal_path=str(dal_path),
    )

    assert len(rows) == 1
    assert json.loads(rows[0]["metrics"])["value"] == -1.25


def test_dal_series_can_filter_source_without_merging_cot_vintages(tmp_path):
    dal_path = tmp_path / "cot-source.db"
    report_day = 1_765_152_000  # 2025-12-08 UTC，业务报告期
    _seed(
        dal_path,
        extra_rows=[
            ("cftc", "GOLD_FUTURES_COMEX", "noncomm_net", 120.0, report_day),
            ("cftc_cot", "GOLD_FUTURES_COMEX", "noncomm_net", 120.0, report_day + 86400 * 2),
            ("cftc_cot", "GOLD_FUTURES_COMEX", "noncomm_net", 120.0, report_day + 86400 * 3),
        ],
    )

    rows = sp.fetch_all_records(
        "",
        "cftc",
        "",
        "GOLD_FUTURES_COMEX",
        switch="VALUATION_V2",
        dal_path=str(dal_path),
    )
    points = [json.loads(row["timeseries"])[0] for row in rows]
    assert len(points) == 1
    assert points[0]["date"] == "2025-12-08"
    assert points[0]["noncomm_net"] == 120.0


def test_dal_latest_metrics_keeps_last_observation_per_metric(dal_env):
    """新稀疏时间戳只含部分指标时，不得遮蔽其他指标的最近观测。"""
    conn = sqlite3.connect(dal_env)
    try:
        # fees_7d 停留在较早时间；更新的采集只写了 fees_30d/points。
        conn.execute(
            "UPDATE mm_metrics SET timestamp = ? "
            "WHERE sub_category = 'fees_uniswap' AND metric_name = 'fees_7d'",
            (1_760_800_000,),
        )
        conn.execute(
            "INSERT INTO mm_metrics VALUES (?, ?, ?, ?, ?)",
            ("defillama", "fees_uniswap", "points", 7.0, 1_760_950_000),
        )
        conn.commit()
    finally:
        conn.close()

    metrics = sp._dal_latest_metrics("fees_uniswap")

    assert metrics is not None
    assert metrics["fees_30d"] == 58_000_000.0
    assert metrics["fees_7d"] == 19_000_000.0
    assert metrics["points"] == 7.0


def test_compute_signal_keeps_shadow_percentile_out_of_legacy_decisions(monkeypatch):
    """开启 v2 后，0-100 影子百分位不得进入旧计数/phase，只能走独立字段。"""
    import force_vector.coin_fundamental_ranker as ranker

    legacy_signals = {
        "revenue_stability": 0.8,
        "mc_fees_mean_reversion": 0.2,
        "tvl_growth_momentum": 0.0,
        "revenue_quality": 0.0,
        "supply_shrinkage_intensity": 0.0,
        "value_capture_delta": 0.0,
        "revenue_sustainability": 0.0,
        "e8_cross_sector_valuation": 0.0,
        "normalized_revenue": {"available": True},
    }

    def fake_crypto_all(_coin, _db_path=None):
        return dict(legacy_signals)

    monkeypatch.setattr(ranker, "_get_crypto_compute_all", lambda: fake_crypto_all)
    monkeypatch.setattr(ranker, "_fetch_kline_data", lambda *_a, **_k: None)
    monkeypatch.setenv("ENABLE_VALUATION_V2", "1")

    # 模拟 compute_all 在开关开启时附加影子百分位（0-100，非 [-1,1] 信号）。
    def fake_with_pct(coin, db_path=None):
        result = fake_crypto_all(coin, db_path)
        result["valuation_percentile"] = 99.0
        return result

    monkeypatch.setattr(ranker, "_get_crypto_compute_all", lambda: fake_with_pct)
    monkeypatch.setattr(
        "force_vector.coin_fundamental_valuation_query.query_valuation_percentile",
        lambda *_a, **_k: 50.0,
    )

    sig = ranker.compute_signal("UNI", db_path="/nonexistent.db")

    assert sig.error is None
    assert "valuation_percentile" not in sig.sub_signals
    assert sig.shadow_valuation_percentile == 99.0
    # 与不含影子键的旧信号完全一致：0.125 / B / insufficient / 2/8。
    assert sig.fundamental_score == pytest.approx(0.125)
    assert sig.rank == "B"
    assert sig.data_quality == "insufficient"
    assert sig.confidence == pytest.approx(0.25)


def test_writer_uses_shadow_pct_for_v2_and_legacy_pct_for_phase(monkeypatch):
    """writer 必须把旧 phase 输入与 v2 影子百分位分成两条通道。"""
    from types import SimpleNamespace

    import force_vector.bdsm_snapshot_writer as writer

    sig = SimpleNamespace(
        error=None,
        sub_signals={
            "revenue_stability": 0.8,
            "mc_fees_mean_reversion": 0.2,
            "tvl_growth_momentum": 0.0,
            "revenue_quality": 0.0,
            "supply_shrinkage_intensity": 0.0,
            "value_capture_delta": 0.0,
            "revenue_sustainability": 0.0,
        },
        fundamental_score=0.125,
        rank="B",
        confidence=0.25,
        asset_class="crypto_usdt",
        normalized_revenue={},
        shadow_valuation_percentile=99.0,
    )
    monkeypatch.setattr(
        "force_vector.coin_fundamental_ranker.compute_signal", lambda *_a, **_k: sig
    )
    monkeypatch.setattr(writer, "_fetch_snapshot_klines", lambda *_a, **_k: None)
    monkeypatch.setattr(writer, "_compute_direction_v2", lambda *a, **k: "neutral")
    monkeypatch.setattr(writer, "_detect_exit_action", lambda *a, **k: "NONE")

    captured = {}

    def fake_classify(_coin, **kwargs):
        captured["phase_pct"] = kwargs.get("valuation_percentile")
        return None

    monkeypatch.setattr(
        "force_vector.coin_fundamental_phase_classifier.classify_phase", fake_classify
    )

    def fake_shadow(coin, fundamental_pct, *_args, **_kwargs):
        captured["v2_fundamental_pct"] = fundamental_pct
        return {"schema": "valuation_v2.snapshot.v1", "status": "disabled"}

    monkeypatch.setattr(writer, "_valuation_v2_shadow", fake_shadow)

    entry = writer._build_coin_entry("UNI")

    # HEAD 旧 writer 在没有该键时固定使用中性 50；影子值不得改变旧 phase。
    assert captured["phase_pct"] == 50.0
    assert captured["v2_fundamental_pct"] == 99.0
    assert entry["valuation_percentile"] == 50.0
    assert entry["fundamental_valuation_percentile"] == 99.0
