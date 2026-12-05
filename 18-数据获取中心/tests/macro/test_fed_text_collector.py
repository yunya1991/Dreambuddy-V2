"""Fed 官方声明、纪要及讲话原文采集器测试。"""

from __future__ import annotations

import json

import requests
from data_center.collectors.macro.fed_text_collector import (
    FOMC_CALENDAR_URL,
    NYFED_SPEECHES_URL,
    FedTextCollector,
    _get_html,
    discover_board_speeches,
    discover_fomc_documents,
    discover_regional_speeches,
    extract_document,
    resolve_window_start,
)
from data_center.core.contract import validate_record
from data_center.events.body_store import load_bodies

FED_TEXT_MOD = "data_center.collectors.macro.fed_text_collector"
STATEMENT_URL = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20251210a.htm"
MINUTES_URL = "https://www.federalreserve.gov/monetarypolicy/fomcminutes20251125.htm"
BOARD_INDEX_URL = "https://www.federalreserve.gov/newsevents/2025-speeches.htm"


class _Response:
    def __init__(self, text: str):
        self.text = text

    def raise_for_status(self):
        return None


def _document(
    title: str,
    body: str,
    *,
    release_date: str = "",
    release_time: str = "",
) -> str:
    date_html = f'<p class="article__time">Release Date: {release_date}</p>' if release_date else ""
    time_html = f"<p>For release at {release_time}</p>" if release_time else ""
    return f"""
    <html><head><title>{title} | Federal Reserve Board</title>
      <style>.hidden {{ display: none; }}</style></head>
    <body><nav>Site navigation must not enter the body</nav>
      <h1>{title}</h1>{date_html}
      <main id="content">{time_html}<p>{body}</p>
        <script>var shouldNotAppear = true;</script>
        <style>.also-hidden {{ display: none; }}</style>
      </main>
    </body></html>
    """


def _session(mocker, pages: dict[str, str | Exception]):
    session = mocker.Mock()
    session.headers = {}

    def get(url, timeout):
        value = pages[url]
        if isinstance(value, Exception):
            raise value
        return _Response(value)

    session.get.side_effect = get
    mocker.patch(f"{FED_TEXT_MOD}.requests.Session", return_value=session)
    return session


def test_get_html_decodes_utf8_instead_of_requests_latin1_fallback(mocker):
    response = _Response("")
    response.content = "<p>October 27\u201328, 2026</p>".encode()
    session = mocker.Mock()
    session.get.return_value = response

    text = _get_html(session, MINUTES_URL)

    assert "October 27\u201328, 2026" in text


def test_discovers_only_fomc_statement_and_minutes_html():
    html = """
    <a href="/newsevents/pressreleases/monetary20251210a.htm">Statement</a>
    <a href="/monetarypolicy/fomcminutes20251125.htm">Minutes</a>
    <a href="/newsevents/pressreleases/monetary20251210a.htm">Statement duplicate</a>
    <a href="/newsevents/pressreleases/monetary20251210a1.htm">Implementation note</a>
    <a href="/monetarypolicy/files/monetary20251210a1.pdf">Implementation PDF</a>
    <a href="/monetarypolicy/files/fomcminutes20251125.pdf">Minutes PDF</a>
    <a href="https://example.com/newsevents/pressreleases/monetary20251210a.htm">Mirror</a>
    """

    docs = discover_fomc_documents(html)

    assert [(d["document_type"], d["date"], d["url"]) for d in docs] == [
        ("minutes", "2025-11-25", MINUTES_URL),
        ("statement", "2025-12-10", STATEMENT_URL),
    ]


def test_board_discovery_uses_speaker_title_and_explicit_jackson_hole_only():
    html = """
    <div class="eventlist">
      <a href="/newsevents/speech/powell20250822a.htm">Economic Outlook and Framework Review</a>
      <p class="news__speaker">Jerome H. Powell, Chair</p>
      <p class="news__location">Jackson Hole, Wyoming</p>
    </div>
    <div class="eventlist">
      <a href="/newsevents/speech/jefferson20250930a.htm">Economic Outlook</a>
      <p class="news__speaker">Philip N. Jefferson, Vice Chair</p>
    </div>
    <div class="eventlist">
      <a href="/newsevents/speech/bowman20251009a.htm">Chair Roundtable Discussion</a>
      <p class="news__speaker">Michelle W. Bowman, Governor</p>
    </div>
    """

    docs = discover_board_speeches(html, base_url=BOARD_INDEX_URL)

    assert [d["speaker"] for d in docs] == [
        "Jerome H. Powell, Chair",
        "Philip N. Jefferson, Vice Chair",
        "Michelle W. Bowman, Governor",
    ]
    assert [d["role"] for d in docs] == ["chair", "board", "board"]
    assert [d["is_chair"] for d in docs] == [1, 0, 0]
    assert [d["is_jackson_hole"] for d in docs] == [1, 0, 0]


