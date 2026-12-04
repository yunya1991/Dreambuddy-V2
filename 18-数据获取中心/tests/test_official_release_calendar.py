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
    }
    monkeypatch.setattr(mod, "fetch", lambda url, timeout=30: pages[url])
    result = mod.collect(tmp_path / "out.jsonl", dry_run=True)
    # census 2 + bea full 2（2026）+ bea next 2（2027，event_id 不同不重叠）+ boj 4 + ecb 2 = 12
    assert result["candidates"] == 12
    assert result["per_source"]["bea_gdp_full"] == 2
    assert result["per_source"]["bea_gdp_next"] == 2
    assert result["failed_sources"] == []


def test_collect_writes_jsonl_backfill_compatible(tmp_path, monkeypatch):
    """collect 输出可被 19 backfill_events_history._load_rows 直接消费。"""
    monkeypatch.setattr(mod, "fetch", lambda url, timeout=30: "")
    out = tmp_path / "official.jsonl"
    # 全空 → failed_sources 标记、不写文件（防空跑产生假成功）
    result = mod.collect(out)
    assert result["candidates"] == 0
    assert len(result["failed_sources"]) == 5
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
