# -*- coding: utf-8 -*-
"""P1-07：从只读数据后端构造 v2 影子方法。

职责很窄：

* 通过 force_vector 既有 ``_store_port`` 读取图表、费用与 TVL；
* 用截至每个历史周的 trailing 90d 真实持有人收入构造 P/F，避免前视；
* 只创建有数据支撑的方法；NVT/质量/残差等缺少输入时明确不可用；
* 不写库、不请求网络、不修改旧七信号。

当前注册表包含美股/宏观/商品，但本适配层只实现已有真实输入的 crypto
子集。其他资产类别返回空方法与 ``asset_adapter_unavailable``，不能拿旧
代理值冒充新方法。
"""

from __future__ import annotations

import json
import math
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .crypto_methods import (
    MIN_VERTICAL_WEEKS,
    build_mc_tvl,
    build_nvt,
    build_token_holder_p_f,
    implied_growth_from_pf,
    quality_from_components,
    weekly_last,
)
from .freshness import evaluate_input_freshness
from .normalized_revenue import _parse_day, normalized_protocol_revenue
from .types import MethodResult, history_confidence, percentile_rank

try:
    from force_vector._store_port import (
        fetch_all_records,
        fetch_chart_timeseries_json,
        fetch_latest_record,
    )
except ImportError:  # 脚本直跑/不同包根
    try:
        from .._store_port import (
            fetch_all_records,
            fetch_chart_timeseries_json,
            fetch_latest_record,
        )
    except (ImportError, ValueError):  # pragma: no cover
        fetch_chart_timeseries_json = None  # type: ignore[assignment]
        fetch_latest_record = None  # type: ignore[assignment]
        fetch_all_records = None  # type: ignore[assignment]


def _safe_json(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return value
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _coin_mapping(coin: str) -> Tuple[Optional[str], Optional[str]]:
    try:
        from force_vector.coin_fundamental_ranker import (
            get_coingecko_id,
            get_protocol_mapping,
        )
    except ImportError:
        try:
            from ..coin_fundamental_ranker import get_coingecko_id, get_protocol_mapping
        except (ImportError, ValueError):
            return None, None
    return get_coingecko_id(coin), get_protocol_mapping(coin)


def _mcap_hist_points(coin_id: str, db_path: Optional[str]) -> List[Dict[str, Any]]:
    """读取 Coin Metrics 长历史市值（独立子类 mcap_hist_<coin_id>）。

    只用于补 ``chart_<coin_id>`` 缺失的日期，绝不回写 chart 子类。
    """
    if not coin_id or fetch_latest_record is None:
        return []
    try:
        row = fetch_latest_record(
            db_path or "",
            "coinmetrics",
            "coin",
            f"mcap_hist_{coin_id}",
            switch="VALUATION_V2",
            columns="timeseries",
        )
    except Exception:  # 只读后端异常不得中断 chart 主路径
        return []
    series = _safe_json((row or {}).get("timeseries"))
    if not isinstance(series, list):
        return []
    points: List[Dict[str, Any]] = []
    for item in series:
        if not isinstance(item, dict):
            continue
        day = _parse_day(item.get("date") or item.get("timestamp"))
        market_cap = _number(item.get("market_cap"))
        if day is None or market_cap is None:
            continue
        points.append({"date": day.isoformat(), "market_cap": market_cap})
    return points


def _chart_points(coin_id: str, db_path: Optional[str]) -> List[Dict[str, Any]]:
    if fetch_chart_timeseries_json is None:
        return []
    payload = fetch_chart_timeseries_json(coin_id, db_path or "", switch="VALUATION_V2")
    points = _safe_json(payload)
    if not isinstance(points, list):
        return []
    by_day: Dict[str, Dict[str, Any]] = {}
    for point in points:
        if not isinstance(point, dict):
            continue
        day = _parse_day(point.get("date") or point.get("timestamp"))
        market_cap = _number(point.get("market_cap"))
        if day is None or market_cap is None:
            continue
        by_day[day.isoformat()] = {"date": day.isoformat(), "market_cap": market_cap}
    # CoinGecko 优先；只在其缺失的日期用 Coin Metrics 长历史市值补齐。
    for point in _mcap_hist_points(coin_id, db_path):
        by_day.setdefault(point["date"], point)
    return [by_day[key] for key in sorted(by_day)]


def _fee_points(protocol: str, db_path: Optional[str]) -> List[Dict[str, Any]]:
    if not protocol or fetch_latest_record is None:
        return []
    row = None
    for category in ("protocol", "chain"):
        row = fetch_latest_record(
            db_path or "",
            "defillama",
            category,
            f"fees_{protocol}",
            switch="VALUATION_V2",
            columns="timeseries",
        )
        if row:
            break
    if not row:
        return []
    points = _safe_json(row.get("timeseries"))
    if not isinstance(points, list):
        return []
    return [point for point in points if isinstance(point, dict)]


def _tvl(protocol: str, db_path: Optional[str], as_of: Any = None) -> Dict[str, Any]:
    if not protocol or fetch_latest_record is None:
        return {"value": None, "data_at": None, "sub_category": None}
    for sub_category in (f"protocol_tvl_{protocol}", f"historical_tvl_{protocol}"):
        row = fetch_latest_record(
            db_path or "",
            "defillama",
            "protocol",
            sub_category,
            switch="VALUATION_V2",
            columns="metrics, timeseries",
        )
        if not row:
            continue
        cutoff = _parse_day(as_of) if as_of else None
        metrics = _safe_json(row.get("metrics")) or {}
        if isinstance(metrics, dict):
            data_at = metrics.get("data_at") or metrics.get("date")
            metric_day = _parse_day(data_at) if data_at is not None else None
            value = _number(metrics.get("tvl_usd") or metrics.get("tvl"))
            if value is not None and (cutoff is None or metric_day is None or metric_day <= cutoff):
                return {
                    "value": value,
                    "data_at": data_at,
                    "sub_category": sub_category,
                }
        series = _safe_json(row.get("timeseries"))
        if isinstance(series, list):
            for point in reversed(series):
                if not isinstance(point, dict):
                    continue
                data_at = point.get("date") or point.get("timestamp")
                point_day = _parse_day(data_at) if data_at is not None else None
                if cutoff is not None and point_day is not None and point_day > cutoff:
                    continue
                value = _number(point.get("tvl_usd") or point.get("tvl"))
                if value is not None:
                    return {
                        "value": value,
                        "data_at": data_at,
                        "sub_category": sub_category,
                    }
    return {"value": None, "data_at": None, "sub_category": None}


def _holder_points(fees_points: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "date": point.get("date") or point.get("timestamp"),
            "holder_revenue_usd": point.get("holder_revenue_usd"),
        }
        for point in fees_points
        if point.get("holder_revenue_usd") is not None
    ]


