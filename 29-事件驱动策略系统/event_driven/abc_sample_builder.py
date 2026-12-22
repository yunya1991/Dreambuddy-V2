"""abc_sample_builder — 90 天宏观事件 A/B/C 回放样本构建（SPEC-29 §5.6 / §9 P1-7）。

把历史宏观快讯与本地价格序列构造成 ``abc_replay`` 直接消费的样本行：

    一行 = 事件 × 资产桶
    {"event_id": ..., "asset_class": "crypto_l1l2",
     "matrix_score": 0.5,                     # 矩阵先验（sign/2，值域 -1..1）
     "stat": {"score": 0.3, "usable": true, "degraded": false,
              "history_n": 2, "car": 0.004, "car_t": 1.7, "zscore": -0.4},
     "llm": null,                             # 历史无 LLM 输出 → C 退化为 B
     "forward_return": 0.012,                 # 事件后 24h 收益（标签，不参与决策）
     "close_cost": 0.001}                     # 单次平仓费用（手续费+滑点）

硬约束：
    * 严格 as_of：统计基线的历史同类 CAR / zscore 只用事件时点 **之前** 的数据，
      自身结果绝不允许进入自身统计；
    * 前瞻收益只作标签，必须来自 t0 之后的新 bar；无新 bar 直接丢弃该样本；
    * 无历史 LLM 输出时 ``llm=None``（C 退化为 B，回放会明确 ``llm_live_allowed=False``）；
    * 缺价的桶跳过并计入 coverage，不伪造数据；
    * 不依赖第三方库，纯标准库计算。
"""

from __future__ import annotations

import bisect
import calendar
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence

from .event_asset_matrix import (
    EXPOSURE_BUCKETS,
    canonical_event_type,
    infer_sub_type,
    resolve_targets,
)
from .event_consistency import (
    aggregate_polarity_by_bucket,
    build_event_polarity,
    polarity_market_consistency,
    type_polarity_consistency,
)
from .event_tag import compute_credibility
from .shock_features import extract_shock_features
from .source_features import extract_source_features
from .stat_baseline import compute_stat_score

__all__ = [
    "MACRO_EVENT_TYPES",
    "DEFAULT_FORWARD_H",
    "ZSCORE_WINDOW",
    "CLOSE_COST_BPS",
    "DEFAULT_CLOSE_COST_BPS",
    "parse_ts",
    "forward_return",
    "entry_forward_return",
    "trailing_zscore",
    "history_stats",
    "close_cost_for",
    "dedup_events",
    "build_samples",
    "available_at",
    "filter_available",
    "last_available_point",
]

# G-10：发布滞后（观测值 → 可知时点）。月份型数据 +1 月，日度同日。
MONTHLY_LAG_SERIES: frozenset[str] = frozenset({"CPI", "INDPRO"})
DEFAULT_RELEASE_LAG_DAYS = 0

# 宏观事件口径（对齐 SAMPLE_SURVEY §4.3：monetary_policy / us_policy / geopolitics / us_data）
MACRO_EVENT_TYPES: tuple[str, ...] = (
    "monetary_policy",
    "fiscal_policy",
    "geopolitical_conflict",
    "macro_data",
)

DEFAULT_FORWARD_H = 24.0
ZSCORE_WINDOW = 20

# 单次平仓费用（bps）：加密含交易所手续费+滑点，传统资产取券商费+滑点
CLOSE_COST_BPS: dict[str, float] = {"crypto_l1l2": 10.0, "crypto_l3l4": 15.0}
DEFAULT_CLOSE_COST_BPS = 5.0
POLARITY_MARKET_BAND = 0.005


