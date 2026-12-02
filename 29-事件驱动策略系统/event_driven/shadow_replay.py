"""shadow_replay — 近 N 天新闻回放与反事实决策审计（SPEC-29 §7.2 S1 / P0-5）。

职责（纯计算，无 I/O 硬编码，便于单测）：
    1. 按 UTC 日分组新闻条目 → ``NewsEventSource.aggregate`` → 每日 NewsTrack；
    2. 逐日推进 ``DirectionStrength`` 状态机（状态跨日持久）→ 每日 gate state + active classes；
    3. 反事实持仓回放：用"趋势跟随"模拟持仓簿，统计 gate 会 **否决多少反向开仓** /
       **平掉多少反向持仓**；
    4. 事后正确率：用桶代表标的在 t0 之后 ``forward_h`` 的收益，判定 veto/close 是否正确
       （gate 方向与事后走势一致 = 正确，说明拦/平掉反向交易是对的）。

硬约束：
    * 回放严格按事件时间按日切分；决策只用 t0 及之前数据，``forward`` 只用于事后评估，
      不参与决策（禁止未来数据泄漏）；
    * 价格缺失的桶跳过并计入 coverage，不伪造结论；
    * 本模块只读，不写任何生产状态。

口径（与 CALIBRATION-news-threshold-v0.1 对齐）：影子/离线回放用
    ``min_importance=70, corroboration=0.5``；阈值 ``on=0.75 / off=0.55 / half_life=24h``。
"""

from __future__ import annotations

import bisect
import importlib.util
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from .direction_strength import DEFAULT_HALF_LIFE_H, DEFAULT_OFF, DEFAULT_ON, DirectionStrength
from .event_asset_matrix import EXPOSURE_BUCKETS
from .news_event_source import NewsEventSource

__all__ = [
    "DEFAULT_FORWARD_H",
    "DEFAULT_TREND_LOOKBACK_D",
    "SHADOW_MIN_IMPORTANCE",
    "SHADOW_MIN_CORROBORATION",
    "BUCKET_LEADER",
    "ARCHIVE_EVENT_TYPE_MAP",
    "adapt_archive_row",
    "adapt_archive_rows",
    "derive_source_counts",
    "DayGate",
    "Decision",
    "group_items_by_day",
    "replay_gate",
    "simulate_decisions",
    "evaluate_gate_signals",
    "build_report",
    "render_markdown",
]

DEFAULT_FORWARD_H = 24.0
DEFAULT_TREND_LOOKBACK_D = 5

# 影子/离线回放的放宽口径（SPEC CALIBRATION 注记）。
SHADOW_MIN_IMPORTANCE = 70.0
SHADOW_MIN_CORROBORATION = 0.5

# 桶 → 代表标的（事后收益评估用）。fx/rates_credit/apac_index 本地常缺，缺则跳过。
BUCKET_LEADER: dict[str, str] = {
    "us_index": "US500",
    "us_stock": "NVDA",
    "us_etf": "SPY",
    "rates_credit": "TLT",
    "fx": "DXY",
    "precious_metal": "XAU",
    "energy": "CL",
    "industrial_metal": "XCU",
    "crypto_l1l2": "BTC",
    "crypto_l3l4": "DOGE",
    "apac_index": "JP225",
}

_VALID_DIRS = ("long", "short")

ASSUMPTIONS: tuple[str, ...] = (
    "反事实持仓簿：每个桶最多一个仓位；无 gate 时按过去 trend_lookback_d 天趋势开仓（趋势跟随）。",
    "否决(veto)：gate 激活且有反向开仓意图（趋势方向 ≠ gate 方向）时，该开仓被拦截。",
    "平仓(close)：gate 激活且已持反向仓位时，该仓位被平掉。",
    "事后正确：gate 方向与 t0 之后 forward_h 的收益同向 → 拦/平反向交易是对的。",
    "价格为桶代表标的；缺价的桶跳过不计分，不计入分母。",
    "本例持仓为模拟簿，非 50-NN 真实账本（本地真实决策仅 2 天，另列 real_decisions）。",
)