def _tvl_points(protocol: str, db_path: Optional[str]) -> List[Dict[str, Any]]:
    """读取同一协议 TVL 的历史序列；链 TVL 不得混入。"""
    if not protocol or fetch_latest_record is None:
        return []
    for sub_category in (f"protocol_tvl_{protocol}", f"historical_tvl_{protocol}"):
        try:
            row = fetch_latest_record(
                db_path or "",
                "defillama",
                "protocol",
                sub_category,
                switch="VALUATION_V2",
                columns="timeseries",
            )
        except Exception:  # 只读后端异常不得中断其他方法
            row = None
        if not row:
            continue
        series = _safe_json(row.get("timeseries"))
        if not isinstance(series, list):
            continue
        points: List[Dict[str, Any]] = []
        for item in series:
            if not isinstance(item, dict):
                continue
            day = _parse_day(item.get("date") or item.get("timestamp"))
            value = _number(item.get("tvl_usd") or item.get("tvl"))
            if day is None or value is None:
                continue
            points.append({"date": day.isoformat(), "tvl_usd": value})
        if points:
            return points
    return []


def build_historical_mc_tvl_points(
    chart_points: Sequence[Dict[str, Any]],
    tvl_points: Sequence[Dict[str, Any]],
    *,
    as_of: Any = None,
) -> List[Dict[str, Any]]:
    """构造无前视的周频 MC/TVL 历史点。

    每个 ISO 周取最后一个有效市值日，配该日或之前最近的协议 TVL；市值和
    TVL 都不得晚于 ``as_of``。TVL 是存量指标，不做 trailing 平滑。缺 TVL
    的周直接跳过，不用邻近协议或链 TVL 顶替。
    """
    cutoff = _parse_day(as_of) if as_of else None
    chart_by_week: Dict[Tuple[int, int], Tuple[date, float]] = {}
    for point in chart_points or []:
        day = _parse_day(point.get("date") or point.get("timestamp"))
        market_cap = _number(point.get("market_cap"))
        if day is None or market_cap is None:
            continue
        if cutoff is not None and day > cutoff:
            continue
        iso = day.isocalendar()
        key = (int(iso.year), int(iso.week))
        previous = chart_by_week.get(key)
        if previous is None or day >= previous[0]:
            chart_by_week[key] = (day, market_cap)

    tvl_series: List[Tuple[date, float]] = []
    for point in tvl_points or []:
        day = _parse_day(point.get("date") or point.get("timestamp"))
        value = _number(point.get("tvl_usd") or point.get("tvl"))
        if day is None or value is None:
            continue
        if cutoff is not None and day > cutoff:
            continue
        tvl_series.append((day, value))
    tvl_series.sort(key=lambda item: item[0])

    output: List[Dict[str, Any]] = []
    index = 0
    latest_tvl: Optional[float] = None
    for _, (day, market_cap) in sorted(chart_by_week.items()):
        while index < len(tvl_series) and tvl_series[index][0] <= day:
            latest_tvl = tvl_series[index][1]
            index += 1
        if latest_tvl is None or latest_tvl <= 0:
            continue
        output.append(
            {
                "date": day.isoformat(),
                "market_cap": market_cap,
                "tvl_usd": latest_tvl,
                "multiple": market_cap / latest_tvl,
            }
        )
    return output


