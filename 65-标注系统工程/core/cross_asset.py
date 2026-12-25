"""65 · 跨资产校验数据层：把「一条信息+推理是否有用」从单资产扩到资产篮子。

为什么需要（方法论，硬约束）：
- 宏观事件（非农/FOMC/CPI）的影响首先落在**利率、美元、股指、黄金**上，crypto 24h
  常常被自身叙事淹没；只用 `forward_return_24h` 单资产裁决，会把「推理正确但 crypto
  没跟上」误判成「推理无用」。
- 因此方向裁决要在**资产篮子**上做：风险资产复合（risk_on）与避险资产复合分开看，
  并且**两个窗口都成立**才算信号（防挑窗口）。

窗口口径（日线近似，事件池只保留到日期，无精确发布时间）：
- ``T0`` = 事件日收盘 / 前一交易日收盘（事件在盘前或盘中发布时，当日收盘已反映）；
- ``T1`` = 次一交易日收盘 / 事件日收盘（事件在盘后发布时，次日才反映）；
- 事件日为非交易日时，取「≤ 事件日的最后一个交易日」作为锚点。
- 两个窗口都成立才判「有信号」，单窗口成立一律降级为「存疑」。

数据来源：yfinance 日线（auto_adjust），缓存为 CSV，一次拉取可复算。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

#: 资产篮子与宏观语义。顺序即报告顺序。
BASKET: dict[str, str] = {
    "SPY": "美股大盘",
    "QQQ": "美股成长(利率敏感)",
    "IWM": "美股小盘(风险偏好)",
    "HYG": "高收益债(信用)",
    "TLT": "长久期美债(久期)",
    "GLD": "黄金(实际利率/避险)",
    "UUP": "美元指数",
    "USO": "原油",
    "BTC-USD": "比特币",
    "ETH-USD": "以太坊",
}

#: 风险资产复合：用等权均值降噪，避免单资产 beta 主导结论。
RISK_ON: tuple[str, ...] = ("SPY", "QQQ", "IWM", "HYG", "BTC-USD", "ETH-USD")
#: 避险资产复合（黄金 + 久期）。
SAFE_HAVEN: tuple[str, ...] = ("TLT", "GLD")

#: 方向符号映射：**不能对全篮子用同一个符号**。
#: ``+1`` = 与「事件对 crypto 的预期方向」同向；``-1`` = 反向；``0`` = 不纳入方向检验。
#: 机制依据：
#: - SPY/QQQ/IWM/HYG：风险偏好同向；
#: - TLT/GLD：走实际利率通道，利率上行 → 价格下行，与风险资产**同向**（不是避险反向）；
#: - UUP：利率平价——紧缩/利率上行 → 美元走强，与风险资产**反向**；
#: - USO：供需主导，不存在稳定符号，只做观测不计分；
#: - BTC/ETH：受检对象本身。
SIGN_MAP: dict[str, int] = {
    "SPY": 1,
    "QQQ": 1,
    "IWM": 1,
    "HYG": 1,
    "TLT": 1,
    "GLD": 1,
    "UUP": -1,
    "USO": 0,
    "BTC-USD": 1,
    "ETH-USD": 1,
}

#: 宏观复合：剔除加密后的「利率 + 美元 + 黄金 + 股指」，用于回答
#: 「宏观事件的信息与推理在宏观资产上是否成立」。
MACRO: tuple[str, ...] = ("SPY", "TLT", "GLD", "UUP")

#: 日历基准：**排除 24h 加密**。用并集日历会把加密的周末算成「前一交易日」，
#: 于是股票/债券/黄金全部缺失、复合只剩加密两天的跳动（实测某事件 risk_on=+7.4%），
#: 既污染命中率也违反「缺失不插值」。
CALENDAR_SYMBOLS: tuple[str, ...] = tuple(
    symbol for symbol in BASKET if symbol not in {"BTC-USD", "ETH-USD"}
)

#: 复合的最少有效成员数：不够宁可不给值（不拿 2 个成员冒充「风险复合」）。
MIN_MEMBERS: dict[str, int] = {"risk_on": 4, "macro": 3}


def composite_checked(
    returns: dict[str, float | None],
    members: tuple[str, ...],
    minimum: int,
    use_sign: bool = False,
) -> float | None:
    """带最少成员约束的复合：成员不足返回 ``None``（禁止降级成少数成员均值）。"""
    present = [
        symbol
        for symbol in members
        if returns.get(symbol) is not None and SIGN_MAP.get(symbol, 1) != 0
    ]
    if len(present) < minimum:
        return None
    return signed(returns, members) if use_sign else composite(returns, members)


def signed(returns: dict[str, float | None], members: tuple[str, ...]) -> float | None:
    """按 ``SIGN_MAP`` 归一后的等权复合（负向成员先取反），缺失成员不参与。"""
    values = []
    for symbol in members:
        value = returns.get(symbol)
        sign = SIGN_MAP.get(symbol, 1)
        if value is None or sign == 0:
            continue
        values.append(sign * float(value))
    return sum(values) / len(values) if values else None


WINDOWS: tuple[str, ...] = ("T0", "T1")


def session_window(ts: str) -> str:
    """按事件真实发布时间选主窗口（美东时间）。

    宏观数据 8:30 ET、FOMC 14:00 ET 都在盘中/盘前，影响落在**当日收盘**（T0）；
    盘后（≥16:00 ET）发布才看次日（T1）。不按时间选窗口 = 自己制造噪声。
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    try:
        moment = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return "T0"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    eastern = moment.astimezone(ZoneInfo("America/New_York"))
    return "T0" if eastern.hour < 16 else "T1"