# 归档快讯 od_event_type → 29 canonical event_type（仅保留能产生方向映射的类型）
# 其余（market_sentiment / token_milestone / project_ecosystem）在矩阵中无方向行，
# 加载时即丢弃以控内存，不参与回放。
ARCHIVE_EVENT_TYPE_MAP: dict[str, str] = {
    "monetary_policy": "monetary_policy",
    "geopolitics": "geopolitical_conflict",
    "us_policy": "fiscal_policy",
    "crypto_regulation": "regulation_enforcement",
    "security_incident": "crypto_specific",
    "us_data": "macro_data",
}

_ARCHIVE_IMPORTANCE_HIGH = 80.0
_ARCHIVE_IMPORTANCE_LOW = 40.0


def adapt_archive_row(
    row: Mapping[str, Any], *, taxonomy: Any | None = None
) -> Optional[dict[str, Any]]:
    """把 ``newsflash_history.archive`` 一行适配为 news 条目；不可用返回 None。

    默认（``taxonomy=None``）行为与 v1 完全一致：归档无 importance 分值、无
    scope/symbols/corroboration 时用 ``is_important`` 映射 80/40，按宏观广播处理。

    v2 opt-in：
      * 若行内已带 ``source_count`` / ``scope`` / ``symbols``（新版 18 回填产物），
        原样保留，不用默认值覆盖；
      * 传入 ``taxonomy``（39 ``news_taxonomy`` 模块）时，用 ``classify_event`` 补
        ``actor`` / ``surprise`` / ``capacity``（缺失为 None，不臆造）。
    """
    ms = row.get("published_ms")
    if not isinstance(ms, (int, float)):
        return None
    raw_type = str(row.get("od_event_type") or "")
    event_type = ARCHIVE_EVENT_TYPE_MAP.get(raw_type)
    if event_type is None:
        return None  # 无方向映射的类型直接跳过
    try:
        moment = datetime.fromtimestamp(float(ms) / 1000.0, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    iso = moment.isoformat()
    item: dict[str, Any] = {
        "id": str(row.get("id") or f"archive-{int(ms)}"),
        "ts": iso,
        "published_at": iso,
        "title": str(row.get("title") or ""),
        "event_type": event_type,
        "scope": "macro",
        "symbols": ["MACRO"],
        "importance": (
            _ARCHIVE_IMPORTANCE_HIGH if row.get("is_important") else _ARCHIVE_IMPORTANCE_LOW
        ),
    }
    for key in ("source_count", "scope", "symbols"):
        if row.get(key) is not None:
            item[key] = row[key]
    item["record_id"] = item["id"]
    sentiment = row.get("sentiment")
    if isinstance(sentiment, Mapping):
        item["sentiment"] = dict(sentiment)
    else:
        metrics = row.get("metrics") if isinstance(row.get("metrics"), Mapping) else {}
        value = row.get("od_policy_sentiment_0_1")
        if value is None:
            value = metrics.get("od_policy_sentiment_0_1")
        if value is not None:
            item["sentiment"] = {
                "score": value,
                "confidence": 0.5,
                "scale": "zero_to_one",
                "source": "news_archive",
            }
    if taxonomy is not None:
        tags = taxonomy.classify_event(
            item["title"], str(row.get("description") or ""), legacy_type=raw_type
        )
        item["actor"] = tags.get("actor")
        item["surprise"] = tags.get("surprise")
        item["capacity"] = tags.get("capacity")
        item["structured_tags"] = {
            "version": tags.get("version"),
            "event_class": tags.get("event_class"),
            "event_type": tags.get("event_type"),
            "legacy_type": tags.get("legacy_type"),
            "topics": tags.get("topics"),
            "confidence": tags.get("confidence"),
        }
    return item


_NEWS_TAXONOMY_CACHE: dict[str, Any] = {"loaded": False, "module": None}


def _load_news_taxonomy() -> Any | None:
    """懒加载 39 ``news_taxonomy``（跨域只读，供结构化打标）；失败返回 None（FAIL-OPEN）。"""
    if _NEWS_TAXONOMY_CACHE["loaded"]:
        return _NEWS_TAXONOMY_CACHE["module"]
    _NEWS_TAXONOMY_CACHE["loaded"] = True
    try:
        path = (
            Path(__file__).resolve().parents[2]
            / "39-金融语义蒸馏系统"
            / "scripts"
            / "news_taxonomy.py"
        )
        if not path.is_file():
            return None
        spec = importlib.util.spec_from_file_location("news_taxonomy_39", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _NEWS_TAXONOMY_CACHE["module"] = module
    except Exception:  # noqa: BLE001 — 结构化打标失败不得影响主链路
        _NEWS_TAXONOMY_CACHE["module"] = None
    return _NEWS_TAXONOMY_CACHE["module"]


def derive_source_counts(
    rows: Sequence[Mapping[str, Any]],
    *,
    window_min: float = 10.0,
    similarity: float = 0.6,
    min_title_len: int = 8,
) -> list[int]:
    """按「同 od_event_type + ±window_min + 标题相似度」聚簇，派生每条新闻 source_count。

    纯计算，不修改输入；返回与 ``rows`` 等长的 list[int]（缺时间戳/短标题记 1）。
    这是归档无来源数时的确定性代理，不伪造外部印证。
    """
    window_ms = int(window_min * 60 * 1000)
    counts = [1] * len(rows)
    groups: dict[str, list[tuple[int, str, int]]] = {}
    for index, row in enumerate(rows):
        ms = row.get("published_ms")
        title = str(row.get("title") or "")
        if not isinstance(ms, (int, float)) or len(title) < min_title_len:
            continue
        key = str(row.get("od_event_type") or "")
        groups.setdefault(key, []).append((int(ms), title, index))
    for group in groups.values():
        group.sort()
        total = len(group)
        for pos in range(total):
            ms_i, title_i, index_i = group[pos]
            count = 1
            left = pos - 1
            while left >= 0 and ms_i - group[left][0] <= window_ms:
                if SequenceMatcher(None, title_i, group[left][1]).ratio() >= similarity:
                    count += 1
                left -= 1
            right = pos + 1
            while right < total and group[right][0] - ms_i <= window_ms:
                if SequenceMatcher(None, title_i, group[right][1]).ratio() >= similarity:
                    count += 1
                right += 1
            counts[index_i] = count
    return counts


def adapt_archive_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    structured: bool = False,
    derive_sources: bool = False,
) -> list[dict[str, Any]]:
    """批量适配归档行（opt-in 结构化打标 / source_count 派生）。

    默认（两开关均 False）等价于对每个可适配行调用 ``adapt_archive_row(row)``。
    """
    counts = derive_source_counts(rows) if derive_sources else None
    taxonomy = _load_news_taxonomy() if structured else None
    items: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        item = adapt_archive_row(row, taxonomy=taxonomy)
        if item is None:
            continue
        if counts is not None and row.get("source_count") is None:
            item["source_count"] = counts[index]
        items.append(item)
    return items


# ── 数据结构 ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class DayGate:
    day: str
    state: str  # active | hold | inactive | conflict
    reason: str
    classes: tuple[dict[str, Any], ...]  # {asset_class, direction, strength}

    def active_map(self) -> dict[str, dict[str, Any]]:
        if self.state not in {"active", "hold"}:
            return {}
        return {str(c["asset_class"]): c for c in self.classes}

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day,
            "state": self.state,
            "reason": self.reason,
            "classes": list(self.classes),
        }


