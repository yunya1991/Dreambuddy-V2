"""dal_features — 29 侧 19-DAL 特征适配（P0 positioning / 议息预期差）。

边界（TECHNICAL_DESIGN §7.1）：
    18 采集 → 19 存储/查询 → 29 只读。本模块只经 ``dreambuddy_dal`` 的
    ``get_market_macro_repo().query_metric_by_time()`` 取数，不直连生产库、
    不读 18 原始归档。

特征（append-only；暂不并入 ``m1_model.FEATURE_NAMES``，先过消融）：

    dal_funding_z       资金费率最近 30 个观测的 zscore（仅 crypto_l1l2）
    dal_long_short_pct  多空比最近 90 个观测的分位 [0,1]（仅 crypto_l1l2）
    dal_oi_change_7d    持仓量 7 日变化率 [-1,1]（仅 crypto_l1l2）
    dal_liq_imbalance   24h 多空爆仓不平衡 (long-short)/total [-1,1]（仅 crypto_l1l2）
    dal_fed_cut         议息降息概率 [0,1]（全桶，市场级）
    dal_fed_hold        议息持平概率 [0,1]（全桶）
    dal_fed_hike        议息加息概率 [0,1]（全桶）
    dal_cpi_surprise    CPI y/y 预期差（surprise/|forecast|，全桶，45 天有效）
    dal_nfp_surprise    非农预期差（surprise/|forecast|，全桶，45 天有效）
    dal_ppi_surprise    PPI m/m 预期差（surprise/|forecast|，全桶，45 天有效）
    dal_available_n     本行实际算出的 dal 特征条数（缺失度信号）

硬约束：
    * 严格 as_of/PIT：所有序列按 ``ts <= t0`` 二分截断，事件后的数据不可见；
    * 缺失 / 数据不足 → 语义中性值且**不**计入 ``dal_available_n``，绝不臆造；
    * 同一个量级无关的派生（z / 分位 / 变化率）优先，因此候选指标名之间
      单位不同也不影响；候选顺序固定，取首个有数据的序列，不在中途换源；
    * 19-DAL 不可用、查询异常、序列为空一律 FAIL-OPEN（中性值，不阻塞样本构建）；
    * ``crypto_l1l2`` 是 BTC 聚合口径的代理；``crypto_l3l4`` 不套用，避免错配。
"""

from __future__ import annotations

import bisect
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

__all__ = [
    "DAL_FEATURE_NAMES",
    "DAL_NEUTRAL_VALUES",
    "POSITIONING_BUCKETS",
    "DalFeatureBuilder",
    "build_default_builder",
]

# 特征列（顺序即矩阵列顺序；新增只能追加，禁止插入）。
DAL_FEATURE_NAMES: tuple[str, ...] = (
    "dal_funding_z",
    "dal_long_short_pct",
    "dal_oi_change_7d",
    "dal_liq_imbalance",
    "dal_fed_cut",
    "dal_fed_hold",
    "dal_fed_hike",
    "dal_cpi_surprise",
    "dal_nfp_surprise",
    "dal_ppi_surprise",
    "dal_available_n",
)

# 缺失时的语义中性值（FAIL-OPEN，不伪造数据）。
DAL_NEUTRAL_VALUES: dict[str, float] = {
    "dal_funding_z": 0.0,
    "dal_long_short_pct": 0.5,
    "dal_oi_change_7d": 0.0,
    "dal_liq_imbalance": 0.0,
    "dal_fed_cut": 0.0,
    "dal_fed_hold": 0.0,
    "dal_fed_hike": 0.0,
    "dal_cpi_surprise": 0.0,
    "dal_nfp_surprise": 0.0,
    "dal_ppi_surprise": 0.0,
    "dal_available_n": 0.0,
}

# 仓位/杠杆特征只对 BTC 聚合口径的加密桶生效。
POSITIONING_BUCKETS: frozenset[str] = frozenset({"crypto_l1l2"})

# 候选指标名（按顺序取首个有数据的序列）。单位无关派生，故可跨源兜底。
SERIES_CANDIDATES: dict[str, tuple[tuple[str, str], ...]] = {
    "funding": (
        ("funding_rate", "funding_rate_pct"),
        ("okx_derivatives", "funding_rate_pct"),
    ),
    "long_short": (
        ("long_short_ratio", "long_short_ratio"),
        ("long_short_ratio", "long_short_ratio_top"),
        ("okx_derivatives", "long_short_ratio"),
    ),
    "open_interest": (
        ("derivatives_spot", "fut_open_interest_usd"),
        ("open_interest", "open_interest_value"),
        ("okx_derivatives", "open_interest_usd"),
    ),
    "liq_long": (("derivatives_spot", "fut_liq_long_24h_usd"),),
    "liq_short": (("derivatives_spot", "fut_liq_short_24h_usd"),),
    "fed_cut": (("fedwatch", "cut_prob"),),
    "fed_hold": (("fedwatch", "hold_prob"),),
    "fed_hike": (("fedwatch", "hike_prob"),),
    "macro_cpi": (("us_macro_calendar", "us_cpi_yy_surprise_pct"),),
    "macro_nfp": (("us_macro_calendar", "us_nfp_surprise_pct"),),
    "macro_ppi": (("us_macro_calendar", "us_ppi_mm_surprise_pct"),),
}

