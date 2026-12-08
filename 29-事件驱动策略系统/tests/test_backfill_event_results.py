"""M0 事件结果回填与覆盖报告测试（scripts/backfill_event_results.py）。

口径：
    * 参考期 = 发布月前一月（标题可解析时优先标题）；
    * CPI = 同比 %，NFP = 月增（千人），FOMC = 目标区间上限 %；
    * 无 consensus 时 ``surprise`` 为 None 且 ``consensus_missing=True``；
    * 幂等：按 event_id 合并，missing 不得覆盖已有 ok。
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]


def _load(name: str):
    path = BASE_DIR / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _event(event_id: str, event_type: str, release_at: str, title: str = "") -> dict:
    moment = datetime.fromisoformat(release_at)
    return {
        "event_id": event_id,
        "event_type": event_type,
        "release_at": moment,
        "title": title,
    }


FED_HTML = """
<h4>2015</h4>
<table>
  <thead><tr><th>Date</th><th>Increase</th><th>Decrease</th><th>Level (%)</th></tr></thead>
  <tbody>
    <tr><td>December 17</td><td>25</td><td>0</td><td>0.25-0.50</td></tr>
  </tbody>
</table>
<h4>2016</h4>
<table>
  <tbody>
    <tr><td>December 15</td><td>25</td><td>0</td><td>0.50-0.75</td></tr>
  </tbody>
</table>
<h4>2019</h4>
<table>
  <tbody>
    <tr><td>October 31</td><td>0</td><td>25</td><td>1.50-1.75</td></tr>
  </tbody>
</table>
<h4>2020</h4>
<table>
  <tbody>
    <tr><td>March 16</td><td>0</td><td>100</td><td>0-0.25</td></tr>
    <tr><td>March 4<a href="#fn2">*</a></td><td>0</td><td>50</td><td>1.00-1.25</td></tr>
  </tbody>