def test_nyfed_discovery_marks_all_speakers_regional_not_presidents():
    html = """
    <div class="speech">
      <a href="/newsevents/speeches/2026/wil261123">Monetary Policy Outlook</a>
      <span class="speaker">John C. Williams, President and Chief Executive Officer</span>
    </div>
    <div class="speech">
      <a href="/newsevents/speeches/2026/smi261124">Regional Research</a>
      <span class="speaker">Alex Smith, Research Director</span>
    </div>
    <a href="/newsevents/speeches/2026/wil261123.pdf">PDF</a>
    """

    docs = discover_regional_speeches(html)

    assert len(docs) == 2
    assert [d["date"] for d in docs] == ["2026-11-23", "2026-11-24"]
    assert [d["role"] for d in docs] == ["regional", "regional"]
    assert all(d["is_regional"] == 1 for d in docs)
    assert docs[1]["speaker"] == "Alex Smith, Research Director"


def test_extract_document_removes_chrome_and_uses_explicit_release_time():
    doc = extract_document(
        _document(
            "Federal Reserve issues FOMC statement",
            "The Committee decided to maintain the target range.",
            release_date="December 10, 2025",
            release_time="2:00 p.m. EST",
        ),
        url=STATEMENT_URL,
        fallback_date="2025-12-10",
    )

    assert doc["title"] == "Federal Reserve issues FOMC statement"
    assert doc["published_at"] == "2025-12-10T19:00:00+00:00"
    assert doc["date_precision"] == "minute"
    assert "The Committee decided" in doc["content_text"]
    assert "Site navigation" not in doc["content_text"]
    assert "shouldNotAppear" not in doc["content_text"]
    assert "display: none" not in doc["content_text"]


def test_extract_document_uses_et_midnight_without_inventing_a_release_time():
    doc = extract_document(
        _document("FOMC minutes", "Participants discussed the outlook."),
        url=MINUTES_URL,
        fallback_date="2025-07-30",
    )

    assert doc["date"] == "2025-07-30"
    assert doc["published_at"] == "2025-07-30T04:00:00+00:00"
    assert doc["date_precision"] == "date"


def test_release_time_is_not_combined_with_fallback_meeting_date():
    doc = extract_document(
        _document(
            "FOMC minutes",
            "Meeting dates are not release dates.",
            release_time="2:00 p.m. EDT",
        ),
        url=MINUTES_URL,
        fallback_date="2026-10-28",
    )

    assert doc["date"] == "2026-10-28"
    assert doc["published_at"] == "2026-10-28T04:00:00+00:00"
    assert doc["date_precision"] == "date"


def test_extract_document_uses_article_metadata_not_site_chrome():
    html = """
    <html><head><meta property="og:title" content="FOMC Minutes, October 27-28, 2026"></head>
    <body><h1>Board of Governors of the Federal Reserve System</h1>
      <div id="content"><p>Container navigation</p>
        <div id="article"><h3>Minutes of the Federal Open Market Committee</h3>
          <p>Participants discussed the policy path.</p>
        </div>
      </div>
    </body></html>
    """

    doc = extract_document(html, url=MINUTES_URL, fallback_date="2026-10-28")

    assert doc["title"] == "FOMC Minutes, October 27-28, 2026"
    assert "Participants discussed the policy path." in doc["content_text"]
    assert "Container navigation" not in doc["content_text"]


