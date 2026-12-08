"""P2 #1：build_event_scenario_evidence — 从 cycle_forecasts + mm_metrics/PM 生成实时场景证据。

产出 runtime/event_scenario_evidence.json（schema event_scenario_evidence.v1），供
build_event_fusion 消费。口径：
  * 仅为 phase=pre 的即将到来事件产 evidence；
  * FOMC：优先 live PM 决策市场，缺则 fedwatch 兜底（标 degraded）；
  * CPI/NFP：需 consensus + live 区间 PM，缺任一即缺席（不伪造）；
  * 每行 event_id = target.case_id，release_at 原样拷贝以通过融合端 identity 校验。
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
UTC = timezone.utc


def _load(name: str):
    path = BASE_DIR / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = _load("build_event_scenario_evidence")


def _ts(iso: str) -> int:
    return int(datetime.fromisoformat(iso).replace(tzinfo=UTC).timestamp())


PM_SCHEMA = (
    "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, metric_value REAL, timestamp INTEGER);"
    "CREATE TABLE pm_market_versions (market_uid TEXT, question TEXT, close_time TEXT);"
    "CREATE TABLE pm_outcomes (outcome_uid TEXT, market_uid TEXT, label TEXT);"
    "CREATE TABLE pm_outcome_quotes (outcome_uid TEXT, market_uid TEXT, bid TEXT, ask TEXT, received_at TEXT);"
)


def _db(tmp_path, mm_rows=(), pm_versions=(), outcomes=(), quotes=()):
    db = tmp_path / "e.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(PM_SCHEMA)
    conn.executemany(
        "INSERT INTO mm_metrics (source,sub_category,metric_name,metric_value,timestamp) VALUES (?,?,?,?,?)",
        mm_rows,
    )
    conn.executemany("INSERT INTO pm_market_versions VALUES (?,?,?)", pm_versions)
    conn.executemany("INSERT INTO pm_outcomes VALUES (?,?,?)", outcomes)
    conn.executemany("INSERT INTO pm_outcome_quotes VALUES (?,?,?,?,?)", quotes)
    conn.commit()
    conn.close()
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


AS_OF = datetime(2026, 12, 7, tzinfo=UTC)


def _targets(forecasts):
    return {"as_of": AS_OF.isoformat(), "forecasts": forecasts}


def _fcast(case_id, event_type, release_at):
    return {
        "target": {
            "case_id": case_id,
            "event_type": event_type,
            "release_at": release_at,
            "phase": "pre",
            "bucket": "us_index",
        }
    }


def test_fomc_live_pm_generates_evidence(tmp_path):
    conn = _db(
        tmp_path,
        pm_versions=[
            (
                "m_h",
                "Will the Fed increase interest rates by 25 bps after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            ),
            (
                "m_i",
                "Will there be no change in Fed interest rates after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            ),
            (
                "m_l",
                "Will the Fed decrease interest rates by 25 bps after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            ),
        ],
        outcomes=[("oh", "m_h", "Yes"), ("oi", "m_i", "Yes"), ("ol", "m_l", "Yes")],
        quotes=[
            ("oh", "m_h", "0.96", "0.98", "2026-12-05T00:00:00Z"),
            ("oi", "m_i", "0.01", "0.03", "2026-12-05T00:00:00Z"),
            ("ol", "m_l", "0.00", "0.02", "2026-12-05T00:00:00Z"),
        ],
    )
    rows = mod.build_evidence_rows(
        _targets([_fcast("evt-fomc", "fomc", "2026-12-09T19:00:00+00:00")]), conn, AS_OF
    )
    conn.close()
    assert len(rows) == 1
    row = rows[0]
    assert row["schema_version"] == "event_scenario_evidence.v1"
    assert row["event_id"] == "evt-fomc"
    assert row["event_type"] == "fomc"
    assert row["release_at"] == "2026-12-09T19:00:00+00:00"
    assert row["source"] == "prediction_market"
    probs = row["scenario_probabilities"]
    assert abs(sum(probs.values()) - 1.0) < 1e-9
    assert probs["above"] > probs["in_line"]


def test_fomc_falls_back_to_fedwatch_without_live_pm(tmp_path):
    conn = _db(
        tmp_path,
        mm_rows=[
            ("cme", "fedwatch", "hike_prob", 0.96, _ts("2026-12-05T00:00:00+00:00")),
            ("cme", "fedwatch", "hold_prob", 0.03, _ts("2026-12-05T00:00:00+00:00")),
            ("cme", "fedwatch", "cut_prob", 0.01, _ts("2026-12-05T00:00:00+00:00")),
        ],
    )
    rows = mod.build_evidence_rows(
        _targets([_fcast("evt-fomc", "fomc", "2026-12-09T19:00:00+00:00")]), conn, AS_OF
    )
    conn.close()
    assert len(rows) == 1
    assert rows[0]["source"] == "fedwatch"
    assert "pm_live_unavailable" in str(rows[0].get("degraded"))


def test_cpi_requires_consensus_and_live_pm_else_absent(tmp_path):
    # 无 live PM → 即使有 consensus 也不产 evidence（不伪造）
    conn = _db(
        tmp_path,
        mm_rows=[
            (
                "forexfactory",
                "us_macro_calendar",
                "us_cpi_yy_forecast",
                3.6,
                _ts("2026-12-10T15:00:00+00:00"),
            )
        ],
    )
    rows = mod.build_evidence_rows(
        _targets([_fcast("evt-cpi", "cpi", "2026-12-10T13:30:00+00:00")]), conn, AS_OF
    )
    conn.close()
    assert rows == []


def test_cpi_absent_without_consensus(tmp_path):
    conn = _db(tmp_path)
    rows = mod.build_evidence_rows(
        _targets([_fcast("evt-cpi", "cpi", "2026-12-10T13:30:00+00:00")]), conn, AS_OF
    )
    conn.close()
    assert rows == []


def test_cpi_with_consensus_and_live_range_pm(tmp_path):
    conn = _db(
        tmp_path,
        mm_rows=[
            (
                "forexfactory",
                "us_macro_calendar",
                "us_cpi_yy_forecast",
                3.5,
                _ts("2026-12-10T15:00:00+00:00"),
            )
        ],
        pm_versions=[
            (
                "c_lo",
                "Will CPI be between 3.0 and 3.5 percent in November?",
                "2026-12-10T23:59:00Z",
            ),
            (
                "c_hi",
                "Will CPI be between 3.5 and 4.0 percent in November?",
                "2026-12-10T23:59:00Z",
            ),
        ],
        outcomes=[("ol", "c_lo", "Yes"), ("oh", "c_hi", "Yes")],
        quotes=[
            ("ol", "c_lo", "0.40", "0.44", "2026-12-06T00:00:00Z"),
            ("oh", "c_hi", "0.40", "0.44", "2026-12-06T00:00:00Z"),
        ],
    )
    rows = mod.build_evidence_rows(
        _targets([_fcast("evt-cpi", "cpi", "2026-12-10T13:30:00+00:00")]), conn, AS_OF
    )
    conn.close()
    assert len(rows) == 1
    # consensus 3.5 落在 [3.0,3.5] 与 [3.5,4.0] 边界 → in_line 应 ≥ 单一场景
    assert (
        rows[0]["scenario_probabilities"]["in_line"] >= rows[0]["scenario_probabilities"]["above"]
    )


def test_skips_non_pre_targets(tmp_path):
    conn = _db(tmp_path)
    fcast = _fcast("evt", "fomc", "2026-12-09T19:00:00+00:00")
    fcast["target"]["phase"] = "post"
    rows = mod.build_evidence_rows(_targets([fcast]), conn, AS_OF)
    conn.close()
    assert rows == []


def test_build_writes_evidence_file(tmp_path):
    conn = _db(
        tmp_path,
        pm_versions=[
            (
                "m_h",
                "Will the Fed increase interest rates by 25 bps after the December 2026 meeting?",
                "2026-12-09T23:59:00Z",
            )
        ],
        outcomes=[("oh", "m_h", "Yes")],
        quotes=[("oh", "m_h", "0.96", "0.98", "2026-12-05T00:00:00Z")],
    )
    cycle_file = tmp_path / "cycle.json"
    cycle_file.write_text(
        json.dumps(_targets([_fcast("evt-fomc", "fomc", "2026-12-09T19:00:00+00:00")]))
    )
    out_file = tmp_path / "evidence.json"
    stats = mod.build(
        cycle_path=cycle_file, db_path=tmp_path / "e.db", out_path=out_file, as_of=AS_OF
    )
    conn.close()
    assert stats["evidence_count"] == 1
    payload = json.loads(out_file.read_text())
    assert payload["schema_version"] == "event_scenario_evidence.v1"
    assert isinstance(payload["evidence"], list) and len(payload["evidence"]) == 1


def test_same_event_across_buckets_reuses_pm_lookup(monkeypatch):
    calls = 0

    def fake_live(_conn, *, release_at, as_of):
        nonlocal calls
        calls += 1
        return {
            "scenario_probabilities": {"above": 0.2, "in_line": 0.7, "below": 0.1},
            "source": "prediction_market",
            "degraded": [],
        }

    monkeypatch.setattr(mod.macro_evidence, "load_fomc_live_scenario", fake_live)
    first = _fcast("evt-a", "fomc", "2026-12-09T19:00:00+00:00")
    second = _fcast("evt-b", "fomc", "2026-12-09T19:00:00+00:00")
    second["target"]["bucket"] = "crypto_l1l2"

    rows = mod.build_evidence_rows(_targets([first, second]), object(), AS_OF)

    assert calls == 1
    assert [row["event_id"] for row in rows] == ["evt-a", "evt-b"]