def build_historical_pf_points(
    chart_points: Sequence[Dict[str, Any]],
    fee_points: Sequence[Dict[str, Any]],
    *,
    as_of: Any = None,
    window_days: int = 90,
    min_observation_days: int = 60,
) -> List[Dict[str, Any]]:
    """构造无前视的周频 P/F 历史点。

    只在每个 ISO 周最后一个有效图表日计算；每个时点单独调用 trailing
    90 天归一化，因此历史分母不会使用未来费用。为控制全量回放成本，先
    按日索引收入，再在每个周末切片；数百周、数千点的规模足够简单可靠。
    """
    cutoff = _parse_day(as_of) if as_of else None
    chart_by_week: Dict[Tuple[int, int], Tuple[date, float]] = {}
    for point in chart_points or []:
        day = _parse_day(point.get("date") or point.get("timestamp"))
        market_cap = _number(point.get("market_cap"))
        if day is None or market_cap is None:
            continue
        if cutoff is not None and day > cutoff:
            continue
        iso = day.isocalendar()
        key = (int(iso.year), int(iso.week))
        previous = chart_by_week.get(key)
        if previous is None or day >= previous[0]:
            chart_by_week[key] = (day, market_cap)

    output: List[Dict[str, Any]] = []
    holder_points = _holder_points(fee_points)
    for _, (day, market_cap) in sorted(chart_by_week.items()):
        trailing_fees = [
            point
            for point in fee_points
            if (point_day := _parse_day(point.get("date") or point.get("timestamp"))) is not None
            and day - timedelta(days=window_days - 1) <= point_day <= day
        ]
        trailing_holders = [
            point
            for point in holder_points
            if (point_day := _parse_day(point.get("date"))) is not None
            and day - timedelta(days=window_days - 1) <= point_day <= day
        ]
        normalized = normalized_protocol_revenue(
            trailing_fees,
            as_of=day,
            holder_revenue_points=trailing_holders or None,
            window_days=window_days,
            min_observation_days=min_observation_days,
        )
        revenue = _number(normalized.get("annualized_token_holder_revenue"))
        if not normalized.get("usable_for_p_f") or revenue is None:
            continue
        multiple = market_cap / revenue
        output.append({"date": day.isoformat(), "multiple": multiple})
    return output


def _freshness_degraded(sub_category: str, data_at: Any, as_of: Any) -> List[str]:
    try:
        freshness = evaluate_input_freshness(
            sub_category=sub_category,
            data_at=data_at,
            now=as_of,
        )
        return list(freshness.get("degraded") or [])
    except Exception:
        return ["freshness_unknown"]