QUERY_START = datetime(2015, 1, 1, tzinfo=timezone.utc)
FUNDING_WINDOW = 30
FUNDING_MIN_OBS = 10
LONG_SHORT_WINDOW = 90
LONG_SHORT_MIN_OBS = 20
OI_LOOKBACK_DAYS = 7
OI_MAX_AGE_DAYS = 3.0
FED_MAX_AGE_DAYS = 7.0
LIQ_MAX_AGE_DAYS = 3.0
MACRO_MAX_AGE_DAYS = 45.0
MACRO_CLAMP = 10.0

_DAL_ROOT = Path(__file__).resolve().parents[2] / "19-数据访问层"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _parse_ts(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _std(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    return variance**0.5


def _percentile_rank(values: Sequence[float], latest: float) -> float:
    return sum(1 for value in values if value <= latest) / float(len(values))


def _default_repo() -> Any:
    """惰性 import 19-DAL；任何失败返回 None（FAIL-OPEN）。

    19-DAL 的默认库路径是相对 CWD 的 ``./data/dreambuddy_core.db``；29 从自身
    目录运行时该相对路径不存在，故显式把 ``DREAMBUDDY_CORE_DB`` 指向仓库内
    19 的只读库（宿主已设置时不覆盖）。
    """
    if _DAL_ROOT.is_dir() and str(_DAL_ROOT) not in sys.path:
        sys.path.insert(0, str(_DAL_ROOT))
    db_path = _DAL_ROOT / "data" / "dreambuddy_core.db"
    if db_path.is_file():
        os.environ.setdefault("DAL_DB_PATH", str(db_path))
    try:
        import dreambuddy_dal  # noqa: PLC0415 — 惰性，避免 29 侧硬依赖

        # 与 9-基本面分析 dal_snapshot_provider 同一口径：显式 sqlite_unified，
        # 避免宿主 DB_BACKEND=json_legacy 时读到空实现。
        try:
            return dreambuddy_dal.get_market_macro_repo(backend="sqlite_unified")
        except TypeError:  # 兼容不支持 backend 参数的旧版本
            return dreambuddy_dal.get_market_macro_repo()
    except Exception:  # noqa: BLE001 — DAL 不可用不得阻塞样本构建
        return None


class DalFeatureBuilder:
    """按（桶, as_of）从 19-DAL 计算点位特征；进程内缓存序列。"""

    def __init__(
        self,
        repo: Any | None = None,
        *,
        repo_factory: Callable[[], Any] | None = None,
        query_end: datetime | None = None,
    ) -> None:
        self._repo = repo
        self._repo_factory = repo_factory or _default_repo
        self._repo_resolved = repo is not None
        self._query_end = query_end or datetime.now(timezone.utc)
        self._series: dict[str, list[tuple[datetime, float]]] = {}
        self._times: dict[str, list[datetime]] = {}
        self._loaded: set[str] = set()

    # ------------------------------------------------------------------
    # 取数
    # ------------------------------------------------------------------
    def _get_repo(self) -> Any | None:
        if not self._repo_resolved:
            self._repo = self._repo_factory()
            self._repo_resolved = True
        return self._repo

    def _load(self, name: str) -> list[tuple[datetime, float]]:
        if name in self._loaded:
            return self._series.get(name, [])
        self._loaded.add(name)
        series: list[tuple[datetime, float]] = []
        repo = self._get_repo()
        if repo is not None:
            for sub_category, metric_name in SERIES_CANDIDATES.get(name, ()):
                try:
                    rows = repo.query_metric_by_time(
                        sub_category, metric_name, QUERY_START, self._query_end
                    )
                except Exception:  # noqa: BLE001 — 单指标失败不影响其他指标
                    rows = []
                points = self._normalise(rows)
                if points:
                    series = points
                    break
        series.sort(key=lambda item: item[0])
        self._series[name] = series
        self._times[name] = [item[0] for item in series]
        return series

    @staticmethod
    def _normalise(rows: Sequence[Any] | None) -> list[tuple[datetime, float]]:
        points: list[tuple[datetime, float]] = []
        for row in rows or ():
            if isinstance(row, Mapping):
                value = row.get("value") or row.get("metric_value")
                stamp = row.get("ts") or row.get("timestamp")
            elif isinstance(row, (tuple, list)) and len(row) >= 4:
                value, stamp = row[2], row[3]
            else:
                continue
            moment = _parse_ts(stamp)
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if moment is None:
                continue
            points.append((moment, number))
        return points

    def _tail(self, name: str, t0: datetime, window: int = 0) -> list[tuple[datetime, float]]:
        series = self._load(name)
        if not series:
            return []
        end = bisect.bisect_right(self._times[name], t0)
        kept = series[:end]
        return kept[-window:] if window > 0 else kept

    def _latest_with_age(
        self, name: str, t0: datetime, max_age_days: float
    ) -> tuple[datetime, float] | None:
        series = self._load(name)
        if not series:
            return None
        end = bisect.bisect_right(self._times[name], t0)
        if end <= 0:
            return None
        moment, value = series[end - 1]
        if (t0 - moment).total_seconds() > max_age_days * 86400.0:
            return None
        return moment, value

    # ------------------------------------------------------------------
    # 特征
    # ------------------------------------------------------------------
    def features(self, bucket: str, t0: datetime) -> dict[str, float]:
        return self.features_with_provenance(bucket, t0)[0]

    def features_with_provenance(
        self, bucket: str, t0: datetime
    ) -> tuple[dict[str, float], set[str]]:
        values = dict(DAL_NEUTRAL_VALUES)
        provided: set[str] = set()
        moment = _parse_ts(t0)
        if moment is None:
            return values, provided

        if str(bucket) in POSITIONING_BUCKETS:
            funding = self._tail("funding", moment, FUNDING_WINDOW)
            if len(funding) >= FUNDING_MIN_OBS:
                numbers = [value for _, value in funding]
                std = _std(numbers)
                values["dal_funding_z"] = (
                    0.0
                    if std <= 1e-12
                    else _clamp((numbers[-1] - sum(numbers) / len(numbers)) / std, -10.0, 10.0)
                )
                provided.add("dal_funding_z")

            long_short = self._tail("long_short", moment, LONG_SHORT_WINDOW)
            if len(long_short) >= LONG_SHORT_MIN_OBS:
                numbers = [value for _, value in long_short]
                values["dal_long_short_pct"] = _clamp(
                    _percentile_rank(numbers, numbers[-1]), 0.0, 1.0
                )
                provided.add("dal_long_short_pct")

            oi = self._load("open_interest")
            oi_times = self._times["open_interest"]
            end = bisect.bisect_right(oi_times, moment)
            if (
                end > 0
                and oi[end - 1][1] > 0
                and (moment - oi_times[end - 1]).total_seconds() <= OI_MAX_AGE_DAYS * 86400.0
            ):
                base_cut = moment - timedelta(days=OI_LOOKBACK_DAYS)
                index = bisect.bisect_right(oi_times, base_cut) - 1
                if index >= 0 and oi_times[index] < oi_times[end - 1] and oi[index][1] > 0:
                    values["dal_oi_change_7d"] = _clamp(
                        (oi[end - 1][1] - oi[index][1]) / oi[index][1], -1.0, 1.0
                    )
                    provided.add("dal_oi_change_7d")

            liq_long = self._latest_with_age("liq_long", moment, LIQ_MAX_AGE_DAYS)
            liq_short = self._latest_with_age("liq_short", moment, LIQ_MAX_AGE_DAYS)
            if liq_long is not None and liq_short is not None:
                total = liq_long[1] + liq_short[1]
                if total > 0:
                    values["dal_liq_imbalance"] = _clamp(
                        (liq_long[1] - liq_short[1]) / total, -1.0, 1.0
                    )
                    provided.add("dal_liq_imbalance")

        for name in ("fed_cut", "fed_hold", "fed_hike"):
            latest = self._latest_with_age(name, moment, FED_MAX_AGE_DAYS)
            if latest is not None:
                column = f"dal_{name}"
                values[column] = _clamp(float(latest[1]), 0.0, 1.0)
                provided.add(column)

        for name in ("macro_cpi", "macro_nfp", "macro_ppi"):
            latest = self._latest_with_age(name, moment, MACRO_MAX_AGE_DAYS)
            if latest is not None:
                column = f"dal_{name.replace('macro_', '')}_surprise"
                values[column] = _clamp(float(latest[1]), -MACRO_CLAMP, MACRO_CLAMP)
                provided.add(column)

        values["dal_available_n"] = float(len(provided))
        return values, provided


def build_default_builder() -> DalFeatureBuilder:
    """生产/回填默认构造：19-DAL 不可用时自动退化为全中性。"""
    return DalFeatureBuilder()
