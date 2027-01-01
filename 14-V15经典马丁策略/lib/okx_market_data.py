"""OKX 公共 K 线接口与 Hyperliquid 空数据回退。

V15 回测原先只从 Hyperliquid 拉 K 线；代币化股票（如 ``NVDA``、``ANTHROPIC``）
在 Hyperliquid 无对应市场，但 OKX 有 ``*-USDT-SWAP``。本模块只负责：

1. coin/instId 归一化；
2. OKX 降序 K 线解析、去重与向更早时间分页；
3. Hyperliquid 优先、OKX 回退的统一取数入口。

注意 OKX ``after`` 游标语义：请求返回早于该时间戳的记录；因此每页必须用
**本页最老一根 K 线的时间戳** 更新游标，并以唯一时间戳增长停滞作为止损。
"""

from __future__ import annotations

import time
from typing import Any, Callable, Mapping, Optional, Sequence

try:  # requests 是回测运行环境既有依赖；保留延迟导入便于纯函数单测。
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]


OKX_MARKET_CANDLES_URL = "https://www.okx.com/api/v5/market/history-candles"
OKX_INDEX_CANDLES_URL = "https://www.okx.com/api/v5/market/index-candles"

OKX_BAR_MAP = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1H",
    "2h": "2H",
    "4h": "4H",
    "6h": "6H",
    "12h": "12H",
    "1d": "1D",
    "2d": "2D",
    "3d": "3D",
    "1w": "1W",
    "1M": "1M",
}

OkxHttpGet = Callable[..., Any]
PrimaryFetch = Callable[[str, str, int], Sequence[Mapping[str, Any]]]
OkxFetch = Callable[[str, str, int], list[dict[str, Any]]]


def to_okx_swap_inst_id(coin_or_inst_id: str) -> str:
    """把 base coin 或已知交易对统一为 OKX USDT 永续 instId。"""

    text = str(coin_or_inst_id or "").strip().upper()
    if not text:
        return ""
    if "-" in text:
        parts = text.split("-")
        if len(parts) >= 3 and parts[2] == "SWAP":
            return text
        if len(parts) >= 2 and parts[1] in {"USDT", "USD"}:
            return f"{parts[0]}-USDT-SWAP"
        return text
    return f"{text}-USDT-SWAP"


def to_okx_index_inst_id(coin_or_inst_id: str) -> str:
    """把 base coin 或 SWAP instId 归一化为 OKX 指数 instId（``BASE-USD``）。"""

    text = str(coin_or_inst_id or "").strip().upper()
    if not text:
        return ""
    base = text.split("-", 1)[0]
    return f"{base}-USD"


