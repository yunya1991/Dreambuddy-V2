"""evidence_features — 54 证据包 → M1 数值特征（SPEC-29 §5.7 / §10 P2-2）。

把 ``event_evidence_pack`` 产出的结构化证据压缩成一组定长数值特征，供
``m1_model`` 训练；特征只由事件时点 **之前** 的数据计算，禁止未来数据。

硬约束：
    * 严格 ``as_of``：loader 用 ``bisect_right(times, as_of)`` 截断序列，事件后
      的 bar 一律不可见；事件研究（D-E04）只接收 t0 之前的历史事件；
    * 缺失 / 54 不可用 / 异常 → 特征取 0（FAIL-OPEN），不伪造数据；
    * 可用性口径：``value`` 非空且 ``sample_n >= min_n`` 即视为可用（54 常把整体
      状态标 ``partial``，但主值与样本量仍有效；不因此改变证据包本身的 degraded）；
    * 只取有限能力集合（7 项），并把序列日线化 + 截到最近 ``max_bars`` 根，
      避免小时级/多年序列把 54 能力拖成分钟级；
    * 同一输入（桶、bar 下标、事件类型、历史事件前缀长度）命中缓存，结果确定性。
"""

from __future__ import annotations

import bisect
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .cross_asset_aggregates import compute as compute_cross_aggregates
from .event_evidence_pack import (
    BUCKET_REPRESENTATIVE,
    GROUP_CONDITIONAL_FORWARD,
    GROUP_CROSS_ASSET,
    GROUP_CYCLE_STATE,
    GROUP_EVENT_STUDY,
    GROUP_VOL_LINKAGE,
    build_evidence_pack,
    default_capability_runner,
)
from .shadow_replay import BUCKET_LEADER

__all__ = [
    "EVIDENCE_CAPABILITIES",
    "EVIDENCE_FEATURE_NAMES",
    "EvidenceFeatureBuilder",
    "extract_features",
]

# 特征列（顺序即矩阵列顺序，新增只能追加，禁止插入）。
EVIDENCE_FEATURE_NAMES: tuple[str, ...] = (
    "ev_zscore",  # D-A05 周期 z 分数
    "ev_percentile",  # D-A04 当前值历史分位（0-100）
    "ev_drawdown",  # D-A07 当前回撤（正数比例）
    "ev_cycle_power",  # D-J05 周期能量占比
    "ev_car",  # D-E04 历史同类事件 CAR
    "ev_cond_pct",  # D-E02 条件前瞻分位（0-100）
    "ev_vol_scale",  # D-G09 波动目标缩放（target/realized）
    "ev_usable_n",  # 本类可用证据条数（缺失度信号）
    # 跨资产组（2026-12-01 接入；对应前端「关系网络/跨资产/核心资产走势」能力族）
    "ev_x_corr",  # D-A11 桶代表与基准滚动相关
    "ev_x_best_corr",  # D-A12 与全池最优领先标的的相关
    "ev_x_breadth",  # D-G04 全池广度（方法层 X07 口径）
    "ev_x_ret60",  # D-E17 桶代表 60 日收益
    # 54 方法层聚合（2026-12-01 第二阶段；能力层 n≥30 门禁在本地不可达）
    "ev_x_matrix_corr",  # D-E05 矩阵聚合：全桶 60 日收益两两相关均值
    "ev_x_dir_score",  # D-E15 趋势语义：目标桶 60 日几何日漂移 ×100
    "ev_x_core_mom20",  # D-E16 聚合曲线语义：全桶等权指数 20 日动量
)

# 能力 → 特征列（一一对应）。
_CAP_FEATURE: dict[str, str] = {
    "D-A05": "ev_zscore",
    "D-A04": "ev_percentile",
    "D-A07": "ev_drawdown",
    "D-J05": "ev_cycle_power",
    "D-E04": "ev_car",
    "D-E02": "ev_cond_pct",
    "D-G09": "ev_vol_scale",
    "D-A11": "ev_x_corr",
    "D-A12": "ev_x_best_corr",
    "D-G04": "ev_x_breadth",
    "D-E17": "ev_x_ret60",
}

# 训练特征只取这些能力；跨资产组只取 4 个标量出口（原始矩阵/看板仍只作解释）。
EVIDENCE_CAPABILITIES: dict[str, tuple[str, ...]] = {
    GROUP_EVENT_STUDY: ("D-E04",),
    GROUP_CYCLE_STATE: ("D-A05", "D-A04", "D-A07", "D-J05"),
    GROUP_CONDITIONAL_FORWARD: ("D-E02",),
    GROUP_CROSS_ASSET: ("D-A11", "D-A12", "D-G04", "D-E17"),
    GROUP_VOL_LINKAGE: ("D-G09",),
}

Runner = Callable[[str, dict[str, Any]], dict[str, Any]]


def _zeros() -> dict[str, float]:
    return dict.fromkeys(EVIDENCE_FEATURE_NAMES, 0.0)


def _downsample_daily(
    rows: Sequence[tuple[datetime, float]],
) -> list[tuple[datetime, float]]:
    """小时级/多次/日序列 → 每交易日取最后收盘（按原时间顺序返回）。"""
    by_day: dict[Any, tuple[datetime, float]] = {}
    order: list[Any] = []
    for moment, close in rows or ():
        if moment is None or close is None:
            continue
        day = moment.date()
        if day not in by_day:
            order.append(day)
        by_day[day] = (moment, float(close))
    return [by_day[day] for day in order]


