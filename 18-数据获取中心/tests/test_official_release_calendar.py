# -*- coding: utf-8 -*-
"""official_release_calendar 解析器测试（精简 fixture，结构对齐真实官网页面）。

覆盖：Census 零售行筛选 / BEA GDP 轮次 / BOJ 换行与月份变体 / ECB Day2 与夏令时。
活验证（真实页面解析）见 SPEC-29 §7.1 落地记录。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_center.collectors.tradefin import official_release_calendar as mod  # noqa: E402

CENSUS_HTML = """
<table><tr><td>
Monthly Wholesale Trade: Sales and Inventories January 8, 2027 10:00 AM November 2026
</td></tr><tr><td>
Advance Monthly Sales for Retail and Food Services January 15, 2027 8:30 AM December 2026
</td></tr><tr><td>
Advance Monthly Sales for Retail and Food Services March 16, 2027 8:30 AM February 2027
</td></tr></table>
"""

BEA_HTML = """
<table>
<tr class="scheduled-releases-type-press">
  <td class="scheduled-date no-wrap"><div class="release-date">July 30</div>
  <small class="text-muted">8:30 AM</small></td>
  <td><div class="icon-letter"><span class="caps">N</span><span class="tail">ews</span></div></td>
  <td class="release-title">GDP (Advance Estimate), 2nd Quarter 2026</td>
</tr>
<tr class="scheduled-releases-type-press">
  <td class="scheduled-date no-wrap"><div class="release-date">December 23</div>
  <small class="text-muted">8:30 AM</small></td>
  <td><div class="icon-letter"><span class="caps">N</span><span class="tail">ews</span></div></td>
  <td class="release-title">GDP (Third Estimate), Industries, Corporate Profits, 3rd Quarter 2026</td>
</tr>
<tr class="scheduled-releases-type-press">
  <td class="scheduled-date no-wrap"><div class="release-date">December 8</div>
  <small class="text-muted">8:30 AM</small></td>
  <td class="release-title">U.S. International Trade in Goods and Services, October 2026</td>
</tr>
</table>
"""

BOJ_HTML = """
<h2 id="p2026">2026</h2>
<table>
<tr><td><a href="/en/mopo/mpmdeci/mpr_2026/k260123a.pdf">Jan. 22 (Thurs.), 23 (Fri.) [PDF 171KB]</a></td>
    <td><a href="#">Jan. 23 (Fri.) [PDF]</a></td></tr>
<tr><td>June 15
  (Mon.), 16 (Tues.)</td><td>-</td></tr>
<tr><td>Sept. 17
  (Thurs.), 18 (Fri.)</td><td>-</td></tr>
</table>
<h2 id="p2027">2027</h2>
<table>
<tr><td>July 21
  (Wed.), 22 (Thurs.)</td><td>-</td></tr>