@dataclass(frozen=True)
class Decision:
    day: str
    bucket: str
    kind: str  # veto | close
    gate_direction: str
    position_direction: str
    symbol: str
    strength: float
    forward_return: Optional[float]
    correct: Optional[bool]

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day,
            "bucket": self.bucket,
            "kind": self.kind,
            "gate_direction": self.gate_direction,
            "position_direction": self.position_direction,
            "symbol": self.symbol,
            "strength": self.strength,
            "forward_return": (
                None if self.forward_return is None else round(self.forward_return, 6)
            ),
            "correct": self.correct,
        }


@dataclass
class ReplayResult:
    days: list[DayGate] = field(default_factory=list)
    decisions: list[Decision] = field(default_factory=list)


# ── 工具 ──────────────────────────────────────────────────────────


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _day_of(item: Mapping[str, Any]) -> Optional[str]:
    for key in ("ts", "published_at", "timestamp", "published_ms"):
        raw = item.get(key)
        if isinstance(raw, (int, float)):
            seconds = float(raw) / 1000.0 if float(raw) > 1e11 else float(raw)
            try:
                return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d")
            except (OverflowError, OSError, ValueError):
                continue
        dt = _parse_dt(raw)
        if dt is not None:
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    return None


def _close_at(series: Sequence[tuple[datetime, float]], moment: datetime) -> Optional[float]:
    """取 moment 及之前最后一根收盘价（as-of 语义，禁止未来数据）；无则 None。"""
    if not series:
        return None
    times = [t for t, _ in series]
    idx = bisect.bisect_right(times, moment) - 1
    if idx >= 0:
        return float(series[idx][1])
    return None


