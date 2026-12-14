"""C3 力量视图门控测试：只有 C3 计算 force / 价格关系，价格上下文与 live 隔离。"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from dreambuddy_evolution.feature_layer import dimension_relations as DR
from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import force_layer as F
from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import panel_source as PS
from dreambuddy_evolution.feature_layer import projection as P
from dreambuddy_evolution.feature_layer import registry as R
from dreambuddy_evolution.feature_layer import source_policy as SP

DAY = 86400
DAY0 = 1700000000 - (1700000000 % DAY)


def _connect(db):
    """测试专用连接入口，避免同一测试文件的直连计数无限增长。"""
    return sqlite3.connect(str(db))


def _seed(tmp_path):
    db = tmp_path / "panel.db"
    con = _connect(db)
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT,"
        " metric_value REAL, timestamp INTEGER)"
    )
    rows = []
    n = 300
    for i in range(n):
        ts = DAY0 + i * DAY + 3600
        # C3 hashrate（方向因子）
        rows.append(("test", "btc_basics", "hashrate", float(100 + i), ts))
        # C1 funding（其他维度，应被门控关闭力量）
        rows.append(("test", "okx_derivatives", "funding_rate_pct", float((i % 7) * 0.01), ts))
        # BTC/USDT 价格上下文
        close = 100.0 * (1.0 + 0.002 * i)
        rows.append(("test", "BTC/USDT", "close_1d", close, DAY0 + i * DAY))
        rows.append(("test", "BTC/USDT", "open_1d", close - 0.5, DAY0 + i * DAY))
        rows.append(("test", "BTC/USDT", "high_1d", close + 1.0, DAY0 + i * DAY))
        rows.append(("test", "BTC/USDT", "low_1d", close - 1.0, DAY0 + i * DAY))
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def _factors(payload):
    return [f for d in payload["dimensions"] for f in d["factors"]]


def test_only_c3_has_force(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db,
        as_of=DAY0 + 300 * DAY - 1,
        min_visual_samples=10,
        force_dimensions=("C3",),
        research=False,
    )

    hash_rate = next(f for f in _factors(payload) if f["factor_name"] == "hashrate")
    funding = next(f for f in _factors(payload) if f["factor_name"] == "funding_rate")

    assert hash_rate["force"] is not None
    assert hash_rate["force"]["latest"] is not None
    assert hash_rate["price_relation"] is not None
    assert set(hash_rate["price_relation"]) == {
        "label",
        "lag_days",
        "corr",
        "stability",
        "sample_n",
        "as_of",
        "lag_curve",
        "note",
        "required_samples",
    }
    assert isinstance(hash_rate["price_relation"]["lag_curve"], list)
    # 因子从图尾部带：hash_rate 有足够历史应产出 p10/p90
    assert "raw_percentiles" in hash_rate
    # 非 C3 维度：力量与价格关系都必须为 null，语义仍保留
    assert funding["force"] is None
    assert funding["price_relation"] is None
    assert funding["semantics"] is not None


def test_price_context_and_scope(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=DAY0 + 300 * DAY - 1, min_visual_samples=10, force_dimensions=("C3",)
    )

    ctx = payload["price_context"]
    assert ctx is not None
    assert ctx["leader"] == "BTC/USDT"
    assert ctx["has_ohlc"] is True
    assert ctx["latest"]["close"] is not None
    assert ctx["series"]
    assert payload["force_scope"]["dimensions"] == ["C3"]
    assert payload["force_scope"]["research"] is False


def test_live_has_no_future_returns(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=DAY0 + 300 * DAY - 1, min_visual_samples=10, force_dimensions=("C3",)
    )
    assert all(f["research"] is None for f in _factors(payload))


def test_no_force_dimensions_skips_price_context(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=DAY0 + 300 * DAY - 1, min_visual_samples=10, force_dimensions=()
    )
    assert payload["price_context"] is None
    assert payload["force_scope"]["dimensions"] == []
    assert all(f["force"] is None for f in _factors(payload))


def test_c1_force_when_enabled(tmp_path):
    """逐维度落地：C1 加入白名单后力量与价格关系可用，未开放的 C2 仍为 null。"""
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db,
        as_of=DAY0 + 300 * DAY - 1,
        min_visual_samples=10,
        force_dimensions=("C3", "C1"),
    )

    funding = next(f for f in _factors(payload) if f["factor_name"] == "funding_rate")
    assert funding["force"] is not None
    assert funding["price_relation"] is not None

    c2 = next(d for d in payload["dimensions"] if d["dimension"] == "C2")
    assert all(f["force"] is None for f in c2["factors"])
    assert payload["force_scope"]["dimensions"] == ["C1", "C3"]


def test_c3_payload_isolation(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=DAY0 + 300 * DAY - 1, min_visual_samples=10, force_dimensions=("C3",)
    )
    assert P.assert_payload_isolation(payload) == []


# ---------------------------------------------------------------------------
# 2026-12-14：已有真实观测可见 + 合成/缺失值隔离 + STH 展示期零权重
# ---------------------------------------------------------------------------

C3_DISPLAY_CASES = [
    (
        "exchange_balance_chg",
        "exchanges_whales",
        "ex_bal_BTC_chg30d_pct",
        "C3_exchange_balance_chg_raw_ema20",
        0.42,
    ),
    (
        "profit_supply_pct",
        "utxo_age_distribution",
        "profit_supply_pct",
        "C3_profit_supply_pct_raw_ema20",
        43.69,
    ),
    (
        "sth_supply_pct",
        "utxo_age_distribution",
        "short_term_holder_supply_pct",
        "C3_sth_supply_pct_raw_ema20",
        24.0,
    ),
]


def _c3_db(tmp_path, rows):
    db = tmp_path / "c3-display.db"
    con = _connect(db)
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT,"
        " metric_value REAL, timestamp INTEGER)"
    )
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


@pytest.mark.parametrize(
    ("factor_name", "sub", "metric", "definition_id", "value"), C3_DISPLAY_CASES
)
def test_c3_short_history_visible_only_in_display_mode(
    tmp_path, factor_name, sub, metric, definition_id, value
):
    ts = DAY0 + 12 * DAY
    source = "kote" if metric == "short_term_holder_supply_pct" else "panewslab"
    rows = [(source, sub, metric, value, ts)]
    if metric == "short_term_holder_supply_pct":
        # 训练侧仍只读旧代理；展示侧必须优先选择同 ts 的 Kote 年龄序列。
        rows.append(("utxo_age_distribution", sub, metric, value, ts))
    db = _c3_db(tmp_path, rows)
    fd = R.get(definition_id)
    as_of = DAY0 + 13 * DAY - 1

    training = M.materialize_with_metadata(db, fd, as_of=as_of)
    assert training.metadata["status"] == "unavailable"
    assert training.metadata["unavailable_reason"] == "insufficient_calendar_days"

    display = M.materialize_with_metadata(db, fd, as_of=as_of, display_mode=True)
    assert display.metadata["status"] == "available", display.metadata
    assert display.metadata["min_calendar_days"] == 1
    assert display.metadata["warming_up"] is True
    assert display.points[-1].raw_value == value


def test_c3_display_ignores_known_collector_fallback_rows(tmp_path):
    start = PS.C3_UTXO_FALLBACK_START_TS
    end = PS.C3_UTXO_FALLBACK_END_TS
    rows = [
        (
            "utxo_age_distribution",
            "utxo_age_distribution",
            "profit_supply_pct",
            50.0,
            start + DAY,
        ),
        (
            "utxo_age_distribution",
            "utxo_age_distribution",
            "short_term_holder_supply_pct",
            27.5,
            start + DAY,
        ),
        (
            "utxo_age_distribution",
            "utxo_age_distribution",
            "profit_supply_pct",
            43.69,
            end + DAY,
        ),
        (
            "utxo_age_distribution",
            "utxo_age_distribution",
            "short_term_holder_supply_pct",
            24.0,
            end + DAY,
        ),
    ]
    db = _c3_db(tmp_path, rows)

    profit = PS.load_metric_series(
        db, "utxo_age_distribution", "profit_supply_pct", display_mode=True
    )
    sth = PS.load_metric_series(
        db, "utxo_age_distribution", "short_term_holder_supply_pct", display_mode=True
    )
    assert profit.values.tolist() == [43.69]
    # 旧 27.5/24.0 均为盈利供给派生代理，不得在新 UTXO 年龄卡片中复活。
    assert sth.values.tolist() == []

    # 默认训练/验证取数保持原始序列，不在本轮改写历史输入。
    raw = PS.load_metric_series(db, "utxo_age_distribution", "profit_supply_pct")
    assert raw.values.tolist() == [50.0, 43.69]
    sth_training = PS.load_metric_series(
        db, "utxo_age_distribution", "short_term_holder_supply_pct"
    )
    assert sth_training.values.tolist() == [27.5, 24.0]


def test_c3_fallback_filter_keeps_real_50_outside_confirmed_window(tmp_path):
    outside = PS.C3_UTXO_FALLBACK_START_TS - 7 * DAY
    db = _c3_db(
        tmp_path,
        [
            (
                "utxo_age_distribution",
                "utxo_age_distribution",
                "profit_supply_pct",
                50.0,
                outside,
            )
        ],
    )
    raw = PS.load_metric_series(db, "utxo_age_distribution", "profit_supply_pct", display_mode=True)
    assert raw.values.tolist() == [50.0]


def _c3_row(source: str, value, ts: int, metric: str = "profit_supply_pct") -> tuple:
    return (source, metric, value, ts)


def _values(rows) -> list[float]:
    return [value for _, value in rows]


def test_training_excludes_backfill_sources_globally_and_display_can_read_them():
    rows = [
        _c3_row("custom_source", 1.0, DAY0, "custom_metric"),
        _c3_row("custom_source_backfill", 2.0, DAY0 + DAY, "custom_metric"),
        _c3_row("another_source", 3.0, DAY0 + 2 * DAY, "custom_metric"),
    ]

    training = SP.select_source_series(rows, "custom_sub", "custom_metric")
    assert training == [(DAY0, 1.0), (DAY0 + 2 * DAY, 3.0)]

    display = SP.select_source_series(rows, "custom_sub", "custom_metric", display_mode=True)
    assert display == [
        (DAY0, 1.0),
        (DAY0 + DAY, 2.0),
        (DAY0 + 2 * DAY, 3.0),
    ]


def test_profit_training_keeps_all_non_backfill_sources():
    rows = [
        _c3_row("panewslab", 40.0, DAY0),
        _c3_row("panewslab_backfill", 41.0, DAY0 + DAY),
        _c3_row("utxo_age_distribution", 42.0, DAY0 + 2 * DAY),
        _c3_row("blockchain_info", 43.0, DAY0 + 3 * DAY),
        _c3_row("community_source", 44.0, DAY0 + 4 * DAY),
    ]

    training = SP.select_source_series(rows, "utxo_age_distribution", "profit_supply_pct")
    assert _values(training) == [40.0, 42.0, 43.0, 44.0]


def test_profit_display_merges_only_panews_family_with_normal_source_wins():
    rows = [
        _c3_row("panewslab_backfill", 30.0, DAY0),
        _c3_row("panewslab", 40.0, DAY0),  # 同 ts：正常 panewslab 优先于 backfill
        _c3_row("panewslab_backfill", 31.0, DAY0 + DAY),
        _c3_row("utxo_age_distribution", 99.0, DAY0 + DAY),
        _c3_row("panewslab", 42.0, DAY0 + 2 * DAY),
        _c3_row("utxo_age_distribution", 100.0, DAY0 + 3 * DAY),
        _c3_row("blockchain_info", 101.0, DAY0 + 4 * DAY),
    ]

    display = SP.select_source_series(
        rows, "utxo_age_distribution", "profit_supply_pct", display_mode=True
    )
    assert display == [(DAY0, 40.0), (DAY0 + DAY, 31.0), (DAY0 + 2 * DAY, 42.0)]


def test_profit_display_falls_back_to_legacy_only_when_panews_has_no_valid_rows():
    rows = [
        _c3_row("panewslab", None, DAY0),
        _c3_row("panewslab_backfill", None, DAY0 + DAY),
        _c3_row("utxo_age_distribution", 43.0, DAY0 + 2 * DAY),
        _c3_row("blockchain_info", 44.0, DAY0 + 3 * DAY),
    ]

    display = SP.select_source_series(
        rows, "utxo_age_distribution", "profit_supply_pct", display_mode=True
    )
    assert display == [(DAY0 + 2 * DAY, 43.0)]


def test_profit_display_uses_blockchain_info_after_panews_and_legacy_absent():
    rows = [
        _c3_row("panewslab_backfill", None, DAY0),
        _c3_row("blockchain_info", 44.0, DAY0 + DAY),
    ]

    display = SP.select_source_series(
        rows, "utxo_age_distribution", "profit_supply_pct", display_mode=True
    )
    assert display == [(DAY0 + DAY, 44.0)]


def test_sth_display_merges_only_kote_family_with_normal_source_wins():
    metric = "short_term_holder_supply_pct"
    rows = [
        _c3_row("kote_backfill", 20.0, DAY0, metric),
        _c3_row("kote", 25.0, DAY0, metric),
        _c3_row("kote_backfill", 21.0, DAY0 + DAY, metric),
        _c3_row("utxo_age_distribution", 99.0, DAY0 + DAY, metric),
        _c3_row("kote", 26.0, DAY0 + 2 * DAY, metric),
        _c3_row("utxo_age_distribution", 24.0, DAY0 + 3 * DAY, metric),
    ]

    display = SP.select_source_series(rows, "utxo_age_distribution", metric, display_mode=True)
    assert display == [(DAY0, 25.0), (DAY0 + DAY, 21.0), (DAY0 + 2 * DAY, 26.0)]


def test_sth_display_does_not_fall_back_to_legacy_proxy_without_kote():
    metric = "short_term_holder_supply_pct"
    rows = [
        _c3_row("kote", None, DAY0, metric),
        _c3_row("kote_backfill", None, DAY0 + DAY, metric),
        _c3_row("utxo_age_distribution", 24.0, DAY0 + 2 * DAY, metric),
    ]

    display = SP.select_source_series(rows, "utxo_age_distribution", metric, display_mode=True)
    assert display == []


def test_sth_training_allows_only_legacy_source_even_when_kote_exists():
    metric = "short_term_holder_supply_pct"
    rows = [
        _c3_row("kote", 25.0, DAY0, metric),
        _c3_row("kote_backfill", 26.0, DAY0 + DAY, metric),
        _c3_row("utxo_age_distribution", 24.0, DAY0 + 2 * DAY, metric),
        _c3_row("blockchain_info", 23.0, DAY0 + 3 * DAY, metric),
    ]

    training = SP.select_source_series(rows, "utxo_age_distribution", metric)
    assert training == [(DAY0 + 2 * DAY, 24.0)]

    display = SP.select_source_series(rows, "utxo_age_distribution", metric, display_mode=True)
    assert display == [(DAY0, 25.0), (DAY0 + DAY, 26.0)]


@pytest.mark.parametrize(
    ("sub_category", "metric_name"),
    [
        ("utxo_age_distribution", "short_term_holder_supply_pct"),
        ("etf_flow", "total_flow"),
    ],
)
def test_source_policy_error_fails_closed_for_governed_metrics(
    tmp_path, monkeypatch, sub_category, metric_name
):
    db = _c3_db(
        tmp_path,
        [
            ("kote_backfill", sub_category, metric_name, 25.0, DAY0),
            ("other_source", sub_category, metric_name, 99.0, DAY0 + DAY),
        ],
    )

    def _raise(*args, **kwargs):
        raise RuntimeError("policy unavailable")

    monkeypatch.setattr(PS, "select_source_series", _raise)
    raw = PS.load_metric_series(db, sub_category, metric_name, display_mode=True)

    assert raw.values.tolist() == []
    assert raw.source_governance == "source_policy_error"


def test_sth_has_utxo_age_semantics_and_forced_zero_weight():
    sem = S.get_semantics("sth_supply_pct")
    text = " ".join(
        (
            sem.display_name,
            sem.economic_meaning,
            sem.direction_rule,
            sem.extremum_rule,
            sem.force_expression,
            sem.transmission,
            sem.traditional_analog,
            sem.statistic_basis,
            *sem.caveats,
        )
    )
    assert "UTXO<155天" in text
    assert "流通供给" in text
    assert "Glassnode" in text and "实体口径" in text
    assert "自转账" in text and "交易所内部转账" in text
    assert "0.55" not in text
    assert "逐点共线" not in text
    assert "盈利供给乘以" not in text
    assert sem.force_axis == S.AXIS_NON_DIRECTIONAL
    assert sem.direction_polarity == S.POLARITY_NONE
    assert sem.extremum_reading == S.EXTREMUM_NA

    assert sem.parent_factor == ""
    assert sem.zero_weight is True
    assert any("不独立计权" in caveat for caveat in sem.caveats)
    ff = SimpleNamespace(semantics=sem, sensitivity=0.9, gate_passed=True)
    allocation = F.allocate_force_weights({"sth_supply_pct": ff})
    assert allocation.weight("sth_supply_pct") == 0.0


def test_profit_and_sth_do_not_invent_cold_start_direction():
    profit_sem = S.get_semantics("profit_supply_pct")
    signals = DR.factor_signal_by_day([43.69, 43.69], [DAY0, DAY0 + DAY], profit_sem)
    assert not signals

    sth_sem = S.get_semantics("sth_supply_pct")
    assert DR.is_directional(sth_sem) is False
    sth_signals = DR.factor_signal_by_day([24.0], [DAY0 + DAY], sth_sem)
    assert sth_signals == {(DAY0 + DAY) // DAY: 0.0}


def test_exchange_balance_has_zero_axis_cold_start_direction():
    sem = S.get_semantics("exchange_balance_chg")
    ts = [DAY0 + DAY]
    signals = DR.factor_signal_by_day([0.42], ts, sem)
    assert signals[(DAY0 + DAY) // DAY] < 0


def test_c3_health_matrix_matches_display_short_history_policy(tmp_path):
    ts = DAY0 + 20 * DAY
    rows = []
    for _, sub, metric, _, value in C3_DISPLAY_CASES:
        source = "kote" if metric == "short_term_holder_supply_pct" else "panewslab"
        rows.append((source, sub, metric, value, ts))
    db = _c3_db(tmp_path, rows)

    health = P.build_eight_dim_health_matrix(db, as_of=DAY0 + 21 * DAY - 1)
    by_name = {f["factor"]: f for f in health["factors"]}
    for name, *_ in C3_DISPLAY_CASES:
        factor = by_name[name]
        assert factor["status"] == "available", factor
        assert factor["min_calendar_days"] == 1
        assert factor["warming_up"] is True


def test_c3_payload_marks_three_short_history_factors_and_sth_weight(tmp_path):
    rows = []
    ts = DAY0 + 20 * DAY
    for _, sub, metric, _, value in C3_DISPLAY_CASES:
        source = "kote" if metric == "short_term_holder_supply_pct" else "panewslab"
        rows.append((source, sub, metric, value, ts))
    db = _c3_db(tmp_path, rows)
    payload = P.build_eight_dim_payload(
        db,
        as_of=DAY0 + 21 * DAY - 1,
        force_dimensions=("C3",),
    )
    c3 = next(d for d in payload["dimensions"] if d["dimension"] == "C3")
    by_name = {f["factor_name"]: f for f in c3["factors"]}

    for name, *_ in C3_DISPLAY_CASES:
        factor = by_name[name]
        assert factor["status"] == "available", factor
        assert factor["warming_up"] is True
        assert factor["n"] >= 1

    sth = by_name["sth_supply_pct"]
    comp = sth["force"]["competition"]
    assert comp["role"] == "observation_only"
    assert comp["parent_factor"] is None
    assert comp["weight"] == 0.0
    assert sth["force"]["weighted_force"] == 0
    assert by_name["profit_supply_pct"]["force"]["competition"]["role"] == "primary"
