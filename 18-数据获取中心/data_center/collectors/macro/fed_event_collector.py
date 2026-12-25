"""FedEventCollector — FOMC 决议 + FedWatch 概率采集。

数据源（纯爬虫，无需 API Key）：
  1. Investing.com Fed Rate Monitor → hike/cut/hold 概率（stealthy/http 模式）
  2. 美联储官网 FOMC 页面 → 决议结果

FAIL-OPEN：所有异常被捕获，失败时返回空列表。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record
from data_center.crawler.scrapling_engine import ScraplingEngine

logger = logging.getLogger(__name__)

# Investing.com Fed Rate Monitor 页面
_FEDWATCH_URL = "https://www.investing.com/central-banks/fed-rate-monitor"

# 美联储 FOMC 会议日历页
_FOMC_PAST_MEETINGS_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

_engine = ScraplingEngine()


def _parse_percent(text: str) -> float:
    """从字符串解析百分比，如 '85.3%' → 0.853。"""
    if not text:
        return 0.0
    text = text.strip().replace("—", "0").replace("-", "0")
    m = re.search(r"([\d.]+)", text)
    if m:
        return float(m.group(1)) / 100.0
    return 0.0


def _classify_probabilities(
    probabilities: dict, current_lower: float
) -> tuple[float, float, float]:
    """将 CME FedWatch 概率分布按 hike/cut/hold 分类。

    规则：rate_lower > current_lower 为 hike，< 为 cut，= 为 hold。
    probabilities 是百分比值，需 /100.0 转换为 [0,1]。

    Args:
        probabilities: {"3.75%-4.00%": 42.4, "4.00%-4.25%": 57.6} 百分比值
        current_lower: 当前目标利率区间下限，如 4.00

    Returns:
        (hike_prob, cut_prob, hold_prob) — [0,1] 区间，已 round 到 4 位小数
    """
    hike_prob = 0.0
    cut_prob = 0.0
    hold_prob = 0.0

    for rate_range, prob in probabilities.items():
        m = re.search(r"([\d.]+)", str(rate_range))
        if m:
            rate_lower = float(m.group(1))
            if rate_lower > current_lower:
                hike_prob += float(prob) / 100.0
            elif rate_lower < current_lower:
                cut_prob += float(prob) / 100.0
            else:
                hold_prob += float(prob) / 100.0

    return round(hike_prob, 4), round(cut_prob, 4), round(hold_prob, 4)


def _fetch_fedwatch_from_cme() -> dict:
    """从 CME FedWatch 官方数据采集下次会议概率。

    PyPI 包：cme-fedwatch 0.2.1
    接口：from cme_fedwatch import get_probabilities
    返回：{effr, current_target, target_source, trade_date,
           meetings:[{date, contract, probabilities:{...}}]}

    FAIL-OPEN：cme-fedwatch 未安装或调用失败时降级到 investing.com 爬虫
    （参考 SPEC-事件驱动策略P0盲区修复 §3.1.2）。
    """
    try:
        from cme_fedwatch import get_probabilities
    except ImportError:
        logger.warning("[FedWatch] cme-fedwatch 包未安装，降级到 investing.com 爬虫")
        return _fetch_fedwatch_from_investing()

    try:
        data = get_probabilities("next")
    except Exception as e:
        logger.warning("[FedWatch] cme-fedwatch 调用失败，FAIL-OPEN 降级: %s", e)
        return _fetch_fedwatch_from_investing()

    if not data or not data.get("meetings"):
        logger.warning("[FedWatch] cme-fedwatch 返回空或无 meetings")
        return {}

    next_meeting = data["meetings"][0]
    probabilities = next_meeting.get("probabilities", {})
    if not probabilities:
        logger.warning("[FedWatch] cme-fedwatch 无概率数据")
        return {}

    effr = float(data.get("effr", 4.00))
    current_target = data.get("current_target", "4.00-4.25")

    # 解析 current_target 区间下限
    m = re.search(r"([\d.]+)", str(current_target))
    current_lower = float(m.group(1)) if m else 4.00

    hike_prob, cut_prob, hold_prob = _classify_probabilities(probabilities, current_lower)

    prob_sum = hike_prob + cut_prob + hold_prob
    if prob_sum == 0:
        logger.warning("[FedWatch] cme-fedwatch 概率全为 0")
        return {}
    # 三概率是一组互斥事件，和必须≈1。半组缺失（只有部分档位）会写成 0 占位，
    # 污染 hold_prob 历史；宁可本次不写，等下次采集补齐。
    if abs(prob_sum - 1.0) > 0.02:
        logger.warning(
            "[FedWatch] 三概率和偏离 1（hike=%.4f cut=%.4f hold=%.4f sum=%.4f），本次不写",
            hike_prob,
            cut_prob,
            hold_prob,
            prob_sum,
        )
        return {}

    return {
        "hike_prob": hike_prob,
        "cut_prob": cut_prob,
        "hold_prob": hold_prob,
        "meeting_date": next_meeting.get("date", ""),
        "target_rate": next_meeting.get("contract", ""),
        "effr": effr,
        "current_target": current_target,
        "trade_date": data.get("trade_date", ""),
    }


def _get_current_fed_funds_rate() -> float:
    """从 DAL (19-数据访问层) 读取当前联邦基金利率，作为 hike/cut/hold 分类基准。

    读取失败时返回 0.0，调用方需自行兜底。
    """
    try:
        import sqlite3
        from pathlib import Path

        _repo = Path(__file__).resolve().parents[4]
        _dal = str(_repo / "19-数据访问层" / "data" / "dreambuddy_core.db")
        conn = sqlite3.connect(_dal)
        row = conn.execute(
            "SELECT metric_value FROM mm_metrics "
            "WHERE sub_category='FEDFUNDS' AND metric_name='value' "
            "ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        conn.close()
        if row and row[0]:
            return float(row[0])
    except Exception as e:
        logger.warning("[FedWatch] 从 DAL 读取 FEDFUNDS 失败: %s", e)
    return 0.0


def _fetch_fedwatch_from_investing() -> dict:
    """从 Investing.com Fed Rate Monitor 爬取下次会议概率。

    页面结构：多个表格，每个代表一次 FOMC 会议
    表格行：Target Rate | Current Probability% | Previous Day% | Previous Week%

    降级路径：cme-fedwatch 包未安装或调用失败时使用。
    """
    # 优先用 http 模式（curl_cffi TLS 指纹），降级到 static
    html = _engine.fetch_html(_FEDWATCH_URL, mode="http", timeout=30)
    if not html:
        logger.warning("[FedWatch] Investing.com 页面返回空")
        return {}

    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        tables = soup.find_all("table")

        if not tables:
            logger.warning("[FedWatch] Investing.com 页面无表格")
            return {}

        # 第一个表格 = 最近一次 FOMC 会议
        first_table = tables[0]
        rows = first_table.find_all("tr")

        meeting_date = ""
        target_rate = ""

        # 尝试提取会议日期
        text = soup.get_text()
        date_match = re.search(r"(\w{3} \d{1,2},? \d{4})", text)
        if date_match:
            meeting_date = date_match.group(1)

        # 解析利率区间与概率
        rate_ranges = []
        for row in rows[1:]:  # 跳过表头
            cells = row.find_all("td")
            if len(cells) >= 2:
                rate_range = cells[0].get_text(strip=True)
                prob_str = cells[1].get_text(strip=True)
                prob = _parse_percent(prob_str)
                rate_ranges.append((rate_range, prob))

        if not rate_ranges:
            logger.warning("[FedWatch] 未解析到利率区间数据")
            return {}

        # 从 DAL 动态获取当前联邦基金利率下限，避免硬编码导致分类错位
        # （历史 bug：硬编码 4.00 时，3.75-4.00 区间被误判为 cut，4.00-4.25 被误判为 hold）
        current_lower = _get_current_fed_funds_rate()
        if current_lower <= 0.0:
            logger.warning("[FedWatch] DAL 无 FEDFUNDS 数据，无法分类，返回空")
            return {}

        # 复用与 cme-fedwatch 一致的分类逻辑：
        #   rate_lower > current_lower → hike
        #   rate_lower < current_lower → cut
        #   rate_lower == current_lower → hold
        probabilities = {}
        for rate_range, prob in rate_ranges:
            probabilities[rate_range] = prob * 100.0  # _classify_probabilities 期望百分比值

        hike_prob, cut_prob, hold_prob = _classify_probabilities(probabilities, current_lower)

        if hike_prob == 0 and cut_prob == 0 and hold_prob == 0:
            logger.warning("[FedWatch] 概率全为 0")
            return {}

        # target_rate 取概率最高的区间
        if rate_ranges:
            target_rate = max(rate_ranges, key=lambda x: x[1])[0]

        return {
            "hike_prob": round(hike_prob, 4),
            "cut_prob": round(cut_prob, 4),
            "hold_prob": round(hold_prob, 4),
            "meeting_date": meeting_date,
            "target_rate": target_rate,
        }

    except Exception as e:
        logger.warning("[FedWatch] Investing.com HTML 解析失败: %s", e)
        return {}


def _fetch_fomc_decision() -> dict:
    """从美联储官网爬取最近 FOMC 决议。

    步骤：
      1. 从日历页找到最近的声明链接
      2. 抓取声明页，解析利率变化
    """
    # Step 1: 从日历页找到最近的声明 URL
    calendar_html = _engine.fetch_html(_FOMC_PAST_MEETINGS_URL, mode="http", timeout=30)
    if not calendar_html:
        logger.warning("[FOMC] 日历页返回空")
        return {}

    statement_url = ""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(calendar_html, "html.parser")
        # 查找所有指向声明的链接，按日期排序取最新
        all_links = []
        for a in soup.find_all("a", href=True):
            href = a.get("href", "")
            if "pressreleases/monetary" in href and href.endswith("a.htm"):
                # 从 URL 提取日期：monetaryYYYYMMDDa.htm
                date_match = re.search(r"monetary(\d{4})(\d{2})(\d{2})a\.htm", href)
                if date_match:
                    date_str = f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"
                    all_links.append((date_str, href))
        # 按日期降序排序，取最新
        all_links.sort(key=lambda x: x[0], reverse=True)
        if all_links:
            href = all_links[0][1]
            if href.startswith("/"):
                href = "https://www.federalreserve.gov" + href
            statement_url = href
    except Exception:
        pass

    if not statement_url:
        logger.warning("[FOMC] 未在日历页找到声明链接")
        return {}

    # Step 2: 抓取声明页
    html = _engine.fetch_html(statement_url, mode="http", timeout=30)
    if not html or len(html) < 5000:
        logger.warning("[FOMC] 声明页返回空: %s", statement_url)
        return {}

    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text(separator=" ", strip=True)

        # 解析决议关键词
        text_lower = text.lower()
        if any(kw in text_lower for kw in ("increase", "raise", "hike")):
            decision = "hike"
            rate_change = 0.25
        elif any(kw in text_lower for kw in ("decrease", "cut", "lower")):
            decision = "cut"
            rate_change = -0.25
        elif any(kw in text_lower for kw in ("maintain", "unchanged", "keep")):
            decision = "hold"
            rate_change = 0.0
        else:
            logger.warning("[FOMC] 声明页未找到决议关键词")
            return {}

        # 提取利率区间
        rate_match = re.search(
            r"(\d+(?:\.\d+)?)\s*(?:to|[-–])\s*(\d+(?:\.\d+)?)\s*(?:percent|%)", text
        )
        new_rate_range = rate_match.group(0) if rate_match else ""
        if rate_match:
            low = float(rate_match.group(1))
            high = float(rate_match.group(2))
            # 推断 rate_change：与已知当前利率比较
            current_low = 4.00  # 从 FRED FEDFUNDS 推断
            if decision == "hike" and low > current_low:
                rate_change = round(high - low, 2)
            elif decision == "cut" and low < current_low:
                rate_change = -round(high - low, 2)

        # 提取会议日期
        date_match = re.search(
            r"((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4})|(\d{4}-\d{2}-\d{2})",
            text,
        )
        meeting_date = date_match.group(0) if date_match else ""

        # 提取投票结果
        vote_match = re.search(r"(\d+)[-–](\d+)\s*vote", text, re.IGNORECASE)
        votes = f"{vote_match.group(1)}-{vote_match.group(2)}" if vote_match else "unknown"

        # 提取点阵图信息（如果有）
        dot_match = re.search(r"median.*?(\d+(?:\.\d+)?)\s*(?:percent|%)", text, re.IGNORECASE)
        dot_plot_median = float(dot_match.group(1)) if dot_match else 0.0

        return {
            "decision": decision,
            "rate_change": rate_change,
            "new_rate_range": new_rate_range,
            "dot_plot_median": dot_plot_median,
            "votes": votes,
            "meeting_date": meeting_date,
        }
    except Exception as e:
        logger.warning("[FOMC] 声明页解析失败: %s", e)
        return {}


class FedEventCollector(BaseCollector):
    """FOMC 事件 + FedWatch 概率采集器（纯爬虫）。"""

    source = "cme"
    category = "macro"

    def is_available(self) -> bool:
        """不需要 API Key，默认可用。"""
        return True

    def fetch(self, params: dict) -> list[DataRecord]:
        """按 params["type"] 采集不同数据。

        Args:
            params: {"type": "fedwatch" | "fomc_decision" | "fomc_calendar"}

        Returns:
            DataRecord 列表，失败时返回空列表（FAIL-OPEN）。
        """
        event_type = params.get("type")

        if event_type == "fedwatch":
            return self._fetch_fedwatch()
        elif event_type == "fomc_decision":
            return self._fetch_fomc_decision_record()
        elif event_type == "fomc_calendar":
            return self._fetch_fomc_calendar_records()
        else:
            return []

    def _fetch_fedwatch(self) -> list[DataRecord]:
        try:
            data = _fetch_fedwatch_from_cme()
        except Exception as e:
            logger.warning("FedWatch 采集失败，FAIL-OPEN: %s", e)
            return []
        if not data:
            return []

        rec = DataRecord(
            source="cme",
            category="macro",
            sub_category="fedwatch",
            timestamp=datetime.now(timezone.utc).astimezone().isoformat(),
            metrics={
                "hike_prob": data["hike_prob"],
                "cut_prob": data["cut_prob"],
                "hold_prob": data["hold_prob"],
                "meeting_date": data["meeting_date"],
                "target_rate": data["target_rate"],
                # P0 盲区修复新增字段（SPEC §3.1.2）：
                # effr 替代 EventDrivenStrategy._score_real_rate() 中
                #   BASE_RATE_MIDPOINT=3.625 硬编码（event_driven_strategy.py:253）
                # current_target/trade_date 供事件层 _assess_forward_guidance 引用
                # 降级路径（investing.com 爬虫）不返回这三个字段，用 0.0/"" 兜底
                # 契约校验禁止 None，下游用 .get(key, default) 识别降级值
                "effr": data.get("effr") or 0.0,
                "current_target": data.get("current_target") or "",
                "trade_date": data.get("trade_date") or "",
            },
            events=[],
            timeseries=[],
            raw=data,
        )
        validate_record(rec)
        return [rec]

    def _fetch_fomc_decision_record(self) -> list[DataRecord]:
        try:
            data = _fetch_fomc_decision()
        except Exception as e:
            logger.warning("FOMC 决议采集失败，FAIL-OPEN: %s", e)
            return []
        if not data:
            return []

        rec = DataRecord(
            source="cme",
            category="macro",
            sub_category="fomc_decision",
            timestamp=datetime.now(timezone.utc).astimezone().isoformat(),
            metrics={
                "decision": data["decision"],
                "rate_change": data["rate_change"],
                "new_rate_range": data["new_rate_range"],
                "dot_plot_median": data["dot_plot_median"],
                "votes": data["votes"],
                "meeting_date": data["meeting_date"],
            },
            events=[],
            timeseries=[],
            raw=data,
        )
        validate_record(rec)
        return [rec]

    def _fetch_fomc_calendar_records(self) -> list[DataRecord]:
        """采集 FOMC 会议日历（未来+历史决议日期）.

        从美联储官网 fomccalendars.htm 解析 2021-2027 年所有 FOMC 会议决议日.
        每个会议日期作为一条 DataRecord 写入 19-DAL mm_metrics.

        数据契约:
          source=cme, sub_category=fomc_calendar, metric_name=meeting_date
          value=timestamp（float, 决议日 19:00 UTC 的 Unix 时间戳）
          metrics.meeting_date = 'YYYY-MM-DD' 字符串

        FAIL-OPEN: 爬取失败返回空列表.
        """
        try:
            meetings = _fetch_fomc_calendar()
        except Exception as e:
            logger.warning("FOMC 日历采集失败，FAIL-OPEN: %s", e)
            return []
        if not meetings:
            return []

        records = []
        for dt in meetings:
            ts = dt.timestamp()
            date_str = dt.strftime("%Y-%m-%d")
            # DataRecord.timestamp 设为决议日（不是采集时间），
            # 这样 20-dal_sink 的 upsert_metric 会用决议日作为 ts 主键，
            # 每个会议日期独立存储，不会互相覆盖。
            rec = DataRecord(
                source="cme",
                category="macro",
                sub_category="fomc_calendar",
                timestamp=dt.astimezone().isoformat(),
                metrics={
                    "timestamp": ts,
                    # macro stable_id = sub_category:metrics['date']（storage/cache.py），
                    # 缺 date 会让所有会议共享同一 dedupe_key 被质量门禁误判重复。
                    "date": date_str,
                    "meeting_date": date_str,
                },
                events=[],
                timeseries=[],
                raw={"meeting_date": date_str, "timestamp": ts},
            )
            validate_record(rec)
            records.append(rec)
        return records


# ----------------------------------------------------------------------
# FOMC 会议日历解析（美联储官网 fomccalendars.htm）
# ----------------------------------------------------------------------

_MONTH_MAP = {
    "January": 1,
    "February": 2,
    "March": 3,
    "April": 4,
    "May": 5,
    "June": 6,
    "July": 7,
    "August": 8,
    "September": 9,
    "October": 10,
    "November": 11,
    "December": 12,
}


def _fetch_fomc_calendar() -> list[datetime]:
    """从美联储官网解析 FOMC 会议决议日期列表.

    页面结构:
      <h4>{year} FOMC Meetings</h4>
      <div class="fomc-meeting">
        <div class="fomc-meeting__month"><strong>January</strong></div>
        <div class="fomc-meeting__date">27-28</div>
        ...
      </div>

    决议日 = 会议第二天（结束日），通常 19:00 UTC 发布声明.

    Returns:
        决议日期列表 (datetime, tzinfo=UTC)，按时间排序
    """
    html = _engine.fetch_html(_FOMC_PAST_MEETINGS_URL, mode="http", timeout=30)
    if not html:
        logger.warning("[FOMC Calendar] 日历页返回空")
        return []

    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        meetings: list[datetime] = []

        for h4 in soup.find_all("h4"):
            txt = h4.get_text(strip=True)
            m = re.search(r"(\d{4})\s+FOMC", txt)
            if not m:
                continue
            year = int(m.group(1))

            for div in h4.find_all_next("div", class_=re.compile(r"fomc-meeting")):
                prev_h4 = div.find_previous("h4")
                if prev_h4 != h4:
                    break
                month_el = div.find(class_=re.compile(r"fomc-meeting__month"))
                date_el = div.find(class_=re.compile(r"fomc-meeting__date"))
                if not month_el or not date_el:
                    continue
                month_name = month_el.get_text(strip=True)
                date_txt = date_el.get_text(strip=True)
                dm = re.search(r"(\d{1,2})[-–](\d{1,2})", date_txt)
                if not dm:
                    continue
                day2 = int(dm.group(2))
                month_num = _MONTH_MAP.get(month_name)
                if month_num:
                    dt = datetime(year, month_num, day2, 19, 0, tzinfo=timezone.utc)
                    meetings.append(dt)

        meetings.sort()
        return meetings
    except Exception as e:
        logger.warning("[FOMC Calendar] HTML 解析失败: %s", e)
        return []