def _build_vertical_mc(
    chart_points: Sequence[Dict[str, Any]],
    as_of: Any,
    coin_id: str = "",
) -> MethodResult:
    weekly: List[Tuple[str, float]] = []
    by_week: Dict[Tuple[int, int], Tuple[str, float]] = {}
    cutoff = _parse_day(as_of) if as_of else None
    for point in chart_points:
        day = _parse_day(point.get("date"))
        cap = _number(point.get("market_cap"))
        if day is None or cap is None or (cutoff and day > cutoff):
            continue
        iso = day.isocalendar()
        by_week[(int(iso.year), int(iso.week))] = (day.isoformat(), cap)
    weekly = [by_week[key] for key in sorted(by_week)]
    values = [value for _, value in weekly]
    current = values[-1] if values else None
    pct = (
        percentile_rank(values, current, min_samples=MIN_VERTICAL_WEEKS)
        if current is not None
        else None
    )
    latest_day = weekly[-1][0] if weekly else None
    freshness_degraded = (
        _freshness_degraded(f"chart_{coin_id}", latest_day, as_of) if latest_day is not None else []
    )
    stale = "stale_input" in freshness_degraded
    degraded = list(freshness_degraded)
    if pct is None:
        degraded.append("insufficient_history")
    confidence, short_history = history_confidence(
        0.65 if current is not None else 0.0,
        len(values),
        min_weeks=MIN_VERTICAL_WEEKS,
    )
    if pct is not None and short_history:
        degraded.append("short_history")
    return MethodResult(
        method="vertical_mc",
        available=bool(pct is not None and not stale),
        raw=current,
        vertical_percentile=pct,
        confidence=confidence,
        provenance="coingecko.chart.market_cap.weekly_last",
        degraded=degraded,
        data_at=latest_day,
        sample_size=len(values),
        normalized_percentile=pct,
    )


def build_shadow_methods(
    coin: str,
    *,
    db_path: Optional[str] = None,
    normalized_revenue: Optional[Mapping[str, Any]] = None,
    as_of: Any = None,
    asset_class: str = "crypto",
    dal_path: Optional[str] = None,
) -> Tuple[List[MethodResult], Dict[str, Any]]:
    """构造当前可支持的方法列表；额外返回质量/implied growth 诊断。"""
    if asset_class == "precious_metal":
        return _build_precious_metal_methods(coin, db_path=db_path, as_of=as_of, dal_path=dal_path)
    if asset_class == "rates_credit":
        return _build_rates_methods(coin, db_path=db_path, as_of=as_of, dal_path=dal_path)
    if asset_class not in {"crypto", "crypto_usdt"}:
        return [], {
            "quality": None,
            "implied_growth": None,
            "degraded": ["asset_adapter_unavailable"],
        }

    coin_id, protocol = _coin_mapping(coin)
    chart = _chart_points(coin_id, db_path) if coin_id else []
    fees = _fee_points(protocol or "", db_path)
    cutoff_day = _parse_day(as_of) if as_of else None
    if cutoff_day is not None:
        chart = [
            point
            for point in chart
            if (day := _parse_day(point.get("date"))) is not None and day <= cutoff_day
        ]
        fees = [
            point
            for point in fees
            if (day := _parse_day(point.get("date") or point.get("timestamp"))) is not None
            and day <= cutoff_day
        ]
    revenue = dict(normalized_revenue or {})
    revenue_day = _parse_day(revenue.get("as_of")) if revenue.get("as_of") else None
    if cutoff_day is not None and revenue_day != cutoff_day:
        # 缺少明确 as_of 的归一化结果也不能在历史补跑中复用。
        revenue = {}

    # 未提供、或历史补跑的目标日与 ranker 归一化日期不同，则在这里用
    # 截断后的序列重算，禁止把当前 90d 收入用于过去日期。
    if (not revenue or cutoff_day is not None) and fees:
        holders = _holder_points(fees)
        recomputed = normalized_protocol_revenue(
            fees,
            as_of=as_of,
            holder_revenue_points=holders or None,
        )
        # 同日重算时保留 ranker 已计算的 freshness 通道元数据。
        if revenue.get("freshness"):
            recomputed["freshness"] = revenue["freshness"]
        revenue = recomputed

    current_cap = chart[-1]["market_cap"] if chart else None
    pf_history = build_historical_pf_points(chart, fees, as_of=as_of)
    pf = build_token_holder_p_f(
        coin,
        current_cap,
        revenue,
        multiple_history=pf_history,
        as_of=as_of,
    )

    tvl_info = _tvl(protocol or "", db_path, as_of) or {}
    tvl_value = tvl_info.get("value")
    chart_latest = chart[-1]["date"] if chart else None
    chart_freshness = (
        _freshness_degraded(f"chart_{coin_id}", chart_latest, as_of) if chart_latest else []
    )
    tvl_freshness = list(chart_freshness)
    if tvl_value is not None and tvl_info.get("data_at"):
        tvl_freshness.extend(
            _freshness_degraded(
                str(tvl_info.get("sub_category") or f"protocol_tvl_{protocol}"),
                tvl_info.get("data_at"),
                as_of,
            )
        )
    mc_tvl_history = (
        build_historical_mc_tvl_points(chart, _tvl_points(protocol or "", db_path), as_of=as_of)
        if tvl_value is not None
        else []
    )
    tvl = build_mc_tvl(
        coin,
        current_cap,
        tvl_value,
        multiple_history=mc_tvl_history,
        as_of=as_of,
        data_at=tvl_info.get("data_at"),
        freshness_degraded=tvl_freshness,
    )

    # 没有真实链上 transfer volume 输入时仍登记 NVT，但 raw=None；不得用
    # 交易所成交量、费用或活跃地址冒充。
    nvt = build_nvt(
        coin,
        current_cap,
        None,
        as_of=as_of,
        freshness_degraded=chart_freshness,
    )
    vertical_mc = _build_vertical_mc(chart, as_of, coin_id or "")

    # 质量分量必须由调用方/后续财报与协议数据显式提供；空字典不伪造 0 分。
    quality = quality_from_components({})
    growth = implied_growth_from_pf(
        pf.raw,
        discount_rate=(revenue or {}).get("discount_rate"),
        payout_ratio=(revenue or {}).get("payout_ratio"),
    )

    methods = [pf, tvl, nvt, vertical_mc]
    bootstrap_histories: Dict[str, List[float]] = {}
    if pf_history:
        bootstrap_histories["token_holder_p_f"] = [
            float(point["multiple"])
            for point in pf_history
            if _number(point.get("multiple")) is not None
        ]
    chart_weekly = weekly_last(chart, "market_cap", as_of=as_of)
    if chart_weekly:
        bootstrap_histories["vertical_mc"] = chart_weekly
    if mc_tvl_history:
        bootstrap_histories["mc_tvl"] = [
            float(point["multiple"])
            for point in mc_tvl_history
            if _number(point.get("multiple")) is not None
        ]
    return methods, {
        "quality": quality,
        "implied_growth": growth,
        "degraded": [] if coin_id else ["no_source"],
        "chart_points": len(chart),
        "fee_points": len(fees),
        "pf_history_points": len(pf_history),
        "bootstrap_histories": bootstrap_histories,
    }