def test_fetch_fomc_filters_dates_and_persists_only_body_references(mocker, tmp_path):
    pages = {
        FOMC_CALENDAR_URL: """
          <a href="/newsevents/pressreleases/monetary20251210a.htm">Statement</a>
          <a href="/monetarypolicy/fomcminutes20251125.htm">Minutes</a>
          <a href="/newsevents/pressreleases/monetary20241010a.htm">Old statement</a>
        """,
        STATEMENT_URL: _document(
            "Federal Reserve issues FOMC statement",
            "Statement policy text.",
            release_date="December 10, 2025",
            release_time="2:00 p.m. EST",
        ),
        MINUTES_URL: _document(
            "Minutes of the Federal Open Market Committee",
            "Minutes policy text.",
            release_date="November 25, 2025",
        ),
    }
    session = _session(mocker, pages)
    body_path = tmp_path / "bodies.jsonl"

    records = FedTextCollector().fetch(
        {
            "type": "fomc",
            "start_date": "2025-11-01",
            "end_date": "2025-12-31",
            "body_path": str(body_path),
        }
    )

    assert [r.metrics["document_type"] for r in records] == ["minutes", "statement"]
    assert len(load_bodies(body_path)) == 2
    assert all("20241010" not in call.args[0] for call in session.get.call_args_list)
    for rec in records:
        validate_record(rec)
        assert rec.sub_category == "fed_text"
        assert rec.metrics["body_ref"].startswith("bodies.jsonl#")
        assert rec.metrics["date_precision"] in {"date", "minute"}
        assert rec.metrics["is_chair"] in {0, 1}
        assert rec.metrics["is_regional"] in {0, 1}
        assert rec.metrics["is_jackson_hole"] in {0, 1}
        assert "content_text" not in rec.metrics
        assert "content_text" not in rec.raw
        assert not {"hawkish", "dovish", "sentiment"}.intersection(rec.metrics)


def test_fetch_board_speeches_prefilters_by_url_date_and_sets_user_agent(mocker, tmp_path):
    speech_url = "https://www.federalreserve.gov/newsevents/speech/powell20250822a.htm"
    outside_url = "https://www.federalreserve.gov/newsevents/speech/jefferson20250930a.htm"
    pages = {
        BOARD_INDEX_URL: """
          <div class="eventlist">
            <a href="/newsevents/speech/powell20250822a.htm">Economic Outlook and Framework Review</a>
            <p class="news__speaker">Jerome H. Powell, Chair</p>
            <p>Jackson Hole, Wyoming</p>
          </div>
          <div class="eventlist">
            <a href="/newsevents/speech/jefferson20250930a.htm">Outside window</a>
            <p class="news__speaker">Philip N. Jefferson, Vice Chair</p>
          </div>
        """,
        speech_url: _document("Economic Outlook and Framework Review", "Speech text."),
    }
    session = _session(mocker, pages)

    records = FedTextCollector().fetch(
        {
            "type": "speeches",
            "start_date": "2025-08-01",
            "end_date": "2025-08-31",
            "body_path": str(tmp_path / "bodies.jsonl"),
        }
    )

    assert len(records) == 1
    assert records[0].metrics["speaker"] == "Jerome H. Powell, Chair"
    assert records[0].metrics["role"] == "chair"
    assert records[0].metrics["is_chair"] == 1
    assert records[0].metrics["is_jackson_hole"] == 1
    assert records[0].metrics["date_precision"] == "date"
    assert outside_url not in [call.args[0] for call in session.get.call_args_list]
    assert "DreamBuddy" in session.headers["User-Agent"]


def test_fetch_nyfed_regional_speech_uses_official_origin(mocker, tmp_path):
    speech_url = "https://www.newyorkfed.org/newsevents/speeches/2026/wil261123"
    pages = {
        NYFED_SPEECHES_URL: """
          <div class="speech">
            <a href="/newsevents/speeches/2026/wil261123">Monetary Policy Outlook</a>
            <span class="speaker">John C. Williams, President and Chief Executive Officer</span>
          </div>
        """,
        speech_url: _document("Monetary Policy Outlook", "Regional Fed speech text."),
    }
    _session(mocker, pages)

    records = FedTextCollector().fetch(
        {
            "type": "regional",
            "start_date": "2026-11-01",
            "end_date": "2026-11-30",
            "body_path": str(tmp_path / "bodies.jsonl"),
        }
    )

    assert len(records) == 1
    assert records[0].source == "newyorkfed"
    assert records[0].metrics["role"] == "regional"
    assert records[0].metrics["is_regional"] == 1
    assert records[0].metrics["is_chair"] == 0


