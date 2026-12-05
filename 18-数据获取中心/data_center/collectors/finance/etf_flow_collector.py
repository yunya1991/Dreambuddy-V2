"""Bitcoin ETF Flow 采集器 — farside.co.uk 免费 HTML 表格。

数据源: https://farside.co.uk/bitcoin-etf-flow-all-data/
- 无需 API key，免费
- HTML 表格每日更新，按发行商拆分 ETF 净流入/流出
- 用于 AGI 蓝图 Phase4.3 ETF 资金流信号 + 五维设计 D7

解析策略：
  1. ScraplingEngine static mode 抓取 HTML
  2. Scrapy Selector 解析 <table> 行列
  3. 汇总总净流入 + per-issuer 数据
"""

from __future__ import annotations

from datetime import datetime, timezone

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

FARSIDE_URL = "https://farside.co.uk/bitcoin-etf-flow-all-data/"
FARSIDE_ETH_URL = "https://farside.co.uk/ethereum-etf-flow-all-data/"

# 非 BTC 资产的 sub_category 独立命名，避免覆盖 BTC 的 etf_flow 序列
_SUB_CATEGORY_BY_ASSET = {"BTC": "etf_flow"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


class EtfFlowCollector(BaseCollector):
    """现货 ETF 每日净流入/流出采集器（默认 BTC，可用 asset/url 扩展 ETH）。"""

    source = "etf_flow"
    category = "finance"

    def is_available(self) -> bool:
        return True  # 免费 HTML 页面

    def fetch(self, params: dict) -> list[DataRecord]:
        asset = str(params.get("asset", "BTC")).upper()
        url = params.get("url", FARSIDE_ETH_URL if asset == "ETH" else FARSIDE_URL)
        html = self._fetch_html(url)
        items = self._parse_html(html) if html else []
        if not items:
            # 云端 IP 常被 Cloudflare 拦截：回退到 r.jina.ai（先 markdown，再 HTML）
            items = self._parse_markdown(self._fetch_jina(url))
        if not items:
            items = self._parse_html(self._fetch_jina(url, return_format="html"))
        if not items:
            return []
        return self._build_records(items, asset)

    def _fetch_html(self, url: str) -> str:
        """用 ScraplingEngine stealthy mode 绕过 Cloudflare 抓取 HTML。"""
        # farside.co.uk 有 Cloudflare 防护，必须用 stealthy mode
        try:
            from data_center.crawler.scrapling_engine import ScraplingEngine

            engine = ScraplingEngine()
            html = engine.fetch_html(url, mode="stealthy")
            if html and len(html) > 1000:
                return html
            # stealthy 失败则回退到 http mode
            html = engine.fetch_html(url, mode="http")
            if html and len(html) > 1000:
                return html
        except Exception:
            pass
        # 最终回退到 requests（大概率被 Cloudflare 拦截，但保留兜底）
        try:
            import requests

            resp = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
            resp.raise_for_status()
            return resp.text
        except Exception:
            return ""

    @staticmethod
    def _fetch_jina(url: str, return_format: str = "markdown") -> str:
        """Cloudflare 拦截时的回退：r.jina.ai 渲染页面。

        ETH 每日流向页在 markdown 下可能丢失表格，需再用 html 格式兜底。
        """
        try:
            import requests

            resp = requests.get(
                f"https://r.jina.ai/{url}",
                timeout=90,
                headers={"User-Agent": "Mozilla/5.0", "X-Return-Format": return_format},
            )
            resp.raise_for_status()
            return resp.text
        except Exception:
            return ""

    def _parse_markdown(self, markdown: str) -> list[dict]:
        """解析 jina markdown 管道表格（与 HTML 表格语义一致）。"""
        if not markdown:
            return []
        headers: list[str] | None = None
        items: list[dict] = []
        for line in markdown.splitlines():
            line = line.strip()
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(set(c) <= {"-", ":", " "} for c in cells if c):
                continue  # 分隔行
            if headers is None:
                headers = cells
                continue
            if not cells or not cells[0] or cells[0].lower() in ("total", "sum", "date"):
                continue
            flows: dict[str, float] = {}
            for i, val in enumerate(cells[1:], 1):
                header = headers[i] if i < len(headers) else f"col_{i}"
                if not header or header.lower() in ("total", "sum", "date"):
                    continue
                num = self._to_float(val)
                if num is not None:
                    flows[header] = num
            if flows:
                items.append({"date": cells[0], **flows})
        return items

    def _parse_html(self, html: str) -> list[dict]:
        """解析 farside 表格，返回 per-date ETF flow 列表。"""
        try:
            from scrapy import Selector
        except ImportError:
            return []

        sel = Selector(text=html)
        tables = sel.css("table")
        if not tables:
            return []

        # farside 页面可能同时含汇总表与明细表：取行数最多的一张，避免表头/数据错位
        # （历史 bug：跨表取 th 再按行取 td，导致 per-issuer 数值错列、大量假 0）
        table = max(tables, key=lambda t: len(t.css("tr")))
        rows = table.css("tr")
        if len(rows) < 2:
            return []

        def _cells(row) -> list[str]:
            out: list[str] = []
            for cell in row.css("th, td"):
                text = "".join(cell.css("*::text").getall()).strip()
                if not text:
                    text = "".join(cell.css("::text").getall()).strip()
                out.append(text)
            return out

        headers = _cells(rows[0])
        if not headers:
            return []

        # 提取数据行
        items: list[dict] = []
        for row in rows[1:]:
            cells = _cells(row)
            if len(cells) < 2:
                continue

            date_str = cells[0].strip()
            if not date_str or date_str.lower() in ("total", "sum", "average", "date"):
                continue

            # 每列对应一个发行商；跳过非发行商列（Date/Total/Sum）
            flows: dict[str, float] = {}
            for i, val in enumerate(cells[1:], 1):
                header = headers[i].strip() if i < len(headers) else f"col_{i}"
                if not header or header.lower() in ("date", "total", "sum", "average"):
                    continue
                num = self._to_float(val)
                if num is not None:
                    flows[header] = num

            if flows:
                items.append({"date": date_str, **flows})

        return items

    @staticmethod
    def _to_float(text: str) -> float | None:
        """farside 数值解析：'-' 视为 0；'(123.4)' 为负数（流出）；空/非数字返回 None。"""
        raw = str(text or "").strip().replace(",", "")
        if raw in ("", "-", "—", "n/a", "N/A"):
            return 0.0 if raw == "-" else None
        negative = raw.startswith("(") and raw.endswith(")")
        if negative:
            raw = raw[1:-1].strip()
        try:
            value = float(raw)
        except (ValueError, TypeError):
            return None
        return -abs(value) if negative else value

    def _build_records(self, items: list[dict], asset: str = "BTC") -> list[DataRecord]:
        if not items:
            return []

        # 取最近 N 天数据
        recent = items[-30:]
        ts = _now_iso()

        # 末尾行可能是尚未更新的全 0 行：取最近一条有实际流量的行
        latest = next(
            (
                item
                for item in reversed(recent)
                if any(
                    isinstance(v, (int, float)) and abs(v) > 1e-9
                    for k, v in item.items()
                    if k != "date"
                )
            ),
            recent[-1],
        )
        total_flow = sum(
            v for k, v in latest.items() if k != "date" and isinstance(v, (int, float))
        )

        # 构建 timeseries
        ts_list = []
        for item in recent:
            daily_total = sum(
                v for k, v in item.items() if k != "date" and isinstance(v, (int, float))
            )
            ts_list.append(
                {
                    "date": item["date"],
                    "total_flow": daily_total,
                    **{k: v for k, v in item.items() if k != "date"},
                }
            )

        sub_category = _SUB_CATEGORY_BY_ASSET.get(asset, f"etf_flow_{asset.lower()}")
        metrics: dict[str, float | str] = {
            "asset": asset,
            "date": latest["date"],
            "latest_total_flow": total_flow,
            "total_flow": total_flow,  # 54 series_catalog 期望的字段名
            "total_net_flow": total_flow,
            "record_count": len(recent),
            **{k: v for k, v in latest.items() if k != "date"},
        }
        if asset == "BTC":
            metrics["latest_total_flow_btc"] = total_flow

        rec = DataRecord(
            source="etf_flow",
            category="finance",
            sub_category=sub_category,
            timestamp=ts,
            metrics=metrics,
            events=[],
            timeseries=ts_list,
            raw={
                "source": "farside.co.uk",
                "asset": asset,
                "latest": latest,
            },
        )
        validate_record(rec)
        return [rec]
