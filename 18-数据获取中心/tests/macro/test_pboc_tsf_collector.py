"""PBOC 社会融资规模官方表采集测试。"""

from __future__ import annotations

import hashlib

import pytest
from data_center.collectors.macro.pboc_tsf_collector import (
    PbocTsfCollector,
    discover_table_urls,
    records_from_html,
)

FLOW_URL = "https://www.pbc.gov.cn/flow.htm"
STOCK_URL = "https://www.pbc.gov.cn/stock.htm"

FLOW_HTML = """
<meta charset="utf-8"><table>
<tr><td>社会融资规模增量统计表</td><td>社会融资规模增量统计表</td></tr>
<tr><td>单位：亿元人民币</td><td>单位：亿元人民币</td></tr>
<tr><td>项目 月份 Month</td><td>社会融资规模增量</td></tr>
<tr><td>2015.01</td><td>20516</td></tr>
<tr><td>2015.02</td><td>13609</td></tr>
<tr><td>注：1.社会融资规模增量是指一定时期内融资额。</td><td>注：1.社会融资规模增量是指一定时期内融资额。</td></tr>
<tr><td>2.数据来源于中国人民银行。</td><td>2.数据来源于中国人民银行。</td></tr>
</table>
"""

STOCK_HTML = """
<meta charset="utf-8"><table>
<tr><td>社会融资规模存量统计表</td><td>社会融资规模存量统计表</td><td>社会融资规模存量统计表</td><td>社会融资规模存量统计表</td></tr>
<tr><td>单位：万亿元人民币</td><td>单位：万亿元人民币</td><td>单位：万亿元人民币</td><td>单位：万亿元人民币</td></tr>
<tr><td></td><td>2026.1</td><td>2026.1</td><td>2026.2</td></tr>
<tr><td>项目 Items</td><td>存量</td><td>增速（%）</td><td>存量</td></tr>
<tr><td>社会融资规模存量 AFRE(stock)</td><td>449.11</td><td>8.2</td><td>451.40</td></tr>
<tr><td>人民币贷款 RMB loans</td><td>273.30</td><td>6.1</td><td>274.15</td></tr>
<tr><td>注：1.社会融资规模存量是指期末资金余额。</td><td></td><td></td><td></td></tr>
</table>
"""


def test_parses_row_oriented_flow_without_fabricating_release_date():
    payload = FLOW_HTML.encode()
    records = records_from_html(payload, source_url=FLOW_URL)

    assert len(records) == 2
    assert records[0].source == "pboc"
    assert records[0].sub_category == "china_tsf"
    assert records[0].metrics["series"] == "actual_flow"
    assert records[0].metrics["value"] == 20516
    assert records[0].metrics["unit"] == "cny_100m"
    assert records[0].metrics["reference_period"] == "2015-01-01"
    assert "release_date" not in records[0].metrics
    assert records[0].raw["release_date"] is None
    assert records[0].raw["raw_sha256"] == hashlib.sha256(payload).hexdigest()
    assert "时期" in records[0].raw["table_note"]
    assert records[0].metrics["methodology_version"]


def test_parses_column_oriented_stock_growth_and_skips_empty_months():
    records = records_from_html(STOCK_HTML.encode(), source_url=STOCK_URL)

    assert len(records) == 2
    assert [r.metrics["reference_period"] for r in records] == ["2026-01-01", "2026-02-01"]
    assert records[0].metrics["series"] == "actual_stock"
    assert records[0].metrics["value"] == pytest.approx(449.11)
    assert records[0].metrics["growth_yoy_pct"] == pytest.approx(8.2)
    assert records[0].metrics["unit"] == "cny_trillion"
    assert records[1].metrics["value"] == pytest.approx(451.40)
    assert "growth_yoy_pct" not in records[1].metrics


def test_discovers_official_tables_and_prefers_html_over_other_formats():
    html = """
    <div>社会融资规模增量统计表
      <a href="/flow.xlsx">xls</a><a href="/flow.htm">htm</a><a href="/flow.pdf">pdf</a>
    </div>
    <div>社会融资规模存量统计表
      <a href="/stock.xlsx">xls</a><a href="https://example.com/stock.htm">htm</a>
    </div>
    """
    urls = discover_table_urls(html, "https://www.pbc.gov.cn/year/index.html")
    assert urls == ["https://www.pbc.gov.cn/flow.htm", "https://www.pbc.gov.cn/stock.xlsx"]


class _Response:
    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self):
        return None


def test_fetch_accepts_explicit_official_urls_and_persists_raw_snapshots(mocker, tmp_path):
    session = mocker.Mock()
    session.get.side_effect = [_Response(FLOW_HTML.encode()), _Response(STOCK_HTML.encode())]
    mocker.patch(
        "data_center.collectors.macro.pboc_tsf_collector.requests.Session",
        return_value=session,
    )

    records = PbocTsfCollector().fetch(
        {"table_urls": [FLOW_URL, STOCK_URL], "archive_dir": str(tmp_path)}
    )

    assert len(records) == 4
    assert len(list(tmp_path.iterdir())) == 2
    with pytest.raises(ValueError, match="官方"):
        PbocTsfCollector().fetch({"table_urls": ["https://example.com/tsf.htm"]})