def _build_precious_metal_methods(
    symbol: str, *, db_path: Optional[str], as_of: Any, dal_path: Optional[str] = None
) -> Tuple[List[MethodResult], Dict[str, Any]]:
    from .traditional_methods import (
        build_cot_z,
        build_gold_silver_ratio,
        build_real_rate_anchor,
    )

    symbol = str(symbol or "").upper()
    price = _traditional_series(symbol, db_path, value_key="close_usd", dal_path=dal_path)
    gold_price = (
        price
        if symbol == "XAU"
        else _traditional_series("XAU", db_path, value_key="close_usd", dal_path=dal_path)
    )
    silver = _traditional_series("XAG", db_path, value_key="close_usd", dal_path=dal_path)
    real_rate = _traditional_series("DFII10", db_path, dal_path=dal_path)
    cot_key = {
        "XAU": "GOLD_FUTURES_COMEX",
        "XAG": "SILVER_FUTURES_COMEX",
        "XPT": "PLATINUM_FUTURES_NYMEX",
        "XPD": "PALLADIUM_FUTURES_NYMEX",
    }.get(symbol, f"{symbol}_FUTURES_COMEX")
    # 估值回填源 cftc 以报告期为 timestamp；cftc_cot 定时源以采集时间为
    # timestamp，同一报告会在多个交易日重复出现，不能混入周度历史分位。
    cot = _traditional_series(
        cot_key,
        db_path,
        value_key="noncomm_net",
        dal_path=dal_path,
        source="cftc",
    )

    anchor, anchor_history = build_real_rate_anchor(price, real_rate, as_of=as_of)
    ratio, ratio_history = build_gold_silver_ratio(symbol, gold_price, silver, as_of=as_of)
    cot_result, cot_history = build_cot_z(cot, as_of=as_of)
    mining_cost = MethodResult(
        method="mining_cost",
        available=False,
        provenance="all_in_sustaining_cost",
        degraded=("no_source",),
    )
    methods = [anchor, ratio, mining_cost, cot_result]
    histories = {
        "real_rate_anchor": anchor_history,
        "gold_silver_ratio": ratio_history,
        "cot_z": cot_history,
    }
    _apply_staleness(methods, {"DFII10": anchor, cot_key: cot_result}, as_of)
    return methods, {
        "quality": quality_from_components({}),
        "implied_growth": None,
        "degraded": [] if price else ["no_source"],
        "bootstrap_histories": {name: values for name, values in histories.items() if values},
    }