def unconditional_baseline(
    prices: dict[str, dict[str, float]], start: str, end: str
) -> dict[str, float]:
    """资产无条件上涨日占比，作为「全猜 positive」基线；复合基线按成员均值算。

    不给每个资产配自己的基线，就会把「美股本来就在涨」误当成信号。
    """
    dates = sorted(
        {
            date
            for symbol in CALENDAR_SYMBOLS
            for date in (prices.get(symbol) or {})
            if start <= date <= end
        }
    )
    up_ratio: dict[str, float] = {}
    for symbol in BASKET:
        series = prices.get(symbol) or {}
        ups = total = 0
        for previous, current in zip(dates, dates[1:], strict=False):
            first, second = series.get(previous), series.get(current)
            if first is None or second is None or first <= 0:
                continue
            total += 1
            ups += int(second > first)
        up_ratio[symbol] = ups / total if total else 0.0

    # 复合基线必须与复合收益同口径：先按日算复合收益，再数上涨天数占比。
    # 直接平均成员上涨率会算错（类似于「基线用 fr>0、准确率用阈值三分」那个坑）。
    composite_ups: list[float] = []
    macro_ups: list[float] = []
    for previous, current in zip(dates, dates[1:], strict=False):
        members = []
        day_returns: dict[str, float] = {}
        for symbol in BASKET:
            series = prices.get(symbol) or {}
            first, second = series.get(previous), series.get(current)
            if first is None or second is None or first <= 0:
                continue
            value = second / first - 1
            day_returns[symbol] = value
            if symbol in RISK_ON:
                members.append(value)
        if len(members) >= MIN_MEMBERS["risk_on"]:
            composite_ups.append(sum(members) / len(members))
        macro_members = [
            symbol
            for symbol in MACRO
            if day_returns.get(symbol) is not None and SIGN_MAP.get(symbol, 1) != 0
        ]
        macro = signed(day_returns, MACRO) if len(macro_members) >= MIN_MEMBERS["macro"] else None
        if macro is not None:
            macro_ups.append(macro)
    up_ratio["risk_on"] = (
        sum(1 for value in composite_ups if value > 0) / len(composite_ups)
        if composite_ups
        else 0.0
    )
    up_ratio["macro"] = (
        sum(1 for value in macro_ups if value > 0) / len(macro_ups) if macro_ups else 0.0
    )
    return up_ratio