def parse_okx_candles(rows: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    """将 OKX 二维数组（最新在前）转为升序、按时间戳去重的字典列表。"""

    by_ts: dict[int, dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, Sequence) or len(row) < 5:
            continue
        try:
            ts = int(float(row[0]))
            candle = {
                "t": ts,
                "o": float(row[1]),
                "h": float(row[2]),
                "l": float(row[3]),
                "c": float(row[4]),
                "v": float(row[5]) if len(row) > 5 and row[5] not in (None, "") else 0.0,
            }
            candle["vol"] = candle["v"]
        except (TypeError, ValueError):
            continue
        # 同一根 K 线若在重叠页重复出现，保留首次看到的原始值。
        by_ts.setdefault(ts, candle)

    return [by_ts[ts] for ts in sorted(by_ts)]


def _default_http_get(url: str, *, params: dict[str, str], timeout: float) -> Any:
    if requests is None:  # pragma: no cover
        raise RuntimeError("requests is unavailable")
    session = requests.Session()
    # 与 v15_backtest 保持一致：不读取系统/环境代理，避免本地代理拦截行情请求。
    session.trust_env = False
    response = session.get(url, params=params, timeout=timeout)
    response.raise_for_status()
    return response


def request_okx_candle_page(
    inst_id: str,
    bar: str,
    *,
    after_ts: Optional[int] = None,
    limit: int = 300,
    http_get: Optional[OkxHttpGet] = None,
    timeout: float = 12.0,
    endpoint_url: str = OKX_MARKET_CANDLES_URL,
) -> list[dict[str, Any]]:
    """请求单页 OKX K 线；失败或业务码非 0 时抛出异常。"""

    getter = http_get or _default_http_get
    params: dict[str, str] = {
        "instId": inst_id,
        "bar": bar,
        "limit": str(max(1, min(300, int(limit)))),
    }
    if after_ts is not None:
        params["after"] = str(int(after_ts))

    response = getter(endpoint_url, params=params, timeout=timeout)
    payload = response.json() if hasattr(response, "json") else response
    if not isinstance(payload, Mapping) or str(payload.get("code")) != "0":
        msg = payload.get("msg") if isinstance(payload, Mapping) else None
        raise RuntimeError(f"OKX candles error for {inst_id}/{bar}: {msg or payload}")
    return parse_okx_candles(payload.get("data") or [])


def fetch_okx_candles(
    coin_or_inst_id: str,
    interval: str = "4h",
    limit: int = 1500,
    *,
    http_get: Optional[OkxHttpGet] = None,
    page_size: int = 300,
    max_pages: Optional[int] = None,
    request_interval: float = 0.08,
    timeout: float = 12.0,
    inst_id_resolver: Optional[Callable[[str], str]] = None,
    endpoint_url: str = OKX_MARKET_CANDLES_URL,
) -> list[dict[str, Any]]:
    """按时间向过去翻页拉取至多 ``limit`` 根 OKX K 线，返回升序去重结果。

    任何网络/接口异常都降级为 ``[]``，由上层决定是否记为数据缺口；这样单个
    标的行情失败不会中断整组回测矩阵。
    """

    interval_key = str(interval or "4h")
    bar = OKX_BAR_MAP.get(interval_key) or interval_key.upper()
    inst_id = (
        inst_id_resolver(coin_or_inst_id)
        if inst_id_resolver is not None
        else to_okx_swap_inst_id(coin_or_inst_id)
    )
    target = max(1, int(limit))
    size = max(1, int(page_size))
    pages_limit = max_pages if max_pages is not None else (target // size + 3)

    collected: dict[int, dict[str, Any]] = {}
    cursor: Optional[int] = None

    try:
        for _page in range(max(1, int(pages_limit))):
            page = request_okx_candle_page(
                inst_id,
                bar,
                after_ts=cursor,
                limit=min(size, target),
                http_get=http_get,
                timeout=timeout,
                endpoint_url=endpoint_url,
            )
            if not page:
                break

            oldest_ts = min(candle["t"] for candle in page)
            new_count = sum(1 for candle in page if candle["t"] not in collected)
            for candle in page:
                collected.setdefault(candle["t"], candle)

            if len(collected) >= target:
                break
            # 游标必须严格向更早方向移动；若本页没有新唯一 K 线则立即停止，
            # 防止错误分页语义导致重复页死循环。
            if new_count == 0:
                break
            if cursor is not None and oldest_ts >= cursor:
                break
            cursor = oldest_ts
            if request_interval > 0:
                time.sleep(request_interval)
    except Exception:
        # 已拿到的部分数据仍可用于短窗口回测；调用方按长度/样本量判断是否足够。
        pass

    candles = [collected[ts] for ts in sorted(collected)]
    if len(candles) > target:
        candles = candles[-target:]
    return candles


def fetch_market_snapshot(
    coin: str,
    timeframe_limits: Sequence[tuple[str, int]],
    *,
    primary_fetch: PrimaryFetch,
    okx_fetch: Optional[OkxFetch] = None,
    inst_id_resolver: Optional[Callable[[str], str]] = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """获取回测/风险评估所需的多周期 K 线，并记录每周期数据源。"""

    data: dict[str, list[dict[str, Any]]] = {}
    sources: dict[str, str] = {}
    for interval, limit in timeframe_limits:
        rows, source = fetch_klines_with_okx_fallback(
            coin,
            interval,
            int(limit),
            primary_fetch=primary_fetch,
            okx_fetch=okx_fetch,
            inst_id_resolver=inst_id_resolver,
        )
        data[interval] = rows
        sources[interval] = source
    return data, sources


def fetch_klines_with_okx_fallback(
    coin: str,
    interval: str,
    limit: int,
    *,
    primary_fetch: PrimaryFetch,
    okx_fetch: Optional[OkxFetch] = None,
    inst_id_resolver: Optional[Callable[[str], str]] = None,
) -> tuple[list[dict[str, Any]], str]:
    """先取 Hyperliquid；为空时回退 OKX swap K 线。

    返回 ``(candles, source)``；source ∈
    ``hyperliquid|okx|unavailable``。一级源抛异常时仍尝试 OKX。
    """

    try:
        primary_rows = list(primary_fetch(coin, interval, limit) or [])
    except Exception:
        primary_rows = []
    if primary_rows:
        return primary_rows, "hyperliquid"

    inst_id = inst_id_resolver(coin) if inst_id_resolver is not None else to_okx_swap_inst_id(coin)
    fetch_okx = okx_fetch or fetch_okx_candles
    okx_rows = list(fetch_okx(inst_id, interval, limit) or [])
    if okx_rows:
        return okx_rows, "okx"
    return [], "unavailable"


def fetch_okx_index_candles(
    coin_or_inst_id: str,
    interval: str = "1d",
    limit: int = 300,
    *,
    http_get: Optional[OkxHttpGet] = None,
    page_size: int = 300,
    max_pages: Optional[int] = None,
    request_interval: float = 0.08,
    timeout: float = 12.0,
) -> list[dict[str, Any]]:
    """Fetch OKX index candles (``BASE-USD``), used as long-history risk basis."""

    return fetch_okx_candles(
        coin_or_inst_id,
        interval,
        limit,
        http_get=http_get,
        page_size=page_size,
        max_pages=max_pages,
        request_interval=request_interval,
        timeout=timeout,
        inst_id_resolver=to_okx_index_inst_id,
        endpoint_url=OKX_INDEX_CANDLES_URL,
    )


def index_history_required(
    swap_daily: Sequence[Mapping[str, Any]],
    swap_weekly: Sequence[Mapping[str, Any]],
    *,
    range_window_bars: int = 120,
    daily_lookback: int = 180,
    min_weekly_bars: int = 20,
) -> bool:
    """Whether swap history is too short for the anchor/range windows."""

    # 实时序列的最后一根日/周 K 通常尚未收盘；评估器会再剔除一根，因此拉取阈值预留 1 根。
    required_daily = max(int(range_window_bars), int(daily_lookback)) + 1
    required_weekly = int(min_weekly_bars) + 1
    return len(swap_daily or []) < required_daily or len(swap_weekly or []) < required_weekly


def fetch_risk_index_candle_bundle(
    coin_or_inst_id: str,
    *,
    swap_daily: Sequence[Mapping[str, Any]],
    swap_weekly: Sequence[Mapping[str, Any]],
    range_window_bars: int = 120,
    daily_lookback: int = 180,
    min_weekly_bars: int = 20,
    daily_limit: int = 300,
    weekly_limit: int = 200,
    daily_fetch: Optional[Callable[..., list[dict[str, Any]]]] = None,
    weekly_fetch: Optional[Callable[..., list[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """Conditionally fetch index daily/weekly history for risk evaluation.

    ``index_daily_candles=None`` means no fetch was needed/attempted; ``[]``
    means a fetch was attempted but the source failed or returned no data.
    """

    if not index_history_required(
        swap_daily,
        swap_weekly,
        range_window_bars=range_window_bars,
        daily_lookback=daily_lookback,
        min_weekly_bars=min_weekly_bars,
    ):
        return {
            "index_inst_id": to_okx_index_inst_id(coin_or_inst_id),
            "index_daily_candles": None,
            "index_weekly_candles": None,
            "index_fetch_attempted": False,
            "index_fetch_errors": {},
        }

    index_inst_id = to_okx_index_inst_id(coin_or_inst_id)
    get_daily = daily_fetch or fetch_okx_index_candles
    get_weekly = weekly_fetch or fetch_okx_index_candles
    fetch_errors: dict[str, str] = {}

    def _safe_fetch(kind: str, fetcher: Callable[..., list[dict[str, Any]]], bar: str, limit: int):
        try:
            return fetcher(index_inst_id, bar, limit)
        except Exception as exc:  # 外部指数源失败必须降级为“无指数数据”，不能打断交易编排
            fetch_errors[kind] = f"{type(exc).__name__}: {exc}"
            return []

    daily = _safe_fetch("daily", get_daily, "1d", daily_limit)
    weekly = _safe_fetch("weekly", get_weekly, "1w", weekly_limit)
    return {
        "index_inst_id": index_inst_id,
        "index_daily_candles": daily or [],
        "index_weekly_candles": weekly or [],
        "index_fetch_attempted": True,
        "index_fetch_errors": fetch_errors,
    }
