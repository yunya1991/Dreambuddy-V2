"""命题级配对：新闻事件 ↔ 预测市场问题（SPEC-29 §17.9 N0）。

为什么需要这一层
----------------
主题级匹配（`topic` 关键词 → 资产桶）只能证明「这条新闻与这个市场同领域」，
无法构成「预期差」：预期差要求**同一命题**的事前共识与事后落地相减。

本模块把两侧文本都归一成结构化命题 ``Proposition``：

* 新闻侧：``美国8月季调后CPI月率0.4%`` / ``美联储9月降息50个基点`` /
  ``美国8月非农录得7.5万人``；
* 市场侧：``Fed decision in December: 50+ bps decrease`` /
  ``Will CPI be above 3.0% in September?``。

命题由 ``entity``（fed_rate/cpi/nfp）、``action``（cut/hike/hold/above/below/print）、
``value``（bps / % / 万人）、``period``（YYYY-MM）组成，配对按实体→期间→动作→数值
逐级打分，全部确定性规则，不调用模型、不发请求。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

__all__ = [
    "Proposition",
    "extract_news_propositions",
    "extract_market_proposition",
    "match_score",
    "period_from_month",
]

_MONTHS_EN = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
_MONTHS_ABBR = {name[:3]: num for name, num in _MONTHS_EN.items()}


@dataclass(frozen=True)
class Proposition:
    """一条可配对的命题。``period`` 为空表示文本未指明期间。"""

    entity: str
    action: str
    value: float
    period: str = ""
    kind: str = ""  # cpi: [core_]mom/[core_]yoy；fed: bps；nfp: wan
    raw: str = field(default="", compare=False)
    value_hi: float | None = field(default=None, compare=False)  # between 区间上沿

    def key(self) -> tuple:
        return (self.entity, self.action, round(self.value, 4), self.period, self.kind)


def period_from_month(month: int, *, year: int, reference: datetime | None = None) -> str:
    """把「只有月份」的文本归一到 YYYY-MM。

    市场侧用 ``close_time`` 的年份；新闻侧用发布时间，月份早于发布月 6 个月以上
    视为次年（例如 12 月发布「1月利率决议」通常指次年 1 月）。
    """
    if reference is not None:
        year = reference.year
        if month < reference.month - 6:
            year += 1
    return f"{year:04d}-{month:02d}"


def _cn_period(text: str, published: datetime | None) -> str:
    match = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", text)
    if match:
        return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}"
    match = re.search(r"(?<!\d)(\d{1,2})\s*月", text)
    if match:
        month = int(match.group(1))
        if 1 <= month <= 12:
            return period_from_month(month, year=0, reference=published)
    return ""


def _en_period(text: str, reference: datetime | None) -> str:
    lowered = text.lower()
    for name, month in {**_MONTHS_EN, **_MONTHS_ABBR}.items():
        if re.search(rf"\b{name}\b", lowered):
            year_match = re.search(rf"\b{name}\s+(20\d{{2}})\b", lowered) or re.search(
                r"\b(20\d{2})\b", lowered
            )
            if year_match:
                return f"{int(year_match.group(1)):04d}-{month:02d}"
            return period_from_month(month, year=0, reference=reference)
    return ""


def _number(text: str) -> float | None:
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    return float(match.group(1)) if match else None


def extract_news_propositions(
    title: str, *, published: datetime | None = None
) -> list[Proposition]:
    """从新闻标题抽取命题；抽取不到返回空列表（宁缺勿造）。"""
    text = str(title or "").strip()
    if not text:
        return []
    out: list[Proposition] = []

    # --- Fed 利率：降息/加息/维持不变 + 基点 ---
    fed = re.search(
        r"(降息|加息|维持利率不变|维持.{0,4}利率.{0,4}不变)(?:为)?\s*(\d+(?:\.\d+)?)\s*(?:个基点|基点|bp|bps)",
        text,
    )
    hold = re.search(r"维持.{0,6}利率.{0,6}不变", text)
    if fed or hold:
        period = _cn_period(text, published)
        if hold and not fed:
            out.append(Proposition("fed_rate", "hold", 0.0, period, "bps", text))
        else:
            action = "cut" if fed.group(1).startswith("降息") else "hike"
            out.append(Proposition("fed_rate", action, float(fed.group(2)), period, "bps", text))

    # --- CPI：月率/年率 + 数值%（区分核心 CPI，避免与市场 Core CPI 错配） ---
    cpi = re.search(
        r"(核心)?\s*CPI[^0-9]{0,12}?(月率|年率|同比|环比)[^0-9\-]{0,6}(-?\d+(?:\.\d+)?)\s*%",
        text,
        re.I,
    )
    if cpi:
        kind = ("core_" if cpi.group(1) else "") + (
            "mom" if cpi.group(2) in ("月率", "环比") else "yoy"
        )
        out.append(
            Proposition(
                "cpi",
                "print",
                float(cpi.group(3)),
                _cn_period(text, published),
                kind,
                text,
            )
        )

    # --- 非农：录得 X 万人 ---
    nfp = re.search(r"非农[^0-9]{0,16}?(\d+(?:\.\d+)?)\s*万", text)
    if nfp:
        out.append(
            Proposition(
                "nfp",
                "print",
                float(nfp.group(1)),
                _cn_period(text, published),
                "wan",
                text,
            )
        )
    return out


def extract_market_proposition(
    question: str, *, close_time: datetime | None = None
) -> list[Proposition]:
    """从市场问题抽取命题（英文为主）。"""
    text = str(question or "").strip()
    if not text:
        return []
    lowered = text.lower()
    out: list[Proposition] = []
    period = _en_period(text, close_time)

    # --- Fed：50+ bps decrease / 25 bps cut / no change ---
    fed = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*bps?\s+(decrease|increase|cut|hike)", lowered)
    if fed and ("fed" in lowered or "rate" in lowered or "fomc" in lowered):
        action = "cut" if fed.group(2) in ("decrease", "cut") else "hike"
        out.append(Proposition("fed_rate", action, float(fed.group(1)), period, "bps", text))
    elif re.search(r"\b(no change|unchanged|hold)\b", lowered) and (
        "fed" in lowered or "interest rate" in lowered
    ):
        out.append(Proposition("fed_rate", "hold", 0.0, period, "bps", text))

    # --- CPI：阶梯市场（"Core CPI MoM be 0.3%" / "or less"）或 above/below 阈值 ---
    if "cpi" in lowered:
        kind = ("core_" if "core cpi" in lowered else "") + (
            "yoy" if re.search(r"\byoy\b|year[- ]over[- ]year|annual", lowered) else "mom"
        )
        ladder = re.search(
            r"cpi[^0-9]{0,30}?be\s*(-?\d+(?:\.\d+)?)\s*%(?:\s*or\s*(lower|higher|less|more))?",
            lowered,
        )
        if ladder:
            suffix = ladder.group(2)
            action = {
                "lower": "below",
                "less": "below",
                "higher": "above",
                "more": "above",
            }.get(suffix, "exact")
            out.append(Proposition("cpi", action, float(ladder.group(1)), period, kind, text))
        else:
            threshold = re.search(
                r"cpi[^0-9]{0,40}?(above|below|over|under|exceed)\s*(\d+(?:\.\d+)?)\s*%", lowered
            )
            if threshold:
                action = "above" if threshold.group(1) in ("above", "over", "exceed") else "below"
                out.append(
                    Proposition("cpi", action, float(threshold.group(2)), period, kind, text)
                )

    # --- 就业：区间（between Xk and Yk / Xk-Yk）与单边阈值（less than / at least / more than） ---
    jobs_range = re.search(
        r"(?:add|gain)[^0-9]{0,20}?between\s*(\d+(?:\.\d+)?)k\s*and\s*(\d+(?:\.\d+)?)k", lowered
    ) or re.search(r"(?:add|gain)[^0-9]{0,20}?(\d+(?:\.\d+)?)k\s*[-–]\s*(\d+(?:\.\d+)?)k", lowered)
    jobs_one = re.search(
        r"(?:add|gain)[^0-9]{0,30}?(less than|more than|at least|above|below|over|under)\s*(\d+(?:\.\d+)?)k",
        lowered,
    )
    if jobs_range:
        out.append(
            Proposition(
                "nfp",
                "between",
                float(jobs_range.group(1)) / 10.0,
                period,
                "wan",
                text,
                float(jobs_range.group(2)) / 10.0,
            )
        )
    elif jobs_one:
        action = "below" if jobs_one.group(1) in ("less than", "below", "under") else "above"
        out.append(Proposition("nfp", action, float(jobs_one.group(2)) / 10.0, period, "wan", text))
    else:
        nfp = re.search(
            r"(nonfarm|payroll)[^0-9]{0,40}?(above|below|over|under)\s*(\d+(?:\.\d+)?)\s*(k|thousand)?",
            lowered,
        )
        if nfp:
            value = float(nfp.group(3))
            unit = nfp.group(4)
            action = "above" if nfp.group(2) in ("above", "over") else "below"
            out.append(
                Proposition("nfp", action, value / 10.0 if unit else value, period, "wan", text)
            )
    return out


def match_score(news: Proposition, market: Proposition) -> float:
    """命题配对得分：1.0 完全同命题；<0.8 不视为同命题。"""
    if news.entity != market.entity:
        return 0.0
    if news.period and market.period and news.period != market.period:
        return 0.0
    score = 1.0
    if not news.period or not market.period:
        score *= 0.6  # 期间缺失降权，不允许满分
    if news.kind and market.kind and news.kind != market.kind:
        score *= 0.3
    if news.action == market.action:
        if abs(news.value - market.value) < 1e-9:
            return score
        return score * 0.4  # 同方向不同数值，不是同一命题
    # print（实际值）与阶梯命题可通过数值比较构成预期差
    pair = {news.action, market.action}
    if "print" in pair and pair & {"above", "below", "exact", "between"}:
        condition = market if market.action != "print" else news
        actual = news.value if news.action == "print" else market.value
        if condition.action == "exact":
            tolerance = 0.05 if condition.entity == "cpi" else 1e-9
            consistent = abs(actual - condition.value) <= tolerance + 1e-9
        elif condition.action == "between":
            consistent = (
                condition.value_hi is not None and condition.value <= actual <= condition.value_hi
            )
        else:
            consistent = (
                actual >= condition.value
                if condition.action == "above"
                else actual <= condition.value
            )
        return score * (0.95 if consistent else 0.2)
    return 0.0


def utc_from_ms(ms: int | float | None) -> datetime | None:
    if not ms:
        return None
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc)