def _polarity_fields(
    event: Mapping[str, Any],
    raw_sign: int,
    entry_return: float | None,
    t0: datetime,
) -> dict[str, Any]:
    """把新闻情绪写成事件极性/一致性字段（append-only，缺失即 unknown）。"""
    raw = event.get("sentiment")
    if isinstance(raw, Mapping):
        score = raw.get("score")
        confidence = raw.get("confidence", 0.5)
        scale = str(raw.get("scale") or "auto")
        source = str(raw.get("source") or "news_archive")
    elif event.get("od_policy_sentiment_0_1") is not None:
        score = event.get("od_policy_sentiment_0_1")
        confidence = event.get("sentiment_confidence", 0.5)
        scale = "zero_to_one"
        source = "news_archive"
    else:
        score = event.get("score")
        confidence = event.get("sentiment_confidence", 0.5)
        scale = "minus_one_to_one" if score is not None else "auto"
        source = "news_archive"

    polarity = build_event_polarity(
        score,
        confidence=confidence,
        source=source,
        as_of=t0.isoformat(),
        scale=scale,
    )
    if entry_return is None:
        market_direction = 0
    elif entry_return > POLARITY_MARKET_BAND:
        market_direction = 1
    elif entry_return < -POLARITY_MARKET_BAND:
        market_direction = -1
    else:
        market_direction = 0
    return {
        "event_polarity": {
            "score": polarity.score,
            "label": polarity.label,
            "confidence": polarity.confidence,
            "source": polarity.source,
            "as_of": polarity.as_of,
        },
        "type_polarity_consistency": type_polarity_consistency(raw_sign, polarity),
        "polarity_market_consistency": polarity_market_consistency(polarity, market_direction),
        "market_direction": market_direction,
    }


# ── 基础工具 ──────────────────────────────────────────────────────


