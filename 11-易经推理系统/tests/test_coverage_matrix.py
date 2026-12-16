# -*- coding: utf-8 -*-
"""P0-07 覆盖可行性矩阵测试。"""

import sqlite3

from force_vector.valuation.coverage_matrix import build_coverage_matrix


def _connect(db_path):
    return sqlite3.connect(db_path)


def _seed(db_path):
    conn = _connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    rows = []
    for i in range(40):
        ts = 1_760_000_000 + i * 86400
        rows.append(("coingecko", "chart_bitcoin", "market_cap", 100.0 + i, ts))
        rows.append(("coingecko", "chart_uniswap", "market_cap", 50.0 + i, ts))
    # 180 周 = 1260 日；为 NVT 纵向估值补足够长的独立序列。
    for i in range(1260):
        rows.append(("onchain", "l1_bitcoin", "nvt_ratio", 30.0, 1_760_000_000 + i * 86400 * 7))
    rows.extend(
        [
            ("onchain", "l1_bitcoin", "nvt_ratio", 30.0, 1_760_000_000),
            ("defillama", "fees_uniswap", "fees_30d", 5_000_000.0, 1_760_000_000),
            *[
                ("defillama", "fees_uniswap", "fees_usd", 100_000.0, 1_760_000_000 + i * 86400)
                for i in range(60)
            ],
            *[
                (
                    "defillama",
                    "fees_uniswap",
                    "holder_revenue_usd",
                    25_000.0,
                    1_760_000_000 + i * 86400,
                )
                for i in range(60)
            ],
            ("yfinance", "stock_info_NVDA", "trailingPE", 40.0, 1_760_000_000),
            ("yfinance", "stock_info_NVDA", "revenueGrowth", 0.2, 1_760_000_000),
            ("yfinance", "stock_info_NVDA", "returnOnEquity", 0.5, 1_760_000_000),
            ("yfinance", "stock_info_NVDA", "operatingMargins", 0.6, 1_760_000_000),
            ("yfinance", "stock_info_NVDA", "enterpriseValue", 4_000_000_000_000, 1_760_000_000),
            *[
                (
                    "yfinance",
                    "stock_financials_NVDA",
                    "ebitda",
                    10.0 + i,
                    1_760_000_000 + i * 90 * 86400,
                )
                for i in range(8)
            ],
            ("nasdaq", "NVDA", "close", 100.0, 1_760_000_000),
            ("fred", "DFII10", "value", 2.0, 1_760_000_000),
            ("fred", "T10Y2Y", "value", 0.5, 1_760_000_000),
            ("fred", "BAMLH0A0HYM2", "value", 3.0, 1_760_000_000),
        ]
    )
    conn.executemany("INSERT INTO mm_metrics VALUES (?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()


def test_coverage_matrix_reports_methods_and_member_gate(tmp_path):
    db_path = tmp_path / "dal.db"
    _seed(db_path)
    matrix = build_coverage_matrix(str(db_path))

    groups = {item["peer_group"]: item for item in matrix["groups"]}
    assert groups["crypto.l1_btc"]["members"]["BTC"]["methods"]["nvt"] is True
    assert groups["crypto.l1_btc"]["members"]["BTC"]["methods"]["vertical"] is True
    assert groups["crypto.l1_btc"]["status"] == "insufficient_members"

    assert groups["crypto.defi"]["members"]["UNI"]["methods"]["token_holder_p_f"] is True
    assert groups["crypto.defi"]["status"] == "insufficient_members"

    assert groups["rates_credit.core"]["members"]["TLT"]["methods"]["real_rate"] is True
    assert matrix["summary"]["total_groups"] > 20


def test_twelve_week_chart_counts_as_short_vertical_coverage(tmp_path):
    db_path = tmp_path / "short-history.db"
    conn = _connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    base = 1_760_000_000
    conn.executemany(
        "INSERT INTO mm_metrics VALUES (?, ?, ?, ?, ?)",
        [
            ("coingecko", "chart_bitcoin", "market_cap", 100.0 + i, base + i * 7 * 86400)
            for i in range(12)
        ],
    )
    conn.commit()

    caps = __import__(
        "force_vector.valuation.coverage_matrix", fromlist=["_capabilities"]
    )._capabilities(conn, "BTC", "crypto")
    assert caps["vertical_mc"] is True
    conn.close()


def test_coverage_matrix_without_sources_is_no_source(tmp_path):
    db_path = tmp_path / "empty.db"
    conn = _connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    conn.commit()
    conn.close()
    matrix = build_coverage_matrix(str(db_path))
    assert matrix["summary"]["closed_groups"] == 0
    assert matrix["summary"]["no_source_groups"] > 0


def test_precious_metal_coverage_requires_computable_price_rate_pairs(tmp_path):
    from force_vector.valuation import coverage_matrix as cm

    db_path = tmp_path / "precious-pairs.db"
    conn = _connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    base = 1_760_000_000
    for i in range(47):
        ts = base + i * 7 * 86400
        conn.execute("INSERT INTO mm_metrics VALUES ('okx', 'XPT', 'close_usd', 1000, ?)", (ts,))
    for i in range(100):
        ts = base + i * 7 * 86400
        conn.execute("INSERT INTO mm_metrics VALUES ('fred', 'DFII10', 'value', 2.0, ?)", (ts,))
    for i in range(52):
        ts = base + i * 7 * 86400
        conn.execute(
            "INSERT INTO mm_metrics VALUES "
            "('cftc', 'PLATINUM_FUTURES_NYMEX', 'noncomm_net', 100, ?)",
            (ts,),
        )
    conn.commit()

    caps = cm._capabilities(conn, "XPT", "precious_metal")
    methods = cm._methods(caps, "precious_metal")
    assert caps["real_rate"] is True
    assert caps["real_rate_anchor"] is False
    assert caps["cot"] is True
    assert methods["real_rate_anchor"] is False
    assert methods["cot_z"] is True
    assert methods["vertical"] is True
    for i in range(60):
        ts = base + i * 7 * 86400
        conn.execute(
            "INSERT INTO mm_metrics VALUES ('cftc_cot', "
            "'PALLADIUM_FUTURES_NYMEX', 'noncomm_net', 100, ?)",
            (ts,),
        )
    assert cm._capabilities(conn, "XPD", "precious_metal")["cot"] is False
    conn.close()


def test_energy_and_fx_coverage_does_not_borrow_wti_or_dollar_as_prior(tmp_path):
    from force_vector.valuation import coverage_matrix as cm

    db_path = tmp_path / "energy-fx.db"
    conn = _connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    base = 1_760_000_000
    for i in range(52):
        ts = base + i * 7 * 86400
        conn.execute("INSERT INTO mm_metrics VALUES ('okx', 'CL=F', 'close', 70, ?)", (ts,))
        conn.execute(
            "INSERT INTO mm_metrics VALUES ('cftc', 'WTI_CRUDE_FUTURES_NYMEX', "
            "'noncomm_net', 100, ?)",
            (ts,),
        )
    conn.execute("INSERT INTO mm_metrics VALUES ('fred', 'DTWEXBGS', 'value', 120, ?)", (base,))
    conn.commit()

    cl = cm._capabilities(conn, "CL", "energy")
    bz = cm._capabilities(conn, "BZ", "energy")
    dxy = cm._capabilities(conn, "DXY", "fx")
    assert cl["cot"] is True and cl["price"] is True
    assert bz["cot"] is False and bz["price"] is False
    assert cm._methods(bz, "energy")["cot_z"] is False
    assert dxy["dollar"] is True
    assert cm._methods(dxy, "fx")["ppp_reer"] is False
    conn.close()


def test_cot_lme_protocol_tvl_and_etf_flow_keys(tmp_path):
    from force_vector.valuation import coverage_matrix as cm

    db_path = tmp_path / "keys.db"
    conn = _connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    rows = []
    for sub, metric in [
        ("GOLD_FUTURES_COMEX", "noncomm_net"),
        ("PLATINUM_FUTURES_NYMEX", "noncomm_net"),
        ("PALLADIUM_FUTURES_NYMEX", "noncomm_net"),
        ("LME_COPPER_STOCK", "stock"),
        ("protocol_tvl_uniswap", "tvl_usd"),
        ("etf_flow_SPY", "net_flow_usd"),
    ]:
        rows.append(("test", sub, metric, 1.0, 1_760_000_000))
    for i in range(60):
        ts = 1_760_000_000 + i * 86400
        rows.append(("test", "fees_uniswap", "fees_usd", 1.0, ts))
        rows.append(("test", "fees_uniswap", "holder_revenue_usd", 0.25, ts))
        rows.append(("test", "protocol_tvl_uniswap", "tvl_usd", 1.0, ts))
    conn.executemany("INSERT INTO mm_metrics VALUES (?, ?, ?, ?, ?)", rows)
    conn.commit()

    assert cm._capabilities(conn, "XAU", "precious_metal")["cot"] is False
    assert cm._capabilities(conn, "XPT", "precious_metal")["cot"] is False
    assert cm._capabilities(conn, "XPD", "precious_metal")["cot"] is False
    assert cm._capabilities(conn, "CU", "industrial_metal")["inventory"] is False
    for i in range(52):
        ts = 1_760_000_000 + i * 7 * 86400
        for cot_key in (
            "GOLD_FUTURES_COMEX",
            "PLATINUM_FUTURES_NYMEX",
            "PALLADIUM_FUTURES_NYMEX",
        ):
            conn.execute(
                "INSERT OR REPLACE INTO mm_metrics VALUES (?, ?, ?, ?, ?)",
                ("cftc", cot_key, "noncomm_net", 1.0, ts),
            )
        conn.execute(
            "INSERT INTO mm_metrics VALUES (?, ?, ?, ?, ?)",
            ("test", "LME_COPPER_STOCK", "stock", 1.0, ts),
        )
        conn.execute(
            "INSERT INTO mm_metrics VALUES (?, ?, ?, ?, ?)",
            ("cftc", "COPPER_FUTURES_COMEX", "noncomm_net", 1.0, ts),
        )
    conn.commit()
    assert cm._capabilities(conn, "CU", "industrial_metal")["inventory"] is True
    assert cm._capabilities(conn, "XCU", "industrial_metal")["inventory"] is True
    assert cm._capabilities(conn, "XCU", "industrial_metal")["cot"] is True
    assert cm._capabilities(conn, "UNI", "crypto")["tvl"] is True
    assert cm._capabilities(conn, "UNI", "crypto")["fees"] is True
    assert cm._capabilities(conn, "SPY", "us_etf")["flow"] is True

    conn.execute("DELETE FROM mm_metrics WHERE sub_category='fees_uniswap'")
    conn.commit()
    assert cm._capabilities(conn, "UNI", "crypto")["fees"] is False
    conn.close()
