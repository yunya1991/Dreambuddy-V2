"""八维因子多源治理（torch-free）。

同 ``(sub_category, metric_name)`` 存在多个 source 混排时，用白名单/优先级裁剪，
避免把不同交易所/口径串成一条"假"序列。未登记的指标保持原行为（全部行按时间排序）。

从 ``core/exogenous_data_bridge.py`` 搬迁至此的唯一目的：让 ``feature_layer`` 的
只读取数路径（``panel_source.load_metric_series``）不必为了取数而 import torch
（``exogenous_data_bridge`` 顶层 import torch，冷启动 ~1.1s）。健康端点走本模块可
显著降低冷启动耗时。行为与搬迁前逐字节一致；``exogenous_data_bridge`` 保留再导出
以兼容既有 import。
"""

from __future__ import annotations

# 2026-10-15 20:00 至 2026-11-05 14:00 UTC（云端原始数据实查）：
# 旧 UTXO 采集器在缺少盈利供给时统一写 50.0，并派生 STH=27.5。
# 仅用于八维展示读取时隔离这段已确认的合成回退；默认训练/价值校验保留原始行。
C3_UTXO_FALLBACK_START_TS = 1792094400
C3_UTXO_FALLBACK_END_TS = 1793887200
_C3_UTXO_FALLBACK_VALUES = {
    "profit_supply_pct": 50.0,
    "short_term_holder_supply_pct": 27.5,
}


def _row_ts_seconds(ts) -> int:
    if hasattr(ts, "timestamp"):
        return int(ts.timestamp())
    return int(ts)


def _is_c3_utxo_fallback_row(row: tuple, sub_category: str, metric_name: str) -> bool:
    """严格识别已确认窗口内的精确回退值，禁止扩大为删除所有 50.0。"""
    expected = _C3_UTXO_FALLBACK_VALUES.get(metric_name)
    if (
        expected is None
        or sub_category != "utxo_age_distribution"
        or row[0] != "utxo_age_distribution"
        or row[2] is None
    ):
        return False
    try:
        if float(row[2]) != expected:
            return False
        ts = _row_ts_seconds(row[3])
    except (TypeError, ValueError, OverflowError, OSError):
        return False
    return C3_UTXO_FALLBACK_START_TS <= ts <= C3_UTXO_FALLBACK_END_TS


def filter_display_rows(
    rows: list[tuple],
    sub_category: str,
    metric_name: str,
) -> list[tuple]:
    """过滤仅用于展示的已知合成回退；其他来源、窗口和真实值原样保留。"""
    return [row for row in rows if not _is_c3_utxo_fallback_row(row, sub_category, metric_name)]


# ----------------------------------------------------------------------
# P0-4 多源治理：同一 (sub_category, metric_name) 存在多个 source 混排时，
# 用白名单/优先级裁剪，避免把不同交易所/口径串成一条"假"序列。
# 未登记的指标保持原行为（全部行按时间排序，通常即单源）。
# ----------------------------------------------------------------------
FACTOR_SOURCE_POLICY: dict[tuple[str, str], dict[str, object]] = {
    # ETF 总流：farside 提供 2024→2026-11-13 历史，etf_flow 提供其后增量；
    # 拼接后按时间戳去重（同 ts 以高优先级源为准）。
    ("etf_flow", "total_flow"): {
        "mode": "concat_dedupe",
        "sources": ["farside", "etf_flow"],
    },
    # 多空比：既有小时序列（long_short_ratio 采集器）与 OKX rubik 日频历史同为 OKX 口径，
    # 拼接去重可同时保留近月小时点与 180 天日频历史；不同交易所（binance_futures）不混排。
    ("long_short_ratio", "long_short_ratio"): {
        "mode": "concat_dedupe",
        "sources": ["long_short_ratio", "okx"],
    },
    # 衍生品快照：只认 panewslab 全市场口径；OKX rubik 单交易所量级不同（约 2B vs 85B），
    # 严禁混排，OKX 数据只作为独立 auxiliary 指标存储。
    ("derivatives_spot", "fut_open_interest_usd"): {
        "mode": "single",
        "sources": ["panewslab"],
    },
    ("derivatives_spot", "fut_liq_long_24h_usd"): {
        "mode": "single",
        "sources": ["panewslab"],
    },
    ("derivatives_spot", "fut_liq_short_24h_usd"): {
        "mode": "single",
        "sources": ["panewslab"],
    },
    ("exchanges_whales", "ex_summary_inflowUsd24h"): {
        "mode": "single",
        "sources": ["panewslab"],
    },
    # 社媒量：social_volume 为主口径，news_aggregator 仅零星记录忽略。
    ("social_volume", "news_count_24h"): {
        "mode": "single",
        "sources": ["social_volume", "news_aggregator"],
    },
}


def select_source_series(
    rows: list[tuple],
    sub_category: str,
    metric_name: str,
    *,
    display_mode: bool = False,
) -> list[tuple]:
    """把 DAL 多源行按治理策略裁剪/拼接为单一有序 ``(ts, value)`` 序列。

    ``display_mode=True`` 仅隔离已确认的旧采集器合成回退，供八维展示/健康使用；
    默认 ``False`` 保持训练、价值校验与原始历史物化口径不变。
    """
    if display_mode:
        rows = filter_display_rows(rows, sub_category, metric_name)
    raw = [(r[3], float(r[2])) for r in rows if r[2] is not None]
    policy = FACTOR_SOURCE_POLICY.get((sub_category, metric_name))
    if not policy:
        raw.sort(key=lambda x: x[0])
        return raw

    order = list(policy["sources"])  # 前 = 高优先级
    mode = str(policy["mode"])
    by_source: dict[str, list[tuple]] = {src: [] for src in order}
    for r in rows:
        src = r[0]
        if r[2] is None or src not in by_source:
            continue
        by_source[src].append((r[3], float(r[2])))

    if mode == "single":
        for src in order:
            if by_source[src]:
                return sorted(by_source[src], key=lambda x: x[0])
        return []

    if mode == "concat_dedupe":
        merged: dict[object, float] = {}
        # 低优先级先写，高优先级覆盖 → 同一 ts 以白名单靠前者为准。
        for src in reversed(order):
            for ts, val in by_source[src]:
                merged[ts] = val
        return sorted(merged.items(), key=lambda x: x[0])

    raw.sort(key=lambda x: x[0])
    return raw
