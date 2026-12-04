"""consensus 采集器：TE 日历解析（美国行、Forecast/Previous 列、无预期不输出）+ 写入/合并纪律。"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "18-数据获取中心"
    / "data_center"
    / "cli"
    / "collect_consensus.py"
)

SAMPLE_HTML = """
<table>
<tr><th>Date</th><th>Country</th><th>Event</th><th>Actual</th><th>Forecast</th><th>Previous</th></tr>
<tr><td>Dec 10</td><td>United States</td><td>Inflation Rate YoY</td><td></td><td>3.1%</td><td>3.0%</td></tr>
<tr><td>Dec 10</td><td>Germany</td><td>Inflation Rate YoY</td><td></td><td>2.2%</td><td>2.3%</td></tr>
<tr><td>Dec 05</td><td>United States</td><td>Non Farm Payrolls</td><td></td><td>180K</td><td>150K</td></tr>
<tr><td>Dec 06</td><td>United States</td><td>ISM Services PMI</td><td></td><td></td><td>52.1</td></tr>
</table>
"""


def _load():
    spec = importlib.util.spec_from_file_location("collect_consensus", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class TestParse:
    def test_extracts_us_cpi_and_nfp(self):
        mod = _load()
        events = mod.parse_te_calendar(SAMPLE_HTML)
        assert events["cpi"]["expected"] == 3.1
        assert events["cpi"]["previous"] == 3.0
        assert events["nfp"]["expected"] == 180.0
        assert events["cpi"]["event"] == "Inflation Rate YoY"

    def test_ignores_non_us_rows(self):
        mod = _load()
        html = SAMPLE_HTML.replace("<td>3.1%</td><td>3.0%</td>", "<td></td><td></td>")
        events = mod.parse_te_calendar(html)
        # 美国 CPI 无预期 → 不得用德国 2.2% 顶替
        assert "cpi" not in events

    def test_empty_html_and_missing_columns(self):
        mod = _load()
        assert mod.parse_te_calendar("") == {}
        assert mod.parse_te_calendar("<table><tr><th>Date</th></tr></table>") == {}


class TestWrite:
    def test_dry_run_does_not_write(self, tmp_path, capsys):
        mod = _load()
        html_file = tmp_path / "cal.html"
        html_file.write_text(SAMPLE_HTML, encoding="utf-8")
        out = tmp_path / "macro_consensus.json"
        code = mod.main(["--html-file", str(html_file), "--output", str(out), "--dry-run"])
        assert code == 0
        assert not out.exists()
        assert "cpi" in capsys.readouterr().out

    def test_writes_payload_and_29_reads_it(self, tmp_path):
        mod = _load()
        html_file = tmp_path / "cal.html"
        html_file.write_text(SAMPLE_HTML, encoding="utf-8")
        out = tmp_path / "macro_consensus.json"
        assert mod.main(["--html-file", str(html_file), "--output", str(out)]) == 0
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert payload["events"]["cpi"]["expected"] == 3.1
        assert "as_of" in payload

    def test_no_events_keeps_existing_file_untouched(self, tmp_path):
        mod = _load()
        html_file = tmp_path / "cal.html"
        html_file.write_text("<table></table>", encoding="utf-8")
        out = tmp_path / "macro_consensus.json"
        out.write_text('{"as_of":"keep"}', encoding="utf-8")
        assert mod.main(["--html-file", str(html_file), "--output", str(out)]) == 0
        assert json.loads(out.read_text(encoding="utf-8"))["as_of"] == "keep"


SAMPLE_FF = """
<table class="calendar__table">
<tr class="calendar__row"><td class="calendar__date">Dec 10</td>
<td class="calendar__currency">USD</td><td class="calendar__event"><span>CPI y/y</span></td>
<td class="calendar__actual"></td><td class="calendar__forecast"><span>3.1%</span></td>
<td class="calendar__previous"><span>3.0%</span></td></tr>
<tr class="calendar__row"><td class="calendar__currency">EUR</td>
<td class="calendar__event"><span>CPI y/y</span></td>
<td class="calendar__forecast"><span>2.2%</span></td><td class="calendar__previous"><span>2.3%</span></td></tr>
<tr class="calendar__row"><td class="calendar__currency">USD</td>
<td class="calendar__event"><span>Non-Farm Employment Change</span></td>
<td class="calendar__forecast"><span>180K</span></td><td class="calendar__previous"><span>150K</span></td></tr>
<tr class="calendar__row"><td class="calendar__currency">USD</td>
<td class="calendar__event"><span>Core CPI m/m</span></td>
<td class="calendar__forecast"><span></span></td><td class="calendar__previous"><span>0.2%</span></td></tr>
</table>
"""


class TestFfParse:
    def test_us_rows_only_and_no_fake_consensus(self):
        mod = _load()
        events = mod.parse_ff_calendar(SAMPLE_FF)
        assert events["cpi"]["expected"] == 3.1
        assert events["cpi"]["previous"] == 3.0
        assert events["nfp"]["expected"] == 180.0
        assert events["cpi"]["event"] == "CPI y/y"
        # Core CPI 无 forecast：不得用 previous 0.2% 冒充预期
        assert "core_cpi" not in events

    def test_empty(self):
        mod = _load()
        assert mod.parse_ff_calendar("") == {}
        assert mod.parse_ff_calendar("<table class='calendar__table'></table>") == {}

    def test_offline_html_uses_ff_parser(self, tmp_path):
        mod = _load()
        html_file = tmp_path / "ff.html"
        html_file.write_text(SAMPLE_FF, encoding="utf-8")
        out = tmp_path / "c.json"
        assert mod.main(["--html-file", str(html_file), "--output", str(out)]) == 0
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert payload["events"]["cpi"]["expected"] == 3.1


class TestApplyToNextRelease:
    ROWS = [
        {
            "event_id": "old",
            "type": "nfp",
            "subtype": "employment_situation",
            "event_time": "2026-11-06T13:30:00Z",
        },
        {
            "event_id": "next",
            "type": "nfp",
            "subtype": "employment_situation",
            "event_time": "2026-12-05T13:30:00Z",
        },
        {
            "event_id": "later",
            "type": "nfp",
            "subtype": "employment_situation",
            "event_time": "2027-01-08T13:30:00Z",
        },
    ]

    def test_only_next_future_release_gets_consensus(self):
        mod = _load()
        rows = [dict(r) for r in self.ROWS]
        now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        mod.apply_consensus_to_next(rows, {"nfp": {"expected": 92.0}}, now, {})
        assert "expected" not in rows[0]  # 历史行不得携带本次预期
        assert rows[1]["expected"] == 92.0
        assert "expected" not in rows[2]  # 更远期不标

    def test_no_consensus_is_noop(self):
        mod = _load()
        rows = [dict(r) for r in self.ROWS]
        now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        mod.apply_consensus_to_next(rows, {}, now, {})
        assert all("expected" not in r for r in rows)


if not SCRIPT.is_file():
    pytest.fail(f"consensus script missing: {SCRIPT}")