def parse_ts(value: Any) -> datetime | None:
    """把 ISO 字符串 / 毫秒或秒时间戳 / datetime 统一为 UTC datetime。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        if isinstance(value, (int, float)):
            seconds = float(value) / 1000.0 if float(value) > 1e11 else float(value)
            return datetime.fromtimestamp(seconds, timezone.utc)
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _times(series: Sequence[tuple[datetime, float]]) -> list[datetime]:
    return [moment for moment, _ in series]


def _shift_month(moment: datetime, months: int = 1) -> datetime:
    """按自然月平移并钳制到月末（1/31 +1 月 → 2/28 或 2/29）。"""
    index = moment.month - 1 + months
    year = moment.year + index // 12
    month = index % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def available_at(
    series_id: str,
    observation_ts: datetime,
    *,
    overrides: Mapping[str, int] | None = None,
) -> datetime:
    """观测值 → 真正可知时点（point-in-time）。

    CPI / INDPRO 为月度数据，发布滞后 1 个月；FEDFUNDS 当日可知；未知序列
    默认 0 天，可用 ``overrides``（series_id → 天数）显式指定，不臆造日历。
    """
    key = str(series_id or "").strip().upper()
    if overrides and key in overrides:
        return observation_ts + timedelta(days=max(0, int(overrides[key])))
    if key in MONTHLY_LAG_SERIES:
        return _shift_month(observation_ts, 1)
    return observation_ts + timedelta(days=DEFAULT_RELEASE_LAG_DAYS)


def filter_available(
    points: Sequence[tuple[datetime, float]],
    t0: datetime,
    series_id: str,
    *,
    overrides: Mapping[str, int] | None = None,
) -> list[tuple[datetime, float]]:
    """只保留 available_at ≤ t0 的观测（严格无未来数据）。"""
    return [
        (moment, value)
        for moment, value in points
        if available_at(series_id, moment, overrides=overrides) <= t0
    ]


def last_available_point(
    points: Sequence[tuple[datetime, float]],
    t0: datetime,
    series_id: str,
    *,
    overrides: Mapping[str, int] | None = None,
) -> tuple[datetime, float] | None:
    """t0 时点可知的最后一个观测；无则 None。"""
    kept = filter_available(points, t0, series_id, overrides=overrides)
    return kept[-1] if kept else None


def forward_return(
    series: Sequence[tuple[datetime, float]],
    t0: datetime,
    forward_h: float = DEFAULT_FORWARD_H,
) -> float | None:
    """t0 → t0+forward_h 的收益；**必须存在 t0 之后的新 bar**，否则返回 None。

    与影子回放一致：起点取 t0 及之前最后一根 bar，终点取 t0+forward_h 及之前
    最后一根 bar，且终点必须严格晚于起点，避免把"无数据"误判为 0 收益。
    """
    if not series:
        return None
    times = _times(series)
    i0 = bisect.bisect_right(times, t0) - 1
    t1 = t0 + timedelta(hours=float(forward_h))
    j1 = bisect.bisect_right(times, t1) - 1
    if i0 < 0 or j1 <= i0:
        return None
    start = float(series[i0][1])
    if start <= 0:
        return None
    return float(series[j1][1]) / start - 1.0


def entry_forward_return(
    series: Sequence[tuple[datetime, float]],
    t0: datetime,
    forward_h: float = DEFAULT_FORWARD_H,
) -> tuple[float | None, str | None]:
    """事件后第一根 bar 入场 → t0+forward_h 的收益与 entry_ts。

    与 ``forward_return`` 的区别：起点严格取 ``t0`` 之后的第一根 bar，而不是
    ``t0`` 前最后一根 bar。用于 G1 时间契约（decision_ts = entry_ts）。
    """
    if not series:
        return None, None
    times = _times(series)
    entry = bisect.bisect_right(times, t0)
    if entry >= len(times):
        return None, None
    exit_index = bisect.bisect_right(times, t0 + timedelta(hours=float(forward_h))) - 1
    if exit_index <= entry:
        return None, None
    start = float(series[entry][1])
    if start <= 0:
        return None, None
    return float(series[exit_index][1]) / start - 1.0, times[entry].isoformat()


def trailing_zscore(
    series: Sequence[tuple[datetime, float]],
    t0: datetime,
    window: int = ZSCORE_WINDOW,
) -> float | None:
    """t0 及之前 window 根 bar 的收盘价 z 分数；窗口不足返回 None。"""
    times = _times(series)
    last = bisect.bisect_right(times, t0) - 1
    if last + 1 < int(window):
        return None
    values = [float(series[i][1]) for i in range(last - int(window) + 1, last + 1)]
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    if variance <= 0:
        return 0.0
    return (values[-1] - mean) / (variance**0.5)


def history_stats(values: Sequence[float]) -> tuple[float, float] | None:
    """历史同类事件收益的均值与 t 值；少于 2 个或零方差返回 None。"""
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    if variance <= 0:
        return None
    t_value = mean / ((variance**0.5) / (len(values) ** 0.5))
    return mean, t_value


def close_cost_for(bucket: str) -> float:
    """桶对应的单次平仓费用（比例）。"""
    return CLOSE_COST_BPS.get(str(bucket), DEFAULT_CLOSE_COST_BPS) / 10000.0


# ── 事件清洗 ──────────────────────────────────────────────────────


_ACTOR_PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("国务院", "政治局", "国常会"), "国务院"),
    (("白宫",), "白宫"),
    (("特朗普", "拜登", "总统"), "总统"),
    (("美联储",), "美联储"),
    (("证监会",), "证监会"),
    (("财政部",), "财政部"),
    (("中国人民银行", "中国央行"), "中国人民银行"),
    (("央行",), "央行"),
    (("商务部",), "商务部"),
    (("工信部",), "工信部"),
    (("发改委",), "发改委"),
    (("海关",), "海关"),
    (("欧佩克", "opec"), "OPEC"),
    (("欧盟",), "欧盟"),
    (("日本央行",), "日本央行"),
    (("国会", "参议院", "众议院"), "国会"),
    (("交易所",), "交易所"),
    (("sec",), "SEC"),
)
_MULTI_SOURCE_KEYWORDS: tuple[str, ...] = (
    "多家媒体",
    "多家外媒",
    "综合报道",
    "多方消息",
    "联合声明",
    "联名",
    "援引",
)


def _derive_actor(title: str) -> str | None:
    text = str(title or "").lower()
    for keywords, actor in _ACTOR_PATTERNS:
        if any(keyword.lower() in text for keyword in keywords):
            return actor
    return None


def _derive_source_count(title: str) -> int:
    text = str(title or "").lower()
    return 2 if any(keyword.lower() in text for keyword in _MULTI_SOURCE_KEYWORDS) else 1


def _enrich_source_fields(event: dict, title: str) -> None:
    """从标题派生 actor/source_count/credibility；缺失不臆造（credibility 仅由 actor 推）。"""
    if not event.get("actor"):
        actor = _derive_actor(title)
        if actor:
            event["actor"] = actor
    if event.get("source_count") is None:
        event["source_count"] = _derive_source_count(title)
    if event.get("credibility") is None and event.get("actor"):
        event["credibility"] = compute_credibility(str(event["actor"]))


def dedup_events(
    items: Iterable[Mapping[str, Any]],
    *,
    types: Sequence[str] = MACRO_EVENT_TYPES,
) -> list[dict]:
    """筛选宏观事件并去重（同一天 × 同类型 × 标题前 24 字）。

    返回按时间升序的事件字典；时间非法/非宏观的条目直接丢弃。
    """
    allowed = set(types)
    seen: set[tuple[str, str, str]] = set()
    events: list[dict] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        moment = parse_ts(item.get("ts") or item.get("published_at") or item.get("published_ms"))
        if moment is None:
            continue
        title = str(item.get("title") or "")
        event_type = canonical_event_type(str(item.get("event_type") or ""), title=title or None)
        if event_type not in allowed:
            continue
        key = (moment.strftime("%Y-%m-%d"), event_type, title[:24])
        if key in seen:
            continue
        seen.add(key)
        event = {
            "event_id": str(
                item.get("event_id") or item.get("id") or f"{event_type}-{moment.isoformat()}"
            ),
            "ts": moment.isoformat(),
            "event_type": event_type,
            "title": title,
            "importance": item.get("importance"),
        }
        # 来源门/极性所需字段：存在才透传，缺失不臆造（tier5 由 prefilter fail-closed）。
        for field in ("actor", "credibility", "source_count", "sentiment", "record_id"):
            if item.get(field) is not None:
                event[field] = item[field]
        _enrich_source_fields(event, title)
        events.append(event)
    events.sort(key=lambda e: (e["ts"], e["event_id"]))
    return events


# ── 样本构建 ──────────────────────────────────────────────────────


def trailing_features(
    series: Sequence[tuple[datetime, float]],
    t0: datetime,
    *,
    window: int = 20,
    dd_window: int = 60,
) -> dict[str, float]:
    """t0 及之前的波动/回撤/动量/均线偏离（只用历史，不读未来）。"""
    times = _times(series)
    index = bisect.bisect_right(times, t0) - 1
    if index < 2:
        return {}
    closes = [float(series[i][1]) for i in range(max(0, index - window), index + 1)]
    if len(closes) < 3 or closes[-1] <= 0:
        return {}
    returns = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes)) if closes[i - 1] > 0]
    mean = sum(closes) / len(closes)
    high_slice = [float(series[i][1]) for i in range(max(0, index - dd_window + 1), index + 1)]
    high = max(high_slice) if high_slice else closes[-1]
    return {
        "vol20": (
            round(
                (sum((r - sum(returns) / len(returns)) ** 2 for r in returns) / len(returns))
                ** 0.5,
                6,
            )
            if returns
            else 0.0
        ),
        "mom20": round(closes[-1] / closes[0] - 1.0, 6),
        "ma_dist": round(closes[-1] / mean - 1.0, 6),
        "dd60": round(closes[-1] / high - 1.0, 6) if high > 0 else 0.0,
    }


# 超额标签来源：tag → 候选字段（前者优先，后者为兼容旧样本的回退）
_EXCESS_SOURCES: dict[str, tuple[str, ...]] = {
    "4h": ("forward_return_4h",),
    "24h": ("forward_return_24h", "forward_return"),
}
# 决策时点 = entry bar 收盘（G1 契约）时，标签必须从 entry_ts 起算，
# 否则「即时冲击特征窗口」会落在「标签窗口」内，形成自我实现的重叠。
_EXCESS_CONFIRM_SOURCES: dict[str, tuple[str, ...]] = {
    "4h": ("forward_return_confirm_4h",),
    "24h": ("forward_return_confirm_24h", "forward_return_confirm"),
}


def attach_excess_labels(
    samples: list[dict],
    *,
    min_group: int = 3,
    source_mode: str = "return",
) -> dict[str, int]:
    """为样本附加同期 leave-one-out 超额收益标签。

    动机：绝对收益标签混入样本期单边行情（如测试期上涨率 43.9%），模型会把
    行情漂移学成事件信号。超额收益扣掉同期其他事件的同桶收益均值，剥离该漂移。

    基准口径（逐级回退，写在 ``excess_base_kind_{tag}``）：

    * ``same_hour``：同 ts 小时 + 同 asset_class，组内 n>=``min_group``；
    * ``same_day``：同 ts 日期 + 同 asset_class，组内 n>=``min_group``+1；
    * ``all_period``：该 asset_class 全期均值（兜底）。

    写出 ``forward_return_excess_{tag}``（``source_mode="confirm"`` 时写
    ``forward_return_excess_confirm_{tag}``，标签从 entry bar 收盘起算）。
    只读 samples 并原地补充，返回各口径计数。
    """
    import collections
    import statistics

    counts: dict[str, int] = collections.Counter()
    table = _EXCESS_CONFIRM_SOURCES if str(source_mode) == "confirm" else _EXCESS_SOURCES
    suffix = "_confirm" if str(source_mode) == "confirm" else ""
    for tag, keys in table.items():
        values: list[float | None] = []
        assets: list[str] = []
        hours: list[str] = []
        days: list[str] = []
        for row in samples:
            value = None
            for key in keys:
                if row.get(key) is not None:
                    value = float(row.get(key) or 0.0)
                    break
            values.append(value)
            assets.append(str(row.get("asset_class") or ""))
            ts = str(row.get("ts") or "")
            hours.append(ts[:13])
            days.append(ts[:10])

        by_hour: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
        by_day: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
        by_all: dict[str, list[float]] = collections.defaultdict(list)
        for index, value in enumerate(values):
            if value is None:
                continue
            by_hour[(hours[index], assets[index])].append(value)
            by_day[(days[index], assets[index])].append(value)
            by_all[assets[index]].append(value)
        mean_all = {key: statistics.mean(seq) for key, seq in by_all.items() if seq}

        for index, value in enumerate(values):
            row = samples[index]
            if value is None:
                continue
            hour_group = by_hour.get((hours[index], assets[index])) or []
            day_group = by_day.get((days[index], assets[index])) or []
            if len(hour_group) >= min_group:
                base = (sum(hour_group) - value) / (len(hour_group) - 1)
                kind = "same_hour"
            elif len(day_group) >= min_group + 1:
                base = (sum(day_group) - value) / (len(day_group) - 1)
                kind = "same_day"
            else:
                base = mean_all.get(assets[index], 0.0)
                kind = "all_period"
            row[f"forward_return_excess{suffix}_{tag}"] = round(value - base, 8)
            row[f"excess_base_kind{suffix}_{tag}"] = kind
            counts[kind] += 1
    return dict(counts)


def build_samples(
    events: Iterable[Mapping[str, Any]],
    series_by_bucket: Mapping[str, Sequence[tuple[datetime, float]]],
    *,
    forward_h: float = DEFAULT_FORWARD_H,
    horizons: Sequence[float] | None = None,
    zscore_window: int = ZSCORE_WINDOW,
    evidence_provider: Callable[..., Mapping[str, Mapping[str, float]]] | None = None,
    micro_provider: Any = None,
    dal_provider: Any = None,
) -> dict[str, Any]:
    """事件 + 价格 → 回放样本行与 coverage。

    ``horizons`` 缺省为 ``(4, forward_h)``（P2-1 双前瞻）；每档输出
    ``forward_return_4h`` / ``forward_return_24h`` 等字段，``forward_return``
    仍为主前瞻（默认 24h）以保持向后兼容。

    ``events`` 为 ``dedup_events`` 的输出（或兼容字段）；统计历史按事件时间
    顺序增量累积，保证每条样本的 stat 只用更早事件的结果。

    ``evidence_provider``（可选，默认关闭）：签名
    ``(event_type, sub_type, t0, targets, prior_event_dates) -> {bucket: {特征: 值}}``，
    由 ``evidence_features.EvidenceFeatureBuilder.provider`` 提供；失败 FAIL-OPEN
    （该事件特征留空，样本照常产出）。

    ``micro_provider``（可选，默认关闭）：对象需提供
    ``features(bucket, t0, prior_event_moments=[...]) -> {特征: 值}``，由
    ``micro_features.MicroFeatureBuilder`` 提供；失败 FAIL-OPEN（该行 micro_features 为空）。

    ``dal_provider``（可选，默认关闭）：对象需提供
    ``features(bucket, t0) -> {特征: 值}``，由 ``dal_features.DalFeatureBuilder``
    提供；失败 FAIL-OPEN（该行 dal_features 为空）。特征暂不并入 M1，先过消融。
    """
    requested = tuple(dict.fromkeys(float(h) for h in (horizons or (4.0, forward_h))))
    if float(forward_h) not in requested:
        requested = requested + (float(forward_h),)

    def _tag(hours: float) -> str:
        return f"{hours:g}h"

    parsed: list[tuple[datetime, Mapping[str, Any]]] = []
    for event in events or []:
        if not isinstance(event, Mapping):
            continue
        moment = parse_ts(event.get("ts"))
        if moment is None:
            continue
        parsed.append((moment, event))
    parsed.sort(key=lambda pair: (pair[0], str(pair[1].get("event_id") or "")))

    history: dict[tuple[str, str], list[float]] = {}
    samples: list[dict[str, Any]] = []
    per_event_type: dict[str, int] = {}
    per_bucket: dict[str, int] = {}
    dropped_no_series = 0
    dropped_no_forward = 0
    dropped_no_entry_label = 0
    skipped_no_target = 0
    events_targeted = 0
    dates_by_type: dict[str, list[str]] = {}
    evidence_events_ok = 0
    evidence_failed_events = 0
    micro_rows_ok = 0
    micro_rows_failed = 0
    dal_rows_ok = 0
    dal_rows_failed = 0

    for t0, event in parsed:
        event_type = canonical_event_type(
            str(event.get("event_type") or ""), title=str(event.get("title") or "") or None
        )
        title = str(event.get("title") or "")
        sub_type = infer_sub_type(event_type, title)
        targets = resolve_targets(event_type, sub_type, ["MACRO"], "macro")
        prior_event_dates = list(dates_by_type.get(event_type, ()))
        if not targets:
            skipped_no_target += 1
            dates_by_type.setdefault(event_type, []).append(t0.date().isoformat())
            continue
        events_targeted += 1

        evidence_map: dict[str, Mapping[str, float]] = {}
        if evidence_provider is not None:
            try:
                evidence_map = dict(
                    evidence_provider(
                        event_type=event_type,
                        sub_type=sub_type,
                        t0=t0,
                        targets=targets,
                        prior_event_dates=prior_event_dates,
                    )
                    or {}
                )
                evidence_events_ok += 1
            except Exception:  # noqa: BLE001 — 54/证据不可用不得阻塞样本产出
                evidence_map = {}
                evidence_failed_events += 1
        dates_by_type.setdefault(event_type, []).append(t0.date().isoformat())
        prior_moments: list[datetime] = []
        for day in prior_event_dates:
            try:
                prior_moments.append(datetime.fromisoformat(str(day)).replace(tzinfo=timezone.utc))
            except ValueError:
                continue

        event_rows: list[dict[str, Any]] = []
        for bucket in sorted(targets):
            raw_sign = int(targets[bucket])
            series = series_by_bucket.get(bucket) or []
            if not series:
                dropped_no_series += 1
                continue
            fwd = forward_return(series, t0, forward_h)
            if fwd is None:
                dropped_no_forward += 1
                continue
            entry_fwd, entry_ts = entry_forward_return(series, t0, forward_h)
            # 无 entry 后收益时保留样本（旧标签仍可用），但 confirm 字段写 None；
            # G1/G2 只对非 None 行判定，缺失不臆造。
            if entry_fwd is None:
                dropped_no_entry_label += 1
            multi = {_tag(hours): forward_return(series, t0, hours) for hours in requested}
            entry_multi = {
                _tag(hours): entry_forward_return(series, t0, hours)[0] for hours in requested
            }
            price_features = trailing_features(series, t0)
            # P1：来源门四维（事件自身字段）+ 即时冲击（t0 后首根 bar，决策时点=entry bar 收盘）。
            # 成交量序列与收盘序列不同粒度，量比暂不接入（shk_vol_ratio 落中性 1.0）。
            source_features = extract_source_features(event)
            shock_features = extract_shock_features(series, t0)

            key = (event_type, bucket)
            prior = history.get(key, [])
            evidence: list[dict[str, Any]] = []
            stats = history_stats(prior)
            if stats is not None:
                car, car_t = stats
                evidence.append({"capability_id": "event_study", "value": car})
                evidence.append({"capability_id": "event_car_significance", "value": car_t})
            zscore = trailing_zscore(series, t0, zscore_window)
            if zscore is None:
                evidence.append({"capability_id": "zscore", "degraded": True})
            else:
                evidence.append({"capability_id": "zscore", "value": zscore})

            stat = compute_stat_score(evidence, asset_class=bucket)
            stat["history_n"] = len(prior)
            if stats is not None:
                stat["car"] = round(stats[0], 6)
                stat["car_t"] = round(stats[1], 6)
            if zscore is not None:
                stat["zscore"] = round(zscore, 6)

            polarity_fields = _polarity_fields(event, raw_sign, entry_fwd, t0)
            row: dict[str, Any] = {
                "event_id": str(event.get("event_id") or f"{event_type}-{t0.isoformat()}"),
                "asset_class": bucket,
                "matrix_score": round(raw_sign / 2.0, 6),
                **polarity_fields,
                "stat": stat,
                # P1-9：归一化因子贡献（供 weight_calibration.fit_stat_weights 拟合）
                "stat_components": dict(stat.get("components") or {}),
                "llm": None,
                "forward_return": round(fwd, 8),
                **{
                    f"forward_return_{tag}": (round(value, 8) if value is not None else None)
                    for tag, value in multi.items()
                },
                # G1 口径：从 entry_ts（t0 后第一根 bar）起算；旧 forward_return_* 保留兼容。
                "forward_return_confirm": (round(entry_fwd, 8) if entry_fwd is not None else None),
                "entry_ts": entry_ts,
                **{
                    f"forward_return_confirm_{tag}": (
                        round(value, 8) if value is not None else None
                    )
                    for tag, value in entry_multi.items()
                },
                "close_cost": close_cost_for(bucket),
                "ts": t0.isoformat(),
                "event_type": event_type,
                "sub_type": sub_type,
                "title": title[:80],
                "importance": event.get("importance"),
                "features": price_features,
                "source_features": source_features,
                "shock_features": shock_features,
            }
            # 来源门字段透传（仅存在时写入，保持旧样本形状兼容）。
            for field in ("actor", "credibility", "source_count"):
                if event.get(field) is not None:
                    row[field] = event[field]
            if micro_provider is not None:
                try:
                    row["micro_features"] = dict(
                        micro_provider.features(bucket, t0, prior_event_moments=prior_moments) or {}
                    )
                    micro_rows_ok += 1
                except Exception:  # noqa: BLE001 — 微观特征不可用不得阻塞样本产出
                    row["micro_features"] = {}
                    micro_rows_failed += 1
            if evidence_provider is not None:
                row["evidence_features"] = dict(evidence_map.get(bucket) or {})
            if dal_provider is not None:
                try:
                    row["dal_features"] = dict(dal_provider.features(bucket, t0) or {})
                    dal_rows_ok += 1
                except Exception:  # noqa: BLE001 — DAL 特征不可用不得阻塞样本产出
                    row["dal_features"] = {}
                    dal_rows_failed += 1
            samples.append(row)
            per_event_type[event_type] = per_event_type.get(event_type, 0) + 1
            per_bucket[bucket] = per_bucket.get(bucket, 0) + 1
            event_rows.append(samples[-1])
            # 结果入历史必须在生成样本之后，防止自身结果进入自身统计
            history.setdefault(key, []).append(fwd)

        if len(event_rows) >= 2:
            moms = [float(row["features"].get("mom20", 0.0)) for row in event_rows]
            mean_mom = sum(moms) / len(moms)
            dispersion = (sum((value - mean_mom) ** 2 for value in moms) / len(moms)) ** 0.5
            for row in event_rows:
                row["features"]["xs_dispersion"] = round(dispersion, 6)

    # P0：样本落地即带同期超额标签，供 M1 以「超额收益」为训练目标（剥离行情漂移）。
    attach_excess_labels(samples)
    coverage = {
        "events_input": len(parsed),
        "events_targeted": events_targeted,
        "samples": len(samples),
        "skipped_no_target": skipped_no_target,
        "dropped_no_series": dropped_no_series,
        "dropped_no_forward": dropped_no_forward,
        "dropped_no_entry_label": dropped_no_entry_label,
        "per_event_type": per_event_type,
        "per_bucket": per_bucket,
        "polarity_by_bucket": aggregate_polarity_by_bucket(samples),
        "first_day": samples[0]["ts"][:10] if samples else None,
        "last_day": samples[-1]["ts"][:10] if samples else None,
        "buckets_available": sorted(
            {bucket for bucket in EXPOSURE_BUCKETS if series_by_bucket.get(bucket)}
        ),
        "llm_available": False,
        "evidence_enabled": evidence_provider is not None,
        "evidence_events_ok": evidence_events_ok,
        "evidence_failed_events": evidence_failed_events,
        "micro_enabled": micro_provider is not None,
        "micro_rows_ok": micro_rows_ok,
        "micro_rows_failed": micro_rows_failed,
        "dal_enabled": dal_provider is not None,
        "dal_rows_ok": dal_rows_ok,
        "dal_rows_failed": dal_rows_failed,
        "note": "历史无 LLM 输出 → llm=None，C 退化为 B；回放应给出 llm_live_allowed=False。",
    }
    return {"samples": samples, "coverage": coverage}