def test_document_failure_does_not_abort_other_documents(mocker, tmp_path):
    pages = {
        FOMC_CALENDAR_URL: """
          <a href="/newsevents/pressreleases/monetary20251210a.htm">Statement</a>
          <a href="/monetarypolicy/fomcminutes20251125.htm">Minutes</a>
        """,
        STATEMENT_URL: requests.Timeout("temporary Fed timeout"),
        MINUTES_URL: _document(
            "FOMC minutes", "Available minutes text.", release_date="November 25, 2025"
        ),
    }
    _session(mocker, pages)

    records = FedTextCollector().fetch(
        {
            "type": "fomc",
            "start_date": "2025-11-01",
            "end_date": "2025-12-31",
            "body_path": str(tmp_path / "bodies.jsonl"),
        }
    )

    assert len(records) == 1
    assert records[0].metrics["document_type"] == "minutes"
    bodies = list(load_bodies(tmp_path / "bodies.jsonl").values())
    assert len(bodies) == 1
    assert json.dumps(records[0].metrics)  # metrics 必须可序列化且保持扁平


def test_fomc_index_fetches_historical_year_page_for_2015(mocker):
    from datetime import date

    html = '<a href="/newsevents/pressreleases/monetary20150128a.htm">Statement</a>'
    get_html = mocker.patch(f"{FED_TEXT_MOD}._get_html", return_value=html)

    items = FedTextCollector()._fomc_index(mocker.Mock(), date(2015, 1, 1), date(2015, 12, 31))

    assert len(items) == 1
    assert items[0]["date"] == "2015-01-28"
    get_html.assert_called_once_with(
        mocker.ANY,
        "https://www.federalreserve.gov/monetarypolicy/fomchistorical2015.htm",
    )


def test_minutes_use_index_release_date_instead_of_meeting_date(mocker, tmp_path):
    minutes_url = "https://www.federalreserve.gov/monetarypolicy/fomcminutes20150128.htm"
    pages = {
        "https://www.federalreserve.gov/monetarypolicy/fomchistorical2015.htm": """
          <p>Minutes (Released February 18, 2015):<br/>
          <a href="/monetarypolicy/fomcminutes20150128.htm">HTML</a></p>
        """,
        minutes_url: _document(
            "FOMC Minutes, January 27-28, 2015",
            "Participants discussed the outlook.",
            release_time="2:00 p.m. EST",
        ),
    }
    _session(mocker, pages)

    records = FedTextCollector().fetch(
        {
            "type": "fomc",
            "start_date": "2015-02-18",
            "end_date": "2015-02-18",
            "body_path": str(tmp_path / "bodies.jsonl"),
        }
    )

    assert len(records) == 1
    assert records[0].metrics["date"] == "2015-02-18"
    assert records[0].timestamp == "2015-02-18T19:00:00+00:00"
    assert records[0].metrics["date_precision"] == "minute"


def test_minutes_without_source_release_date_are_skipped(mocker, tmp_path):
    pages = {
        "https://www.federalreserve.gov/monetarypolicy/fomchistorical2015.htm": (
            '<a href="/monetarypolicy/fomcminutes20150128.htm">HTML</a>'
        ),
        "https://www.federalreserve.gov/monetarypolicy/fomcminutes20150128.htm": _document(
            "FOMC Minutes, January 27-28, 2015", "Minutes text."
        ),
    }
    _session(mocker, pages)

    records = FedTextCollector().fetch(
        {
            "type": "fomc",
            "start_date": "2015-01-28",
            "end_date": "2015-01-28",
            "body_path": str(tmp_path / "bodies.jsonl"),
        }
    )

    assert records == []


def test_lookback_days_keeps_daily_task_window_fresh():
    """常驻进程的静态 start_date 会过期；lookback_days 应按运行日重算。"""
    from datetime import date

    assert resolve_window_start({"lookback_days": 60}, today=date(2026, 12, 5)) == ("2026-10-06")
    # 显式 start_date 优先，用于一次性历史回填。
    assert (
        resolve_window_start(
            {"start_date": "2015-01-01", "lookback_days": 60}, today=date(2026, 12, 5)
        )
        == "2015-01-01"
    )
    assert resolve_window_start({}, today=date(2026, 12, 5)) == "2026-01-01"