def _as_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def extract_features(pack: Any, asset_class: Optional[str] = None) -> dict[str, float]:
    """从证据包提取单类别特征；类别缺失或无可用证据 → 全 0。"""
    features = _zeros()
    classes = list(getattr(pack, "classes", ()) or ())
    if not classes:
        return features
    if asset_class is None:
        if len(classes) != 1:
            return features
        target = classes[0]
    else:
        target = next((cls for cls in classes if cls.asset_class == asset_class), None)
        if target is None:
            return features

    usable = 0
    for item in getattr(target, "evidence", ()) or ():
        name = _CAP_FEATURE.get(item.capability_id)
        if name is None:
            continue
        if item.value is None or int(item.sample_n) < int(item.min_n):
            continue
        features[name] = round(float(item.value), 8)
        usable += 1
    features["ev_usable_n"] = float(usable)
    return features


class EvidenceFeatureBuilder:
    """按（桶, as_of）构建证据包并抽取特征，带进程内缓存。

    ``series_by_bucket`` 与 ``abc_sample_builder.build_samples`` 同源（桶 → [(ts, close)]）。
    """

    def __init__(
        self,
        series_by_bucket: Mapping[str, Sequence[tuple[datetime, float]]],
        *,
        runner: Optional[Runner] = None,
        max_events: int = 120,
        max_bars: int = 420,
    ) -> None:
        self._series = {str(k): _downsample_daily(v) for k, v in (series_by_bucket or {}).items()}
        self._times = {
            bucket: [moment for moment, _ in rows] for bucket, rows in self._series.items()
        }
        self._runner = runner or default_capability_runner
        self._max_events = max(1, int(max_events))
        self._max_bars = max(60, int(max_bars))
        self._cache: dict[tuple, dict[str, float]] = {}
        symbol_bucket: dict[str, str] = {}
        for bucket, symbol in BUCKET_REPRESENTATIVE.items():
            symbol_bucket[str(symbol).upper()] = bucket
        for bucket, symbol in BUCKET_LEADER.items():
            symbol_bucket[str(symbol).upper()] = bucket
        # 跨资产基准（S&P500 / 美元指数）映射到本地桶。
        symbol_bucket.setdefault("US500", "us_index")
        symbol_bucket.setdefault("DXY", "fx")
        self._symbol_bucket = symbol_bucket

    # ── loader：严格按 as_of 截断 ──────────────────────────────
    def _loader(self, symbol: str, as_of: datetime) -> Optional[tuple[list[str], list[float]]]:
        bucket = self._symbol_bucket.get(str(symbol).upper())
        if bucket is None:
            return None
        series = self._series.get(bucket)
        if not series:
            return None
        times = self._times[bucket]
        index = bisect.bisect_right(times, as_of) - 1
        if index < 0:
            return None
        start = max(0, index + 1 - self._max_bars)
        window = series[start : index + 1]
        dates = [moment.strftime("%Y-%m-%d") for moment, _ in window]
        values = [float(close) for _, close in window]
        return dates, values

    # ── 单桶特征 ──────────────────────────────────────────────
    def features(
        self,
        bucket: str,
        t0: Any,
        *,
        event_type: str = "",
        prior_event_dates: Iterable[str] = (),
        capabilities: Optional[Mapping[str, Sequence[str]]] = None,
    ) -> dict[str, float]:
        series = self._series.get(str(bucket))
        moment = _as_dt(t0)
        if not series or moment is None:
            return _zeros()
        times = self._times[str(bucket)]
        index = bisect.bisect_right(times, moment) - 1
        if index < 0:
            return _zeros()

        prior = tuple(str(day) for day in (prior_event_dates or ()))[-self._max_events :]
        caps = capabilities or EVIDENCE_CAPABILITIES
        global_cross = any(cap in ("D-E17", "D-G04") for group in caps.values() for cap in group)
        caps_key = tuple((str(group), tuple(caps[group])) for group in sorted(caps))
        key = (str(bucket), index, str(event_type or ""), len(prior), caps_key)
        cached = self._cache.get(key)
        if cached is not None:
            return dict(cached)

        pack = build_evidence_pack(
            f"{event_type or 'event'}:{bucket}:{moment.strftime('%Y%m%dT%H%M')}",
            str(event_type or ""),
            None,
            {str(bucket): 1},
            as_of=moment,
            now=moment,
            series_loader=self._loader,
            capability_runner=self._runner,
            events=list(prior) or None,
            capabilities=caps,
            include_global_cross_asset=global_cross,
        )
        features = extract_features(pack, asset_class=str(bucket))
        # 54 能力层横截面门禁（n≥30）在本地不可达；按方法层口径补桶级聚合
        try:
            aggregates, _reasons = compute_cross_aggregates(bucket, moment, self._series)
            for name, value in aggregates.items():
                if name in features:
                    features[name] = float(value)
        except Exception:  # noqa: BLE001 — 聚合失败保持原值（FAIL-OPEN）
            pass
        self._cache[key] = features
        return dict(features)

    # ── 供 build_samples 注入的 provider ──────────────────────
    def provider(
        self,
        *,
        event_type: str = "",
        sub_type: Optional[str] = None,
        t0: Any,
        targets: Mapping[str, int],
        prior_event_dates: Iterable[str] = (),
    ) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for bucket, direction in (targets or {}).items():
            try:
                if int(direction) == 0:
                    continue
            except (TypeError, ValueError):
                continue
            try:
                out[str(bucket)] = self.features(
                    str(bucket),
                    t0,
                    event_type=event_type,
                    prior_event_dates=prior_event_dates,
                )
            except Exception:  # noqa: BLE001 — 单桶失败不阻塞其他桶
                out[str(bucket)] = _zeros()
        return out
