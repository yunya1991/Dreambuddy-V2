"""macro_evidence：只读 mm_metrics / PM 表加载 consensus、fedwatch、live 场景概率。

口径（P2 #1，2026-12-09 用户确认）：
  * consensus 仅取与 event_cases actual 同量纲的 forexfactory forecast：
      cpi → us_cpi_yy_forecast（actual 是同比 %），nfp → us_nfp_forecast（actual 是千人）；
    禁止跨量纲（不得用 cpi_mm 对标 yoy actual）。
  * 命中按发布日 UTC 自然日对齐（mm_metrics timestamp = 发布日 15:00 UTC）。
  * FOMC 无 forecast：场景概率来自 live PM 决策市场或 fedwatch，映射
      hike/increase → above，no change → in_line，cut/decrease → below。
  * 缺 PM / 薄数据标 degraded 或缺席，严禁合成平坦概率。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest
from event_driven import macro_evidence as me

UTC = timezone.utc


def _ro_conn(tmp_path, schema: str, rows: list[tuple], seed=None):
    db = tmp_path / "evidence.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(schema)
    conn.executemany(
        "INSERT INTO mm_metrics (source, sub_category, metric_name, metric_value, timestamp) VALUES (?,?,?,?,?)",
        rows,
    )
    if seed is not None:
        seed(conn)
    conn.commit()
    conn.close()
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


MM_SCHEMA = (
    "CREATE TABLE mm_metrics ("
    "source TEXT, sub_category TEXT, metric_name TEXT, metric_value REAL, timestamp INTEGER);"
)


def _ts(iso: str) -> int:
    return int(datetime.fromisoformat(iso).replace(tzinfo=UTC).timestamp())


def test_load_consensus_cpi_matches_same_day_and_yy_metric(tmp_path):
    release = datetime(2026, 5, 12, 13, 30, tzinfo=UTC)  # CPI 发布 13:30 UTC
    rows = [
        (
            "forexfactory",
            "us_macro_calendar",
            "us_cpi_yy_forecast",
            3.7,
            _ts("2026-05-12T15:00:00+00:00"),
        ),
        (
            "forexfactory",
            "us_macro_calendar",
            "us_cpi_mm_forecast",
            0.3,
            _ts("2026-05-12T15:00:00+00:00"),
        ),
        (
            "forexfactory",
            "us_macro_calendar",
            "us_cpi_yy_forecast",
            9.9,
            _ts("2026-04-10T15:00:00+00:00"),
        ),
    ]
    conn = _ro_conn(tmp_path, MM_SCHEMA, rows)
    value, metric, ts = me.load_consensus(conn, "cpi", release)
    assert value == pytest.approx(3.7)
    assert metric == "us_cpi_yy_forecast"
    conn.close()


def test_load_consensus_nfp_unit_alignment(tmp_path):
    release = datetime(2026, 5, 8, 12, 30, tzinfo=UTC)
    rows = [
        (
            "forexfactory",
            "us_macro_calendar",
            "us_nfp_forecast",
            65.0,
            _ts("2026-05-08T15:00:00+00:00"),
        )
    ]
    conn = _ro_conn(tmp_path, MM_SCHEMA, rows)
    value, metric, _ = me.load_consensus(conn, "nfp", release)
    assert value == pytest.approx(65.0)  # 千人，与 event_cases actual 同量纲
    conn.close()


def test_load_consensus_fomc_has_no_forecast(tmp_path):
    conn = _ro_conn(tmp_path, MM_SCHEMA, [])
    assert me.load_consensus(conn, "fomc", datetime(2026, 12, 9, tzinfo=UTC)) == (None, None, None)
    conn.close()


def test_load_consensus_missing_day_returns_none(tmp_path):
    release = datetime(2026, 5, 12, 13, 30, tzinfo=UTC)
    rows = [
        (
            "forexfactory",
            "us_macro_calendar",
            "us_cpi_yy_forecast",
            3.7,
            _ts("2026-05-11T15:00:00+00:00"),
        )
    ]
    conn = _ro_conn(tmp_path, MM_SCHEMA, rows)
    assert me.load_consensus(conn, "cpi", release) == (None, None, None)
    conn.close()


def test_load_fedwatch_latest_le_as_of(tmp_path):
    rows = [
        ("cme", "fedwatch", "hike_prob", 0.96, _ts("2026-12-05T19:57:00+00:00")),
        ("cme", "fedwatch", "cut_prob", 0.01, _ts("2026-12-05T19:57:00+00:00")),
        ("cme", "fedwatch", "hold_prob", 0.03, _ts("2026-12-05T19:57:00+00:00")),
        ("cme", "fedwatch", "effr", 4.33, _ts("2026-12-05T19:57:00+00:00")),
        ("cme", "fedwatch", "hike_prob", 0.50, _ts("2026-12-10T00:00:00+00:00")),  # 未来，忽略
    ]
    conn = _ro_conn(tmp_path, MM_SCHEMA, rows)
    snap = me.load_fedwatch(conn, datetime(2026, 12, 9, tzinfo=UTC))
    assert snap is not None
    assert snap["hike_prob"] == pytest.approx(0.96)
    assert snap["cut_prob"] == pytest.approx(0.01)
    assert snap["hold_prob"] == pytest.approx(0.03)
    assert snap["effr"] == pytest.approx(4.33)
    conn.close()


def test_load_fedwatch_empty_returns_none(tmp_path):
    conn = _ro_conn(tmp_path, MM_SCHEMA, [])
    assert me.load_fedwatch(conn, datetime(2026, 12, 9, tzinfo=UTC)) is None
    conn.close()


@pytest.mark.parametrize(
    "question,expected",
    [
        (
            "Will the Fed increase interest rates by 25 bps after the December 2026 meeting?",
            "above",
        ),
        (
            "Will the Fed increase interest rates by 50+ bps after the December 2026 meeting?",
            "above",
        ),
        (
            "Will there be no change in Fed interest rates after the December 2026 meeting?",
            "in_line",
        ),
        (
            "Will the Fed decrease interest rates by 25 bps after the December 2026 meeting?",
            "below",
        ),
        (
            "Will the Fed decrease interest rates by 50+ bps after the December 2026 meeting?",
            "below",
        ),
        ("Who will win the election?", None),
    ],
)
def test_fomc_question_classification(question, expected):
    assert me.fomc_question_to_scenario(question) == expected


def test_yes_probability_dedupes_outcomes_before_reading_quotes(tmp_path):
    schema = MM_SCHEMA + (
        "CREATE TABLE pm_outcomes (outcome_uid TEXT, market_uid TEXT, label TEXT);"
        "CREATE TABLE pm_outcome_quotes (outcome_uid TEXT, market_uid TEXT, bid TEXT, ask TEXT, received_at TEXT);"
    )

    def seed(conn):
        outcomes = [("yes", "m1", "Yes"), ("no", "m1", "No")]
        conn.executemany("INSERT INTO pm_outcomes VALUES (?,?,?)", outcomes * 2)
        conn.executemany(
            "INSERT INTO pm_outcome_quotes VALUES (?,?,?,?,?)",
            [
                ("yes", "m1", "0.8", "0.9", "2026-12-08T19:00:00Z"),
                ("yes", "m1", "0.7", None, "2026-12-08T17:54:00Z"),
                ("no", "m1", "0.6", "0.8", "2026-12-08T17:54:00Z"),
                ("yes", "m1", "0.2", "0.4", "2026-12-08T12:37:00Z"),
            ],
        )

    conn = _ro_conn(tmp_path, schema, [], seed=seed)
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    probability, latest = me._yes_probability(conn, "m1", datetime(2026, 12, 8, 18, tzinfo=UTC))
    conn.close()

    assert probability == pytest.approx(0.3)
    assert latest == "2026-12-08T17:54:00Z"
    quote_reads = [sql for sql in statements if "FROM pm_outcome_quotes" in sql]
    assert len(quote_reads) == 2
    assert all("JOIN pm_outcomes" not in sql for sql in quote_reads)
    assert all("FROM pm_outcome_quotes WHERE outcome_uid = " in sql for sql in quote_reads)


def test_fomc_live_scenario_aggregates_yes_quotes_and_normalizes(tmp_path):
    schema = MM_SCHEMA + (
        "CREATE TABLE pm_market_versions (market_uid TEXT, question TEXT, close_time TEXT);"
        "CREATE TABLE pm_outcomes (outcome_uid TEXT, market_uid TEXT, label TEXT);"
        "CREATE TABLE pm_outcome_quotes (outcome_uid TEXT, market_uid TEXT, bid TEXT, ask TEXT, received_at TEXT);"
    )
    db = tmp_path / "ev.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(schema)
    conn.executemany(
        "INSERT INTO pm_market_versions VALUES (?,?,?)",
        [
            (
                "m_cut50",
                "Will the Fed decrease interest rates by 50+ bps after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            ),
            (
                "m_cut25",
                "Will the Fed decrease interest rates by 25 bps after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            ),
            (
                "m_hold",
                "Will there be no change in Fed interest rates after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            ),
            (
                "m_hike25",
                "Will the Fed increase interest rates by 25 bps after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            ),
            (
                "m_hike50",
                "Will the Fed increase interest rates by 50+ bps after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            ),
        ],
    )
    conn.executemany(
        "INSERT INTO pm_outcomes VALUES (?,?,?)",
        [
            ("o_cut50_no", "m_cut50", "No"),
            ("o_cut25_no", "m_cut25", "No"),
            ("o_hold_yes", "m_hold", "Yes"),
            ("o_hike25_yes", "m_hike25", "Yes"),
            ("o_hike50_no", "m_hike50", "No"),
        ],
    )
    # 价格：cut50 No=0.999 → yes .001；cut25 No=0.994 → .006；hold Yes=.019；hike25 Yes=.964；hike50 No=.986 → .014
    conn.executemany(
        "INSERT INTO pm_outcome_quotes VALUES (?,?,?,?,?)",
        [
            ("o_cut50_no", "m_cut50", "0.998", "0.999", "2026-12-05T19:57:00Z"),
            ("o_cut25_no", "m_cut25", "0.994", "0.995", "2026-12-05T19:57:00Z"),
            ("o_hold_yes", "m_hold", "0.017", "0.019", "2026-12-05T19:57:00Z"),
            ("o_hike25_yes", "m_hike25", "0.964", "0.966", "2026-12-05T19:57:00Z"),
            ("o_hike50_no", "m_hike50", "0.986", "0.988", "2026-12-05T19:57:00Z"),
        ],
    )
    conn.commit()
    conn.close()
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    res = me.load_fomc_live_scenario(
        conn,
        release_at=datetime(2026, 12, 9, 19, tzinfo=UTC),
        as_of=datetime(2026, 12, 9, tzinfo=UTC),
    )
    conn.close()
    assert res is not None
    probs = res["scenario_probabilities"]
    assert abs(sum(probs.values()) - 1.0) < 1e-9
    assert probs["above"] > probs["in_line"] > probs["below"]  # hike 主导
    assert res["source"] == "prediction_market"
    assert len(res["markets"]) == 5


def test_fomc_live_scenario_returns_none_when_no_markets(tmp_path):
    schema = MM_SCHEMA + (
        "CREATE TABLE pm_market_versions (market_uid TEXT, question TEXT, close_time TEXT);"
        "CREATE TABLE pm_outcomes (outcome_uid TEXT, market_uid TEXT, label TEXT);"
        "CREATE TABLE pm_outcome_quotes (outcome_uid TEXT, market_uid TEXT, bid TEXT, ask TEXT, received_at TEXT);"
    )
    conn = _ro_conn(tmp_path, schema, [])
    res = me.load_fomc_live_scenario(
        conn, release_at=datetime(2026, 12, 9, tzinfo=UTC), as_of=datetime(2026, 12, 9, tzinfo=UTC)
    )
    assert res is None
    conn.close()


def test_fedwatch_to_scenario_mapping():
    fw = {"hike_prob": 0.96, "cut_prob": 0.01, "hold_prob": 0.03}
    probs = me.fedwatch_to_scenario(fw)
    assert abs(sum(probs.values()) - 1.0) < 1e-9
    assert probs["above"] == pytest.approx(0.96)
    assert probs["in_line"] == pytest.approx(0.03)
    assert probs["below"] == pytest.approx(0.01)


def test_macro_live_scenario_aggregates_ranges_vs_consensus(tmp_path):
    schema = MM_SCHEMA + (
        "CREATE TABLE pm_market_versions (market_uid TEXT, question TEXT, close_time TEXT);"
        "CREATE TABLE pm_outcomes (outcome_uid TEXT, market_uid TEXT, label TEXT);"
        "CREATE TABLE pm_outcome_quotes (outcome_uid TEXT, market_uid TEXT, bid TEXT, ask TEXT, received_at TEXT);"
    )
    db = tmp_path / "ev.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(schema)
    # NFP 区间市场（单位：千人，与 consensus 同量纲）：consensus=65
    conn.executemany(
        "INSERT INTO pm_market_versions VALUES (?,?,?)",
        [
            ("n_low", "Will the US add between 0 and 50 jobs in November?", "2026-12-04T23:59:00Z"),
            (
                "n_mid",
                "Will the US add between 50 and 100 jobs in November?",
                "2026-12-04T23:59:00Z",
            ),
            (
                "n_high",
                "Will the US add between 100 and 150 jobs in November?",
                "2026-12-04T23:59:00Z",
            ),
        ],
    )
    conn.executemany(
        "INSERT INTO pm_outcomes VALUES (?,?,?)",
        [
            ("ol", "n_low", "Yes"),
            ("om", "n_mid", "Yes"),
            ("oh", "n_high", "Yes"),
        ],
    )
    conn.executemany(
        "INSERT INTO pm_outcome_quotes VALUES (?,?,?,?,?)",
        [
            ("ol", "n_low", "0.10", "0.12", "2026-12-03T00:00:00Z"),
            ("om", "n_mid", "0.50", "0.54", "2026-12-03T00:00:00Z"),
            ("oh", "n_high", "0.30", "0.32", "2026-12-03T00:00:00Z"),
        ],
    )
    conn.commit()
    conn.close()
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    res = me.load_macro_live_scenario(
        conn,
        event_type="nfp",
        release_at=datetime(2026, 12, 4, 13, 30, tzinfo=UTC),
        consensus=65.0,
        as_of=datetime(2026, 12, 4, tzinfo=UTC),
    )
    conn.close()
    assert res is not None
    probs = res["scenario_probabilities"]
    # 区间 [50,100] 含 consensus 65 → in_line 应最大
    assert probs["in_line"] == max(probs.values())
    assert abs(sum(probs.values()) - 1.0) < 1e-9


def test_macro_live_scenario_none_without_consensus_or_markets(tmp_path):
    schema = MM_SCHEMA + (
        "CREATE TABLE pm_market_versions (market_uid TEXT, question TEXT, close_time TEXT);"
        "CREATE TABLE pm_outcomes (outcome_uid TEXT, market_uid TEXT, label TEXT);"
        "CREATE TABLE pm_outcome_quotes (outcome_uid TEXT, market_uid TEXT, bid TEXT, ask TEXT, received_at TEXT);"
    )
    conn = _ro_conn(tmp_path, schema, [])
    assert (
        me.load_macro_live_scenario(
            conn,
            event_type="cpi",
            release_at=datetime(2026, 12, 10, tzinfo=UTC),
            consensus=None,
            as_of=datetime(2026, 12, 9, tzinfo=UTC),
        )
        is None
    )
    conn.close()
