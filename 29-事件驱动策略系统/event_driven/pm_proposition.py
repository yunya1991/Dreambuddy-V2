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
    视为次年（例如 12 月发布「1月利率决议」通常指次年 1 月），晚于发布月
    6 个月以上视为上年（例如 1 月发布「12月非农」通常指上年 12 月）。
    """
    if reference is not None:
        year = reference.year
        if month < reference.month - 6:
            year += 1
        elif month > reference.month + 6:
            year -= 1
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


def _may_is_month(text: str, start: int) -> bool:
    """区分月份 ``May`` 与情态动词 ``may``：前者常跟年份/会议，或前接 ``in``。"""
    before = text[max(0, start - 6) : start].rstrip()
    after = text[start + 3 : start + 20]
    return before.endswith("in") or bool(
        re.match(r"\s*(20\d{2}|\d{1,2}|meeting|fomc|decision)", after)
    )


def _year_near(text: str, position: int, max_distance: int = 30) -> int | None:
    """取离月份提及最近的年份；过远（跨句）则不采用，交给 reference 推断。"""
    best: tuple[int, int] | None = None
    for match in re.finditer(r"\b(20\d{2})\b", text):
        distance = abs(match.start() - position)
        if best is None or distance < best[0]:
            best = (distance, int(match.group(1)))
    if best is not None and best[0] <= max_distance:
        return best[1]
    return None


def _en_period(text: str, reference: datetime | None) -> str:
    """按文本出现顺序取第一个月份；完整月份名优先于三字母缩写。"""
    lowered = text.lower()
    candidates: list[tuple[int, int, str]] = []
    for name, month in _MONTHS_EN.items():
        for match in re.finditer(rf"\b{name}\b", lowered):
            candidates.append((match.start(), month, name))
    if not candidates:
        for abbr, month in _MONTHS_ABBR.items():
            for match in re.finditer(rf"\b{abbr}\b", lowered):
                candidates.append((match.start(), month, abbr))
    candidates.sort()
    for start, month, token in candidates:
        if token == "may" and not _may_is_month(lowered, start):
            continue
        year = _year_near(lowered, start)
        if year is not None:
            return f"{year:04d}-{month:02d}"
        return period_from_month(month, year=0, reference=reference)
    return ""


def _cpi_kind(*, core: bool, unit: str | None, value: float) -> str:
    """CPI 类型：显式单位优先；无单位时按月率/年率的数值量级推断。

    美国 CPI 月率极少超过 1%，而年率通常在 2%–9%，故 ``|value| >= 1`` 视为年率。
    市场侧 "Will CPI be above 3.0%?" 未写 YoY，按惯例也是年率。
    """
    prefix = "core_" if core else ""
    if unit in ("月率", "环比", "mom", "month-over-month", "monthly"):
        return prefix + "mom"
    if unit in ("年率", "同比", "yoy", "year-over-year", "annual", "12-month"):
        return prefix + "yoy"
    return prefix + ("yoy" if abs(value) >= 1.0 else "mom")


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

    # --- Fed 利率：仅实际决议；排除「概率/预计/观察」等预期类表述 ---
    fed = re.search(
        r"(降息|加息|维持利率不变|维持.{0,4}利率.{0,4}不变)(?:为)?\s*(\d+(?:\.\d+)?)\s*(?:个基点|基点|bp|bps)",
        text,
    )
    hold = re.search(r"维持.{0,6}利率.{0,6}不变", text)
    forecast = re.search(
        r"概率|预计|预期|预测|观察|押注|累计购入|购入|赔率|解释|为何|前瞻|"
        r"将(?:维持|降息|加息|利率)",
        text,
    )
    if (fed or hold) and re.search(r"联储|FOMC", text, re.I) and not forecast:
        period = _cn_period(text, published)
        if hold and not fed:
            out.append(Proposition("fed_rate", "hold", 0.0, period, "bps", text))
        else:
            action = "cut" if fed.group(1).startswith("降息") else "hike"
            out.append(Proposition("fed_rate", action, float(fed.group(2)), period, "bps", text))

    # --- CPI：一条标题常同时含月率与年率（甚至核心与总项），需全部抽取 ---
    cpi_pattern = re.compile(
        r"(核心)?\s*CPI[^0-9]{0,12}?(月率|年率|同比|环比)[^0-9\-]{0,6}(-?\d+(?:\.\d+)?)\s*%",
        re.I,
    )
    cpi_period = _cn_period(text, published)
    seen: set[tuple[str, float]] = set()
    for match in cpi_pattern.finditer(text):
        value = float(match.group(3))
        kind = _cpi_kind(core=bool(match.group(1)), unit=match.group(2), value=value)
        key = (kind, round(value, 4))
        if key in seen:
            continue
        seen.add(key)
        out.append(Proposition("cpi", "print", value, cpi_period, kind, text))
    if not seen and "概率" not in text:
        loose = re.search(
            r"(?:美国|季调)[^。；]{0,20}?(核心)?\s*CPI[^0-9]{0,8}?(-?\d+(?:\.\d+)?)\s*%",
            text,
            re.I,
        )
        if loose:
            value = float(loose.group(2))
            kind = _cpi_kind(core=bool(loose.group(1)), unit=None, value=value)
            out.append(Proposition("cpi", "print", value, cpi_period, kind, text))

    # --- 非农：仅实际值；排除修正值、前值与前瞻/预期；保留负增长 ---
    nfp = re.search(r"非农([^0-9]{0,16}?)(-?\d+(?:\.\d+)?)\s*万", text)
    if nfp and not re.search(r"上修|下修|修正|修订|合计|前瞻|预期|预计|预测|前值|逾", nfp.group(1)):
        out.append(
            Proposition(
                "nfp",
                "print",
                float(nfp.group(2)),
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

    # --- Fed：50+ bps decrease / 25 bps cut / cuts rates by 75 basis points / no change ---
    fed_value: float | None = None
    fed_action = ""
    match_a = re.search(
        r"(\d+(?:\.\d+)?)\s*\+?\s*(?:bps?|basis points?)\s+(decrease|increase|cut|hike)", lowered
    )
    match_b = re.search(
        r"\b(cuts?|hikes?|raise[sd]?|lower(?:s|ed)?)\s+(?:the\s+)?(?:interest\s+)?rates?"
        r"[^0-9]{0,12}?(\d+(?:\.\d+)?)\s*(?:bps?|basis points?)",
        lowered,
    )
    # Poly 常见句式："Will the Fed decrease interest rates by 50+ bps ...?"
    # 动词在 rates 前、数值在 rates by 之后，需单独匹配（decrease/increase 不在 match_b 动词表内）。
    match_c = re.search(
        r"\b(decrease|increase|lower|raise[sd]?)\s+(?:the\s+)?(?:interest\s+)?rates?"
        r"\s+by\s+(\d+(?:\.\d+)?)\s*\+?\s*(?:bps?|basis points?)",
        lowered,
    )
    if match_a:
        fed_value = float(match_a.group(1))
        fed_action = "cut" if match_a.group(2) in ("decrease", "cut") else "hike"
    elif match_c:
        fed_value = float(match_c.group(2))
        fed_action = "cut" if match_c.group(1).startswith(("decrease", "lower")) else "hike"
    elif match_b:
        fed_value = float(match_b.group(2))
        fed_action = "cut" if match_b.group(1).startswith(("cut", "lower")) else "hike"
    non_fed = re.search(
        r"ecb|european central bank|bank of england|\bboe\b|bank of japan|\bboj\b|"
        r"bank of canada|\bboc\b|bank of israel|bank of mexico|bank of colombia|"
        r"reserve bank of australia|\brba\b|bank of korea|\brbi\b|swiss national bank|\bsnb\b|"
        r"people'?s bank",
        lowered,
    )
    fed_context = bool(re.search(r"\bfed\b|fomc|federal reserve", lowered)) and not non_fed
    meta_market = bool(re.search(r"derivative|dissents?|\bflips?\b|favored", lowered))
    if fed_value is not None and fed_context and not meta_market:
        out.append(Proposition("fed_rate", fed_action, fed_value, period, "bps", text))
    elif re.search(r"\b(no change|unchanged|hold)\b", lowered) and fed_context and not meta_market:
        out.append(Proposition("fed_rate", "hold", 0.0, period, "bps", text))

    # --- CPI：阶梯市场（"Core CPI MoM be 0.3%" / "or less"）或 above/below 阈值 ---
    if "cpi" in lowered:
        core = "core cpi" in lowered or "cpi core" in lowered
        unit = None
        if re.search(r"\bmom\b|month[- ]over[- ]month|monthly", lowered):
            unit = "mom"
        elif re.search(r"\byoy\b|year[- ]over[- ]year|annual|12[- ]month", lowered):
            unit = "yoy"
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
            value = float(ladder.group(1))
            kind = _cpi_kind(core=core, unit=unit, value=value)
            out.append(Proposition("cpi", action, value, period, kind, text))
        else:
            threshold = re.search(
                r"cpi[^0-9]{0,40}?(above|below|over|under|exceed)\s*(\d+(?:\.\d+)?)\s*%", lowered
            )
            if threshold:
                action = "above" if threshold.group(1) in ("above", "over", "exceed") else "below"
                value = float(threshold.group(2))
                kind = _cpi_kind(core=core, unit=unit, value=value)
                out.append(Proposition("cpi", action, value, period, kind, text))
            else:
                # Kalshi KXCPI："Will CPI rise more than X% in October 2026?"（月率）。
                # 仅在常规阶梯/阈值句式未命中时启用，避免重复命题。
                rise = re.search(
                    r"cpi[^0-9]{0,30}?rise\s+more\s+than\s*(-?\d+(?:\.\d+)?)\s*%", lowered
                )
                if rise:
                    value = float(rise.group(1))
                    out.append(
                        Proposition(
                            "cpi",
                            "above",
                            value,
                            period,
                            _cpi_kind(core=core, unit="mom", value=value),
                            text,
                        )
                    )

    # --- 失业率（Kalshi KXU3 / Poly "Unemployment Rate"）：above/below 阈值 ---
    u3 = re.search(
        r"unemployment rate[^%]{0,40}?(above|below|over|under|exceed|more than|less than)"
        r"\s*(\d+(?:\.\d+)?)\s*%",
        lowered,
    )
    if u3:
        action = "above" if u3.group(1) in ("above", "over", "exceed", "more than") else "below"
        out.append(Proposition("u3", action, float(u3.group(2)), period, "rate", text))
    else:
        # Poly 主流句式："Will the November unemployment rate be 4.3% or more?"
        # / "Will US unemployment be 4.1% or lower in December 2024?"
        # / "be less than or equal to 4.0%"。与 Kalshi above/below 阈值同义配对。
        u3_be = re.search(
            r"unemployment(?:\s+rate)?[^%]{0,40}?be\s*(?:less than or equal to\s*)?"
            r"(\d+(?:\.\d+)?)\s*%(?:\s*or\s*(less|lower|more|higher))?",
            lowered,
        )
        if u3_be:
            suffix = u3_be.group(2)
            if "less than or equal to" in lowered:
                action = "below"
            else:
                action = {
                    "less": "below",
                    "lower": "below",
                    "more": "above",
                    "higher": "above",
                }.get(suffix, "exact")
            out.append(Proposition("u3", action, float(u3_be.group(1)), period, "rate", text))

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
    # print（实际值）与阶梯命题可配对；实际值使市场解析为 YES 或 NO 不影响同命题判定。
    # 若只保留数值一致的对，会系统性丢掉 NO 样本，后续预期差将产生选择偏差。
    pair = {news.action, market.action}
    if "print" in pair and pair & {"above", "below", "exact", "between"}:
        condition = market if market.action != "print" else news
        if condition.action == "between" and (
            condition.value_hi is None or condition.value > condition.value_hi
        ):
            return 0.0
        return score * 0.95
    return 0.0


def utc_from_ms(ms: int | float | None) -> datetime | None:
    if not ms:
        return None
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc)