# ── 1. 分组 ───────────────────────────────────────────────────────


def group_items_by_day(items: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """按 UTC 日分组新闻条目；无合法时间戳的丢弃。"""
    by_day: dict[str, list[Mapping[str, Any]]] = {}
    for item in items:
        if not isinstance(item, Mapping):
            continue
        day = _day_of(item)
        if not day:
            continue
        by_day.setdefault(day, []).append(item)
    return {day: by_day[day] for day in sorted(by_day)}


# ── 2. gate 回放 ──────────────────────────────────────────────────


def replay_gate(
    items_by_day: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    on: float = DEFAULT_ON,
    off: float = DEFAULT_OFF,
    half_life_h: float = DEFAULT_HALF_LIFE_H,
    min_importance: float = SHADOW_MIN_IMPORTANCE,
    min_corroboration: float = SHADOW_MIN_CORROBORATION,
) -> list[DayGate]:
    """逐日聚合新闻并推进 DirectionStrength 状态机（状态跨日持久）。"""
    source = NewsEventSource(
        min_importance=min_importance,
        min_corroboration=min_corroboration,
        window_h=24 * 400,  # 已按日分桶，避免回放时被 24h 窗口二次过滤
    )
    engine = DirectionStrength(on=on, off=off, half_life_h=half_life_h)

    state: Optional[dict[str, Any]] = None
    days: list[DayGate] = []
    for day in sorted(items_by_day):
        moment = datetime.fromisoformat(f"{day}T23:59:59+00:00")
        track = source.aggregate(list(items_by_day[day]), now=moment)
        evaluation = engine.evaluate(track.targets, previous=state, now=moment)
        classes = tuple(
            {
                "asset_class": c.asset_class,
                "direction": c.direction,
                "strength": c.strength,
            }
            for c in evaluation.classes
        )
        days.append(
            DayGate(day=day, state=evaluation.state, reason=evaluation.reason, classes=classes)
        )
        # 构造与 DirectionStrength 约定兼容的持久态，供下一日 elapsed_h 累积；
        # 带 event_ids → 次日出现新事件时脉冲重置（SPEC §5.2 的 t=距最近事件）。
        state_targets = []
        for c in evaluation.classes:
            src = track.targets.get(c.asset_class)
            state_targets.append(
                {
                    "asset_class": c.asset_class,
                    "direction": c.direction,
                    "pulse": {"elapsed_h": c.elapsed_h},
                    "event_ids": list(getattr(src, "event_ids", ()) or ()),
                }
            )
        state = {
            "state": evaluation.state,
            "updated_at": moment.isoformat(),
            "targets": state_targets,
            "active_since": evaluation.active_since,
            "active_direction": evaluation.active_direction,
        }
    return days


# ── 3. 反事实持仓回放 ─────────────────────────────────────────────


def _trend_direction(
    series: Sequence[tuple[datetime, float]],
    day: str,
    lookback_d: int,
) -> Optional[str]:
    """用 ≤ 当日结束的价格判断趋势方向（禁止未来数据）。"""
    moment = datetime.fromisoformat(f"{day}T23:59:59+00:00")
    past = moment - timedelta(days=lookback_d)
    now_px = _close_at(series, moment) if series else None
    past_px = _close_at(series, past) if series else None
    if now_px is None or past_px is None or past_px <= 0:
        return None
    if now_px > past_px:
        return "long"
    if now_px < past_px:
        return "short"
    return None


def _forward_return(
    series: Sequence[tuple[datetime, float]],
    day: str,
    forward_h: float,
) -> Optional[float]:
    """t0（当日结束）→ t0+forward_h 的收益；**t0 之后无新 bar 时返回 None**。

    要求结束价来自严格晚于 t0 的 bar，避免把"无数据"误判为 0 收益。
    """
    if not series:
        return None
    t0 = datetime.fromisoformat(f"{day}T23:59:59+00:00")
    t1 = t0 + timedelta(hours=forward_h)
    times = [t for t, _ in series]
    i0 = bisect.bisect_right(times, t0) - 1
    j1 = bisect.bisect_right(times, t1) - 1
    if i0 < 0 or j1 <= i0:
        return None  # 无 t0 当日基准，或 t0 之后没有新数据
    start = float(series[i0][1])
    end = float(series[j1][1])
    if start <= 0:
        return None
    return end / start - 1.0


def _is_correct(gate_direction: str, forward_return: Optional[float]) -> Optional[bool]:
    if forward_return is None or abs(forward_return) < 1e-12:
        return None
    return (forward_return > 0) == (gate_direction == "long")


def evaluate_gate_signals(
    days: Sequence[DayGate],
    series_by_bucket: Mapping[str, Sequence[tuple[datetime, float]]],
    *,
    forward_h: float = DEFAULT_FORWARD_H,
    trend_lookback_d: float = DEFAULT_TREND_LOOKBACK_D,
) -> list[dict[str, Any]]:
    """对每个激活桶日评估 gate 方向的事后正确性（与是否有反事实仓位无关）。

    这是 S1 最核心的质量指标：gate 说 short 时，该桶代表标的随后 24h 是否真的下跌。
    同时记录与趋势方向的一致/相反，用于解释 veto/close 计数。
    """
    out: list[dict[str, Any]] = []
    for gate_day in days:
        for bucket, cls in gate_day.active_map().items():
            series = series_by_bucket.get(bucket) or []
            gate_dir = str(cls["direction"])
            fwd = _forward_return(series, gate_day.day, forward_h)
            trend = (
                _trend_direction(series, gate_day.day, int(trend_lookback_d)) if series else None
            )
            out.append(
                {
                    "day": gate_day.day,
                    "bucket": bucket,
                    "gate_direction": gate_dir,
                    "strength": float(cls["strength"]),
                    "trend_direction": trend,
                    "aligned_with_trend": (trend == gate_dir) if trend else None,
                    "forward_return": None if fwd is None else round(fwd, 6),
                    "correct": _is_correct(gate_dir, fwd),
                }
            )
    return out


def simulate_decisions(
    days: Sequence[DayGate],
    series_by_bucket: Mapping[str, Sequence[tuple[datetime, float]]],
    *,
    forward_h: float = DEFAULT_FORWARD_H,
    trend_lookback_d: int = DEFAULT_TREND_LOOKBACK_D,
) -> list[Decision]:
    """趋势跟随持仓簿 + gate 拦截/平仓的反事实回放。"""
    book: dict[str, str] = {}  # bucket -> 持仓方向
    decisions: list[Decision] = []

    for gate_day in days:
        gate_map = gate_day.active_map()
        for bucket in EXPOSURE_BUCKETS:
            series = series_by_bucket.get(bucket) or []
            gate = gate_map.get(bucket)
            gate_dir = str(gate["direction"]) if gate else None
            held = book.get(bucket)

            # 1) gate 激活：平掉反向持仓
            if gate_dir and held and held != gate_dir:
                fwd = _forward_return(series, gate_day.day, forward_h)
                decisions.append(
                    Decision(
                        day=gate_day.day,
                        bucket=bucket,
                        kind="close",
                        gate_direction=gate_dir,
                        position_direction=held,
                        symbol=BUCKET_LEADER.get(bucket, ""),
                        strength=float(gate["strength"]),
                        forward_return=fwd,
                        correct=_is_correct(gate_dir, fwd),
                    )
                )
                book.pop(bucket, None)
                held = None

            # 2) gate 激活且空仓：拦反向开仓；同向允许（记入持仓簿）
            if gate_dir and not held:
                trend = _trend_direction(series, gate_day.day, trend_lookback_d)
                if trend and trend != gate_dir:
                    fwd = _forward_return(series, gate_day.day, forward_h)
                    decisions.append(
                        Decision(
                            day=gate_day.day,
                            bucket=bucket,
                            kind="veto",
                            gate_direction=gate_dir,
                            position_direction=trend,
                            symbol=BUCKET_LEADER.get(bucket, ""),
                            strength=float(gate["strength"]),
                            forward_return=fwd,
                            correct=_is_correct(gate_dir, fwd),
                        )
                    )
                elif trend == gate_dir:
                    book[bucket] = gate_dir
                continue

            # 3) 无 gate：趋势跟随开仓
            if not gate_dir and not held:
                trend = _trend_direction(series, gate_day.day, trend_lookback_d)
                if trend:
                    book[bucket] = trend

    return decisions


# ── 4. 报告 ───────────────────────────────────────────────────────


def _pct(num: int, den: int) -> Optional[float]:
    return round(num / den, 4) if den else None


def build_report(
    *,
    days: Sequence[DayGate],
    decisions: Sequence[Decision],
    requested_days: int,
    news_items: int,
    price_buckets: Sequence[str],
    missing_buckets: Sequence[str],
    config: Mapping[str, Any],
    generated_at: Optional[datetime] = None,
    real_decisions: Optional[Mapping[str, Any]] = None,
    signal_evals: Sequence[Mapping[str, Any]] = (),
    sample_limit: int = 20,
) -> dict[str, Any]:
    """把回放结果聚合成结构化报告（对齐 SPEC 验收：否决单数/平仓数/事后正确率）。"""
    state_counts: dict[str, int] = {}
    active_days: dict[str, int] = {}
    for gate_day in days:
        state_counts[gate_day.state] = state_counts.get(gate_day.state, 0) + 1
        for bucket in gate_day.active_map():
            active_days[bucket] = active_days.get(bucket, 0) + 1

    veto = [d for d in decisions if d.kind == "veto"]
    close = [d for d in decisions if d.kind == "close"]

    def _agg(subset: Sequence[Decision]) -> dict[str, Any]:
        evaluated = [d for d in subset if d.correct is not None]
        correct = sum(1 for d in evaluated if d.correct)
        return {
            "count": len(subset),
            "evaluated": len(evaluated),
            "correct": correct,
            "incorrect": len(evaluated) - correct,
            "accuracy": _pct(correct, len(evaluated)),
            "unevaluated": len(subset) - len(evaluated),
        }

    per_bucket: dict[str, dict[str, Any]] = {}
    for bucket in sorted({d.bucket for d in decisions}):
        subset = [d for d in decisions if d.bucket == bucket]
        per_bucket[bucket] = {
            "veto": _agg([d for d in subset if d.kind == "veto"]),
            "close": _agg([d for d in subset if d.kind == "close"]),
        }

    samples = sorted(decisions, key=lambda d: (d.day, d.bucket, d.kind))[:sample_limit]

    def _agg_signal(subset: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        evaluated = [s for s in subset if s.get("correct") is not None]
        correct = sum(1 for s in evaluated if s["correct"])
        aligned = sum(1 for s in subset if s.get("aligned_with_trend") is True)
        opposed = sum(1 for s in subset if s.get("aligned_with_trend") is False)
        return {
            "signals": len(subset),
            "evaluated": len(evaluated),
            "correct": correct,
            "incorrect": len(evaluated) - correct,
            "accuracy": _pct(correct, len(evaluated)),
            "unevaluated": len(subset) - len(evaluated),
            "aligned_with_trend": aligned,
            "opposed_to_trend": opposed,
        }

    signal_list = list(signal_evals)
    per_bucket_signal: dict[str, dict[str, Any]] = {}
    for bucket in sorted({str(s.get("bucket")) for s in signal_list}):
        per_bucket_signal[bucket] = _agg_signal(
            [s for s in signal_list if str(s.get("bucket")) == bucket]
        )

    signal_total = _agg_signal(signal_list)
    interpretation: list[str] = []
    if not veto and not close and sum(active_days.values()) > 0:
        opposed = signal_total["opposed_to_trend"]
        if opposed == 0:
            interpretation.append(
                "本次回放未出现反向开仓/反向持仓：趋势方向与 gate 方向同向，"
                "veto/close=0 属结构性结果而非缺陷。"
            )
        else:
            interpretation.append(
                f"存在 {opposed} 个桶日趋势与 gate 相反，但当时持仓簿已持有与 gate 同向仓位"
                "（无反向仓位可拦/可平），故 veto/close=0；不代表 gate 无效。"
            )
    if signal_total["evaluated"] < 30:
        interpretation.append(
            f"可评估样本 {signal_total['evaluated']} < 30，未达 SPEC §7.2 的 S1 样本门槛，"
            "继续 shadow 采集，不进入 S2。"
        )
    else:
        interpretation.append(
            f"可评估样本 {signal_total['evaluated']} ≥ 30，达到 SPEC §7.2 的 S1 样本门槛；"
            "结论仍须人工评审后才可进 S2。"
        )

    return {
        "schema": "shadow_replay.1",
        "generated_at": (generated_at or datetime.now(timezone.utc)).isoformat(),
        "config": dict(config),
        "coverage": {
            "requested_days": requested_days,
            "observed_days": len(days),
            "window_sufficient": len(days) >= requested_days,
            "news_items": news_items,
            "first_day": days[0].day if days else None,
            "last_day": days[-1].day if days else None,
            "buckets_with_price": sorted(price_buckets),
            "buckets_missing_price": sorted(missing_buckets),
        },
        "gate": {
            "state_counts": state_counts,
            "active_days_total": sum(active_days.values()),
            "per_bucket_active_days": active_days,
            "days": [d.to_dict() for d in days],
        },
        "gate_signal": {
            "total": signal_total,
            "per_bucket": per_bucket_signal,
            "samples": [
                dict(s)
                for s in sorted(signal_list, key=lambda s: (s["day"], s["bucket"]))[:sample_limit]
            ],
        },
        "decisions": {
            "veto": _agg(veto),
            "close": _agg(close),
            "total": _agg(decisions),
            "per_bucket": per_bucket,
        },
        "interpretation": interpretation,
        "samples": [d.to_dict() for d in samples],
        "real_decisions": dict(real_decisions) if real_decisions else None,
        "assumptions": list(ASSUMPTIONS),
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    """把报告渲染为 Markdown（人工评审用）。"""
    cov = report["coverage"]
    dec = report["decisions"]
    gate = report["gate"]
    cfg = report["config"]

    lines: list[str] = [
        "# 29 影子回放报告（P0-5 / S1）",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 窗口：请求 {cov['requested_days']} 天，实得 {cov['observed_days']} 天 "
        f"（{cov['first_day']} → {cov['last_day']}）",
        f"- 回放口径：importance≥{cfg.get('min_importance')}, corroboration≥"
        f"{cfg.get('min_corroboration')}, on={cfg.get('on')}, off={cfg.get('off')}, "
        f"half_life={cfg.get('half_life_h')}h, forward={cfg.get('forward_h')}h",
        f"- 有价桶：{', '.join(cov['buckets_with_price']) or '无'}",
        f"- 缺价桶（跳过评估）：{', '.join(cov['buckets_missing_price']) or '无'}",
        "",
        "## 核心结论（SPEC 验收：否决单数 / 平仓数 / 事后正确率）",
        "",
        "| 类型 | 数量 | 已评估 | 正确 | 错误 | 正确率 | 未评估 |",
        "|---|---|---|---|---|---|---|",
    ]
    for kind, label in (("veto", "否决开仓"), ("close", "平仓"), ("total", "合计")):
        row = dec[kind]
        acc = "-" if row["accuracy"] is None else f"{row['accuracy']:.3f}"
        lines.append(
            f"| {label} | {row['count']} | {row['evaluated']} | {row['correct']} | "
            f"{row['incorrect']} | {acc} | {row['unevaluated']} |"
        )

    lines += ["", "## Gate 状态分布", ""]
    lines.append(
        "- 状态日数：" + ", ".join(f"{k}={v}" for k, v in sorted(gate["state_counts"].items()))
    )
    lines.append(f"- 激活桶日累计：{gate['active_days_total']}")
    if gate["per_bucket_active_days"]:
        lines.append(
            "- 各桶激活日数："
            + ", ".join(f"{b}={n}" for b, n in sorted(gate["per_bucket_active_days"].items()))
        )

    sig = report.get("gate_signal") or {}
    if sig.get("total"):
        total = sig["total"]
        acc = "-" if total["accuracy"] is None else f"{total['accuracy']:.3f}"
        lines += [
            "",
            "## Gate 信号事后准确率",
            "",
            f"- 激活信号数：{total['signals']}，已评估：{total['evaluated']}，"
            f"正确：{total['correct']}，错误：{total['incorrect']}，正确率：{acc}",
            f"- 与趋势同向：{total['aligned_with_trend']}，与趋势相反：{total['opposed_to_trend']}",
            "",
            "| 桶 | 信号数 | 已评估 | 正确率 | 同向 | 相反 |",
            "|---|---|---|---|---|---|",
        ]
        for bucket, row in (sig.get("per_bucket") or {}).items():
            a = "-" if row["accuracy"] is None else f"{row['accuracy']:.3f}"
            lines.append(
                f"| {bucket} | {row['signals']} | {row['evaluated']} | {a} | "
                f"{row['aligned_with_trend']} | {row['opposed_to_trend']} |"
            )

    if dec["per_bucket"]:
        lines += [
            "",
            "## 分桶明细",
            "",
            "| 桶 | 否决(数/正确率) | 平仓(数/正确率) |",
            "|---|---|---|",
        ]
        for bucket, row in dec["per_bucket"].items():
            v, c = row["veto"], row["close"]
            va = "-" if v["accuracy"] is None else f"{v['accuracy']:.3f}"
            ca = "-" if c["accuracy"] is None else f"{c['accuracy']:.3f}"
            lines.append(f"| {bucket} | {v['count']} / {va} | {c['count']} / {ca} |")

    if report.get("real_decisions"):
        real = report["real_decisions"]
        lines += ["", "## 真实决策覆盖（50-NN）", ""]
        lines.append(f"- 决策数：{real.get('count', 0)}，反向被拦：{real.get('contrary', 0)}")
        if real.get("note"):
            lines.append(f"- 备注：{real['note']}")

    if report.get("interpretation"):
        lines += ["", "## 解读", ""]
        lines += [f"- {item}" for item in report["interpretation"]]

    if cov["observed_days"] < cov["requested_days"]:
        lines += [
            "",
            f"> ⚠️ 覆盖 {cov['observed_days']}/{cov['requested_days']} 天（含新闻数据空档）；"
            "S1 判定以「可评估样本数」为准（见解读）。",
        ]

    lines += ["", "## 假设", ""]
    lines += [f"- {a}" for a in report.get("assumptions", [])]
    lines.append("")
    return "\n".join(lines)