def fetch_basket_csv(out: str | Path, start: str, end: str) -> dict[str, int]:
    """拉取资产篮子日线收盘，写长表 CSV（date,symbol,close）。返回各标的行数。"""
    import yfinance as yf  # 延迟导入：无网络/无依赖时不拖垮 import

    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    rows: list[tuple[str, str, float]] = []
    for symbol in BASKET:
        frame = yf.download(
            symbol, start=start, end=end, interval="1d", progress=False, auto_adjust=True
        )
        if frame is None or frame.empty:
            counts[symbol] = 0
            continue
        close = frame["Close"]
        if hasattr(close, "columns"):  # 多级列兜底
            close = close.iloc[:, 0]
        count = 0
        for index, value in close.items():
            if value != value:  # NaN
                continue
            rows.append((str(index.date()), symbol, float(value)))
            count += 1
        counts[symbol] = count
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "symbol", "close"])
        writer.writerows(sorted(rows))
    return counts


def load_prices(path: str | Path) -> dict[str, dict[str, float]]:
    """读 CSV → ``{symbol: {date: close}}``。文件缺失时报出复现命令，不静默造假。"""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(
            f"跨资产缓存不存在: {file_path}；先用 "
            "`python3 scripts/calibrate.py cross --refresh` 拉取"
        )
    prices: dict[str, dict[str, float]] = {}
    with file_path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            prices.setdefault(row["symbol"], {})[row["date"]] = float(row["close"])
    return prices


def _anchor(dates: list[str], as_of: str) -> int | None:
    """事件日锚点：≤ as_of 的最后一个交易日下标（as_of 非交易日也能对齐）。"""
    target = as_of[:10]
    found = None
    for index, date in enumerate(dates):
        if date <= target:
            found = index
        else:
            break
    return found


def _calendar(prices: dict[str, dict[str, float]]) -> list[str]:
    """全局交易日历：**只用股票/债券/商品**的日期并集（加密 24h 不参与定日）。

    若把加密周末并进来，「前一交易日」会落到周日，股票/债券/黄金全缺失；
    若按每个标的各自找锚点，某标的缺当日数据时会静默滑到相邻交易日。
    两种都会把「没有数据」算成「没涨跌」，与 SPEC「缺失不插值」冲突。
    """
    return sorted({date for symbol in CALENDAR_SYMBOLS for date in (prices.get(symbol) or {})})


def forward_returns(
    prices: dict[str, dict[str, float]], as_of: str
) -> dict[str, dict[str, float | None]]:
    """单事件在两个窗口下的各资产收益 ``{window: {symbol: ret|None}}``。

    标的缺任一必要日期 → 该窗口该标的为 ``None``（计入缺失，不用相邻日替代）。
    """
    result: dict[str, dict[str, float | None]] = {window: {} for window in WINDOWS}
    dates = _calendar(prices)
    index = _anchor(dates, as_of)
    for symbol in BASKET:
        result["T0"][symbol] = None
        result["T1"][symbol] = None
        series = prices.get(symbol) or {}
        if index is None or index == 0 or index + 1 >= len(dates):
            continue
        previous, current, following = dates[index - 1], dates[index], dates[index + 1]
        first, second, third = (
            series.get(previous),
            series.get(current),
            series.get(following),
        )
        if first is not None and second is not None and first > 0:
            result["T0"][symbol] = second / first - 1
        if second is not None and third is not None and second > 0:
            result["T1"][symbol] = third / second - 1
    return result


def composite(returns: dict[str, float | None], members: tuple[str, ...]) -> float | None:
    """等权复合收益；成员全缺则返回 None（不把缺数据当 0）。"""
    values = [returns.get(symbol) for symbol in members]
    present = [float(value) for value in values if value is not None]
    return sum(present) / len(present) if present else None


def event_vector(prices: dict[str, dict[str, float]], as_of: str) -> dict[str, Any]:
    """一条事件的完整跨资产向量（供逐条抽检与指标复用）。"""
    windows = forward_returns(prices, as_of)
    payload: dict[str, Any] = {"as_of": as_of[:10]}
    for window in WINDOWS:
        rets = windows[window]
        payload[f"risk_on_{window}"] = composite_checked(rets, RISK_ON, MIN_MEMBERS["risk_on"])
        payload[f"macro_{window}"] = composite_checked(
            rets, MACRO, MIN_MEMBERS["macro"], use_sign=True
        )
        payload[f"safe_haven_{window}"] = composite(rets, SAFE_HAVEN)
        payload[f"usd_{window}"] = rets.get("UUP")
        for symbol in BASKET:
            payload[f"{symbol}_{window}"] = rets.get(symbol)
    return payload