def _build_rates_methods(
    symbol: str, *, db_path: Optional[str], as_of: Any, dal_path: Optional[str] = None
) -> Tuple[List[MethodResult], Dict[str, Any]]:
    from .traditional_methods import build_rate_percentile

    specs = (
        ("real_rate", "DFII10"),
        ("term_spread", "T10Y2Y"),
        ("credit_spread", "BAMLH0A0HYM2"),
    )
    methods: List[MethodResult] = []
    histories: Dict[str, List[float]] = {}
    for method, series_key in specs:
        points = _traditional_series(series_key, db_path, dal_path=dal_path)
        result, history = build_rate_percentile(method, points, as_of=as_of)
        freshness = _freshness_degraded(series_key, result.data_at, as_of)
        if "stale_input" in freshness:
            result = _mark_stale(result, freshness)
        methods.append(result)
        if history:
            histories[method] = history
    return methods, {
        "quality": quality_from_components({}),
        "implied_growth": None,
        "degraded": [],
        "bootstrap_histories": histories,
    }


def _signed_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _traditional_series(
    sub_category: str,
    db_path: Optional[str],
    *,
    value_key: str = "value",
    dal_path: Optional[str] = None,
    source: str = "",
) -> List[Dict[str, Any]]:
    """读取传统资产长表并归一为 [{date, value}]；DAL 模式下各指标在同一行。

    利率、利差与净持仓允许零/负值；价格和成交额仍使用 ``_number`` 正值约束。
    """
    if not sub_category or fetch_all_records is None:
        return []
    try:
        rows = fetch_all_records(
            db_path or "",
            source,
            "",
            sub_category,
            switch="VALUATION_V2",
            columns="metrics,timeseries",
            **({"dal_path": dal_path} if dal_path else {}),
        )
    except Exception:
        return []
    points: List[Dict[str, Any]] = []
    for row in rows or []:
        payload = _safe_json(row.get("timeseries"))
        candidates: List[Any] = []
        if isinstance(payload, list):
            candidates.extend(payload)
        # 非 DAL 记录模式：COT/FRED 等单期记录的值在 metrics，业务日期在
        # metrics.date；不能只依赖 timeseries，否则历史报告期全部丢失。
        metrics = _safe_json(row.get("metrics"))
        if isinstance(metrics, dict):
            candidates.append(metrics)
        for item in candidates:
            if not isinstance(item, dict):
                continue
            day = _parse_day(item.get("date") or item.get("timestamp"))
            parser = _number if value_key in {"close_usd", "amount_usd"} else _signed_number
            value = parser(item.get(value_key))
            if day is None or value is None:
                continue
            points.append({"date": day.isoformat(), "value": value})
    # 同一业务日可能同时出现在 timeseries 与 metrics；去重并稳定排序。
    by_day = {point["date"]: point for point in points}
    return [by_day[key] for key in sorted(by_day)]


def _mark_stale(result: MethodResult, flags: Sequence[str]) -> MethodResult:
    result.available = False
    result.normalized_percentile = None
    result.degraded = tuple(dict.fromkeys((*result.degraded, *flags)))
    return result


def _apply_staleness(
    methods: Sequence[MethodResult], freshness_by_key: Mapping[str, MethodResult], as_of: Any
) -> None:
    for sub_category, result in freshness_by_key.items():
        if not result.data_at:
            continue
        flags = _freshness_degraded(sub_category, result.data_at, as_of)
        if "stale_input" in flags:
            _mark_stale(result, flags)


__all__ = [
    "build_historical_mc_tvl_points",
    "build_historical_pf_points",
    "build_shadow_methods",
]