</table>
"""

ECB_HTML = """
<div>
16/12/2026 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)
17/12/2026 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference
24/02/2027 Governing Council of the ECB: non-monetary policy meeting (virtual)
21/07/2027 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)
22/07/2027 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference
</div>
"""


def test_census_filters_retail_and_parses_release_date():
    events = mod.parse_census_retail(CENSUS_HTML)
    assert [e["event_id"] for e in events] == ["retail:2027-01-15", "retail:2027-03-16"]
    assert events[0]["event_time"] == "2027-01-15T13:30:00Z"  # EST 8:30 → 13:30 UTC
    assert events[1]["event_time"] == "2027-03-16T12:30:00Z"  # EDT 夏令时 → 12:30 UTC
    assert events[0]["type"] == "retail"
    assert events[0]["source"] == "official_calendar"
    assert "expected" not in events[0]  # 无 consensus 不编造


def test_bea_gdp_rounds_and_year_from_tab():
    events = mod.parse_bea_gdp(BEA_HTML, 2026)
    assert [e["event_id"] for e in events] == [
        "gdp:2026-07-30:advance",
        "gdp:2026-12-23:third",
    ]
    assert events[0]["subtype"] == "advance"
    assert events[1]["subtype"] == "third"
    assert events[0]["event_time"] == "2026-07-30T12:30:00Z"  # EDT
    assert events[1]["event_time"] == "2026-12-23T13:30:00Z"  # EST


def test_boj_mpm_handles_newlines_and_month_variants():
    events = mod.parse_boj_mpm(BOJ_HTML)
    assert [e["event_id"] for e in events] == [
        "boj:2026-01-23",  # 决议=会议第二日（PDF 链接包裹）
        "boj:2026-06-16",  # June 全写无点 + 换行
        "boj:2026-09-18",  # Sept. 四字母
        "boj:2027-07-22",  # 2027 锚点段
    ]
    assert events[0]["event_time"] == "2026-01-23T03:00:00Z"  # 12:00 JST → 03:00 UTC
    assert all(e["type"] == "boj" and e["subtype"] == "mpm" for e in events)


def test_ecb_takes_day2_only_and_dst():
    events = mod.parse_ecb_gc(ECB_HTML)
    assert [e["event_id"] for e in events] == ["ecb:2026-12-17", "ecb:2027-07-22"]
    assert events[0]["event_time"] == "2026-12-17T13:15:00Z"  # CET 14:15 → 13:15 UTC
    assert events[1]["event_time"] == "2027-07-22T12:15:00Z"  # CEST 夏令时 → 12:15 UTC


def test_collect_dry_run_dedupes_and_flags_empty(tmp_path, monkeypatch):
    pages = {
        mod.CENSUS_URL: CENSUS_HTML,
        mod.BEA_FULL_URL: BEA_HTML,
        mod.BEA_NEXT_YEAR_URL: BEA_HTML,  # 与 full 同 fixture → event_id 重叠去重
        mod.BOJ_URL: BOJ_HTML,
        mod.ECB_URL: ECB_HTML,
        mod.TA_WS_UPCOMING_URL: json.dumps(
            [
                {
                    "cusip": "912797WK9",
                    "announcementDate": "2026-12-03T00:00:00",
                    "competitiveAuctionCloseDate": "2026-12-07T00:00:00",
                    "competitiveAuctionCloseTime": "11:30 AM",
                }
            ]
        ),
    }
    monkeypatch.setattr(mod, "fetch", lambda url, timeout=30: pages[url])
    result = mod.collect(tmp_path / "out.jsonl", dry_run=True)
    # census 2 + bea full 2（2026）+ bea next 2（2027）+ boj 4 + ecb 2 + auction 1 = 13
    assert result["candidates"] == 13
    assert result["per_source"]["bea_gdp_full"] == 2
    assert result["per_source"]["bea_gdp_next"] == 2
    assert result["per_source"]["treasury_upcoming"] == 1
    assert result["failed_sources"] == []


def test_collect_includes_treasury_upcoming_calendar(tmp_path, monkeypatch):
    upcoming = [
        {
            "cusip": "912797WK9",
            "announcementDate": "2026-12-03T00:00:00",
            "competitiveAuctionCloseDate": "2026-12-07T00:00:00",
            "competitiveAuctionCloseTime": "11:30 AM",
        }
    ]

    def fake_fetch(url, timeout=30):
        if url == mod.TA_WS_UPCOMING_URL:
            return json.dumps(upcoming)
        return ""

    monkeypatch.setattr(mod, "fetch", fake_fetch)
    result = mod.collect(tmp_path / "out.jsonl", dry_run=True)

    assert result["candidates"] == 1
    assert result["per_source"]["treasury_upcoming"] == 1


def test_collect_writes_jsonl_backfill_compatible(tmp_path, monkeypatch):
    """collect 输出可被 19 backfill_events_history._load_rows 直接消费。"""
    monkeypatch.setattr(mod, "fetch", lambda url, timeout=30: "")
    out = tmp_path / "official.jsonl"
    # 全空 → failed_sources 标记、不写文件（防空跑产生假成功）
    result = mod.collect(out)
    assert result["candidates"] == 0
    assert len(result["failed_sources"]) == 6
    assert result["written"] == 0

    monkeypatch.setattr(mod, "fetch", lambda url, timeout=30: CENSUS_HTML)
    result = mod.collect(out)
    assert result["written"] == 2
    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    for line in lines:
        ev = json.loads(line)
        for key in ("event_id", "event_time", "type", "source", "title", "quality"):
            assert ev.get(key) not in (None, "")
        assert ev["source"] == "official_calendar"
    # 重跑幂等：已存在 event_id 不重复写
    result2 = mod.collect(out)
    assert result2["written"] == 0


def test_bea_archive_recovers_actual_release_dates_as_archived():
    html = """
    <div class="views-row"><a href="/news/2015/gdp-advance">Gross Domestic Product, 4th quarter and annual 2014 (advance estimate)</a>
      <span>January 30, 2015</span></div>
    <div class="views-row"><a href="/news/2015/gdp-third">Gross Domestic Product, 1st quarter 2015 (third estimate); Corporate Profits</a>
      <span>June 24, 2015</span></div>
    """
    events = mod.parse_bea_archive(html, "https://www.bea.gov/news/archive?year=2015")
    assert [e["event_id"] for e in events] == ["gdp:2015-01-30:advance", "gdp:2015-06-24:third"]
    assert events[0]["event_time"] == "2015-01-30T13:30:00Z"
    assert events[0]["status"] == "archived"
    assert events[0]["time_precision"] == "minute"
    assert "actual" not in events[0]


def test_ecb_decision_archive_does_not_invent_historical_clock_time():
    html = """
    <dt isoDate="2015-12-03"><div class="date">3 December 2015</div></dt>
    <dd><div class="title"><a href="/press/pr/date/2015/html/pr151203.en.html">Monetary policy decisions</a></div></dd>
    <dt isoDate="2015-10-22"><div class="date">22 October 2015</div></dt>
    <dd><div class="title"><a href="/press/pr/date/2015/html/pr151022.en.html">Monetary policy decisions</a></div></dd>
    """
    events = mod.parse_ecb_decision_archive(html, "https://www.ecb.europa.eu/2015.include")
    assert [e["event_id"] for e in events] == ["ecb:2015-10-22", "ecb:2015-12-03"]
    assert events[0]["event_time"] == "2015-10-21T22:00:00Z"
    assert events[0]["status"] == "archived"
    assert events[0]["time_precision"] == "date"
    assert events[0]["subtype"] == "decision_archive"
    assert "actual" not in events[0]


def test_boj_schedule_text_handles_one_day_cross_month_and_partial_2015():
    text = """
    Scheduled Dates of Monetary Policy Meetings in September-December 2015
    Date of MPM
    Sept. 2015 14 (Mon.), 15 (Tues.) Oct. 13 (Tues.) -- 16 (Wed.)
    Oct. 6 (Tues.), 7 (Wed.) Nov. 5 (Thurs.) -- 8 (Thurs.)
     30 (Fri.) Nov. 25 (Wed.) -- 30 (Fri.)
    Notes: release times are not the meeting date.
    Scheduled Dates of Monetary Policy Meetings in 2016
    Date of MPM
    Jan. 28 (Thurs.), 29 (Fri.) Jan. 29 (Fri.) Feb. 8 (Mon.) Mar. 18 (Fri.)
    Apr. 27 (Wed.), 28 (Thurs.) Apr. 28 (Thurs.) May 12 (Thurs.) June 21 (Tues.)
    Oct. 31 (Mon.), Nov. 1 (Tues.) Nov. 1 (Tues.) Nov. 10 (Thurs.) Dec. 26 (Mon.)
    Note: done.
    """
    events = mod.boj_events_from_text(text, "https://www.boj.or.jp/schedule.pdf")
    assert [e["event_id"] for e in events] == [
        "boj:2015-09-15",
        "boj:2015-10-07",
        "boj:2015-10-30",
        "boj:2016-01-29",
        "boj:2016-04-28",
        "boj:2016-11-01",
    ]
    assert events[0]["status"] == "archived"
    assert events[0]["time_precision"] == "date"
    assert events[0]["event_time"] == "2015-09-14T15:00:00Z"


def test_bea_archive_filter_ids_come_from_official_form_not_hardcoded():
    html = """
    <select name="created_1"><option value="1">2026</option><option value="12">2015</option></select>
    <select name="field_related_product_target_id"><option value="451">Gross Domestic Product</option></select>
    """
    years, product = mod.parse_bea_archive_filters(html)
    assert years[2015] == "12"
    assert years[2026] == "1"
    assert product == "451"


def test_history_marks_census_pre2020_gap_without_fabricating_events(tmp_path):
    result = mod.collect_history(
        2015,
        2019,
        sources=("census",),
        output_path=tmp_path / "history.jsonl",
        dry_run=True,
    )
    assert result["candidates"] == 0
    assert len(result["coverage_gaps"]) == 5
    assert all(
        gap["reason"] == "official_year_page_unavailable_pre2020" for gap in result["coverage_gaps"]
    )


def test_history_writes_archived_census_year_and_is_idempotent(tmp_path, monkeypatch):
    html = """
    <table><tr><td>Advance Monthly Sales for Retail and Food Services January 15, 2020 8:30 AM December 2019</td></tr></table>
    """
    monkeypatch.setattr(mod, "fetch", lambda url, timeout=30: html)
    out = tmp_path / "history.jsonl"
    result = mod.collect_history(2020, 2020, sources=("census",), output_path=out)
    assert result["candidates"] == 1
    assert result["coverage_gaps"] == []
    assert result["written"] == 1
    row = json.loads(out.read_text(encoding="utf-8").strip())
    assert row["status"] == "archived"
    assert row["event_id"] == "retail:2020-01-15"
    result2 = mod.collect_history(2020, 2020, sources=("census",), output_path=out)
    assert result2["written"] == 0


def test_history_bea_discovers_dynamic_filters_and_parses_archive(tmp_path, monkeypatch):
    form = """
    <select name="created_1"><option value="12">2015</option></select>
    <select name="field_related_product_target_id"><option value="451">Gross Domestic Product</option></select>
    """
    archive = """
    <div class="views-row"><a href="/news/2015/gdp">Gross Domestic Product, 4th quarter and annual 2014 (advance estimate)</a>
    <span>January 30, 2015</span></div>
    """
    monkeypatch.setattr(
        mod,
        "fetch",
        lambda url, timeout=30: form if url == mod.BEA_ARCHIVE_URL else archive,
    )
    result = mod.collect_history(
        2015, 2015, sources=("bea",), output_path=tmp_path / "history.jsonl", dry_run=True
    )
    assert result["candidates"] == 1
    assert result["coverage_gaps"] == []
    assert result["per_source"]["bea_gdp:2015"] == 1


def test_history_boj_discovers_pdf_and_marks_2015_partial_coverage(tmp_path, monkeypatch):
    index = """
    <a href="/en/mopo/mpmsche_minu/m_ref/rel150807c.pdf">Scheduled Dates of Monetary Policy Meetings in September 2015-December 2016 [PDF]</a>
    """
    text = """
    Scheduled Dates of Monetary Policy Meetings in September-December 2015
    Sept. 2015 14 (Mon.), 15 (Tues.) Oct. 13 (Tues.) -- 16 (Wed.)
    Notes: done.
    Scheduled Dates of Monetary Policy Meetings in 2016
    Jan. 28 (Thurs.), 29 (Fri.) Jan. 29 (Fri.) Feb. 8 (Mon.) Mar. 18 (Fri.)
    Note: done.
    """
    monkeypatch.setattr(mod, "fetch", lambda url, timeout=30: index)
    monkeypatch.setattr(mod, "fetch_bytes", lambda url, timeout=30: b"pdf")
    monkeypatch.setattr(mod, "boj_pdf_text", lambda payload: text)
    result = mod.collect_history(
        2015, 2015, sources=("boj",), output_path=tmp_path / "history.jsonl", dry_run=True
    )
    assert result["candidates"] == 1
    assert result["per_source"]["boj_mpm:2015"] == 1
    assert result["coverage_gaps"] == [
        {"source": "boj", "year": 2015, "reason": "official_schedule_starts_2015_09"}
    ]


def test_history_ecb_uses_decision_include_and_preserves_date_precision(tmp_path, monkeypatch):
    include = """
    <dt isoDate="2015-12-03"><div class="date">3 December 2015</div></dt>
    <dd><div class="title"><a href="/press/pr/date/2015/html/pr151203.en.html">Monetary policy decisions</a></div></dd>
    """
    monkeypatch.setattr(mod, "fetch", lambda url, timeout=30: include)
    result = mod.collect_history(
        2015, 2015, sources=("ecb",), output_path=tmp_path / "history.jsonl", dry_run=True
    )
    assert result["candidates"] == 1
    assert result["coverage_gaps"] == []
    assert result["per_source"]["ecb_decision:2015"] == 1