</table>
"""


def test_shift_month_crosses_year():
    mod = _load("backfill_event_results")
    assert mod.shift_month(2015, 1, -1) == (2014, 12)
    assert mod.shift_month(2015, 12, 1) == (2016, 1)


def test_reference_period_prefers_title():
    mod = _load("backfill_event_results")
    release = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
    assert mod.reference_period("Consumer Price Index for November 2026", release) == (2026, 11)
    assert mod.reference_period("Employment Situation for February 2027", release) == (2027, 2)


def test_reference_period_falls_back_to_previous_month():
    mod = _load("backfill_event_results")
    release = datetime(2015, 1, 16, 13, 30, tzinfo=timezone.utc)
    assert mod.reference_period("unparsed title", release) == (2014, 12)


def test_cpi_yoy_and_missing_base():
    mod = _load("backfill_event_results")
    series = {
        (2014, 1): 233.7,
        (2015, 1): 233.7,
        (2014, 12): 234.8,
        (2015, 12): 236.5,
    }
    assert mod.cpi_yoy(series, 2015, 1) == 0.0
    assert mod.cpi_yoy(series, 2015, 12) == round((236.5 / 234.8 - 1) * 100, 2)
    assert mod.cpi_yoy(series, 2016, 1) is None  # 缺上年同月


def test_nfp_change_in_thousands():
    mod = _load("backfill_event_results")
    series = {(2014, 11): 1000.0, (2014, 12): 1253.0}
    assert mod.nfp_change(series, 2014, 12) == 253.0
    assert mod.nfp_change(series, 2015, 1) is None


def test_year_windows_respects_ten_year_limit():
    mod = _load("backfill_event_results")
    assert mod._year_windows(2013, 2026) == [(2013, 2022), (2023, 2026)]
    assert mod._year_windows(2023, 2026) == [(2023, 2026)]


def test_parse_fed_policy_actions():
    mod = _load("backfill_event_results")
    actions = mod.parse_fed_policy_actions(FED_HTML)
    assert [(a["date"].isoformat(), a["upper"]) for a in actions] == [
        ("2015-12-17", 0.5),
        ("2016-12-15", 0.75),
        ("2019-10-31", 1.75),
        ("2020-03-04", 1.25),
        ("2020-03-16", 0.25),
    ]


def test_fomc_decision_hike_hold_cut():
    mod = _load("backfill_event_results")
    from datetime import date

    actions = mod.parse_fed_policy_actions(FED_HTML)
    # 官网表用生效日（决议次日），决议日匹配须向后看 3 天
    assert mod.fomc_decision(actions, date(2015, 12, 16)) == (0.5, "hike")
    assert mod.fomc_decision(actions, date(2016, 3, 16)) == (0.5, "hold")
    assert mod.fomc_decision(actions, date(2019, 10, 30)) == (1.75, "cut")
    # 紧急降息：决议日 2020-03-03，官网生效日 2020-03-04（带脚注 "*"）
    assert mod.fomc_decision(actions, date(2020, 3, 3)) == (1.25, "cut")
    assert mod.fomc_decision(actions, date(2014, 1, 1)) == (None, None)


def test_build_record_missing_is_not_fabricated():
    mod = _load("backfill_event_results")
    event = _event(
        "e1", "cpi", "2026-12-10T13:30:00+00:00", "Consumer Price Index for November 2026"
    )
    record = mod.build_record(event, actual=None, unit="pct_yoy", source="unavailable")
    assert record["status"] == "missing"
    assert record["actual"] is None
    assert record["surprise"] is None
    assert record["consensus_missing"] is True
    assert record["reference_period"] == "2026-11"
    assert record["available_at"] == record["release_at"]
    assert record["revised"] is False
    assert record["missing_reason"] == "unavailable"


def test_missing_reason_identifies_yoy_base_gap():
    mod = _load("backfill_event_results")
    series = {(2026, 10): 340.0}  # 缺 2025-10 同比基期
    assert mod.cpi_missing_reason(series, 2026, 10) == "yoy_base_missing:2025-10"
    assert mod.cpi_missing_reason(None, 2026, 10) == "source_unavailable"
    nfp = {(2026, 10): 160000.0}
    assert mod.nfp_missing_reason(nfp, 2026, 10) == "prev_value_missing:2026-09"


def test_merge_records_is_idempotent_and_never_degrades():
    mod = _load("backfill_event_results")
    event = _event("e1", "cpi", "2026-12-10T13:30:00+00:00", "CPI for November 2026")
    ok = mod.build_record(event, actual=3.1, unit="pct_yoy", source="bls.CUUR0000SA0")
    missing = mod.build_record(event, actual=None, unit="pct_yoy", source="unavailable")

    first = mod.merge_records([], [ok])
    again = mod.merge_records(first, [ok])
    assert len(again) == 1 and again[0]["actual"] == 3.1
    # 失败结果不得把已有 ok 降级
    kept = mod.merge_records([ok], [missing])
    assert len(kept) == 1 and kept[0]["status"] == "ok" and kept[0]["actual"] == 3.1


def test_write_and_read_jsonl_roundtrip(tmp_path):
    mod = _load("backfill_event_results")
    event = _event(
        "e1", "nfp", "2026-12-04T13:30:00+00:00", "Employment Situation for November 2026"
    )
    record = mod.build_record(
        event, actual=159.0, unit="thousand_change", source="bls.CES0000000001"
    )
    path = tmp_path / "results.jsonl"
    mod.write_jsonl(path, [record, record])
    assert len(mod.read_jsonl(path)) == 2  # 写侧不负责去重，合并侧负责
    merged = mod.merge_records(mod.read_jsonl(path), [record])
    assert len(merged) == 1


def test_compute_event_coverage_marks_missing():
    mod = _load("build_coverage_report")
    events = [
        _event("c1", "cpi", "2026-01-10T13:30:00+00:00"),
        _event("c2", "cpi", "2026-02-10T13:30:00+00:00"),
    ]
    records = [
        {"event_id": "c1", "event_type": "cpi", "status": "ok", "actual": 3.0, "source": "bls.x"},
        {
            "event_id": "c2",
            "event_type": "cpi",
            "status": "missing",
            "actual": None,
            "source": "unavailable",
        },
    ]
    report = mod.compute_event_coverage(events, records, threshold=0.9)
    assert report["cpi"]["n_past"] == 2
    assert report["cpi"]["actual_nonnull"] == 1
    assert report["cpi"]["completeness"] == 0.5
    assert report["cpi"]["meets_threshold"] is False
    assert report["cpi"]["missing_sample"] == ["c2"]
    assert report["cpi"]["sources"] == {"bls.x": 1}


def test_compute_event_coverage_future_events_excluded_by_loader():
    backfill = _load("backfill_event_results")
    # 仅验证 load_dal_events 的时间窗语义：as_of 之后的事件不进入统计。
    # 使用临时 SQLite 构造最小 mm_events 表。
    import sqlite3

    db = Path("/tmp") / "test_mm_events_coverage.db"
    if db.exists():
        db.unlink()
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE mm_events (event_id TEXT PRIMARY KEY, event_time INTEGER, event_type TEXT, "
        "subtype TEXT, title TEXT, source TEXT, expected REAL, actual REAL)"
    )
    conn.execute(
        "INSERT INTO mm_events VALUES ('past', 1736500000, 'cpi', 'cpi', 'CPI for December 2024', 'x', NULL, NULL)"
    )
    conn.execute(
        "INSERT INTO mm_events VALUES ('future', 1893456000, 'cpi', 'cpi', 'CPI for January 2030', 'x', NULL, NULL)"
    )
    conn.commit()
    conn.close()
    events = backfill.load_dal_events(db, as_of=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert [event["event_id"] for event in events] == ["past"]
    db.unlink()
