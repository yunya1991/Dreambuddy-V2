"""quality — DataRecord 数据质量检查。

检查项：
  EMPTY_RESULT      — 空列表且无正当降级理由
  CONTRACT_INVALID  — DataRecord.validate() 抛 ContractError
  DUPLICATE_DETECTED— 同批次 dedupe_key 重复
  TIMESTAMP_FRESHNESS — 最老记录超过 freshness_threshold
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Iterable, Optional

from data_center.core.contract import DataRecord, validate_record
from data_center.core.errors import ContractError
from data_center.storage.cache import dedupe_key as _canonical_dedupe_key

# 历史序列类 sub_category：timestamp 是数据月/发布日，且关键字段在 metrics 字典；
# 走 Silver DF 转换会丢 metrics，因此与日历一样整体 bypass Silver（原始 records 落 18 PG，
# 再由 19 backfill_18_records 写 mm_metrics）。
HISTORICAL_SERIES_SUB_CATEGORIES = frozenset(
    {"nfp_vintage", "adp_ner", "china_tsf", "ppi_component"}
)

# 原文类 sub_category（Fed 声明/纪要/讲话正文）：没有数值时序，走 Silver DF 会丢正文，
# 必须像日历一样整体 bypass Silver，原文由 18 落库 / 19 文本链路消费。
TEXT_SUB_CATEGORIES = frozenset({"fed_text"})

# 日历/日程类 sub_category：rec.timestamp 是事件日期（含历史与未来日程），
# 不是采集时间，「最老记录距当前 ≤ 阈值」的 freshness 判定对其不适用。
# fomc_calendar 含 2021 年起全部会议，若不豁免会每天整批被 Silver 门禁拦截。
CALENDAR_SUB_CATEGORIES = frozenset({"fomc_calendar"}) | HISTORICAL_SERIES_SUB_CATEGORIES

# 事件日戳类 sub_category：rec.timestamp 是事件发生日/数据月/发布日，不是采集时间，
# freshness 判定不适用。与 CALENDAR 的区别：这些仍走 Silver（需 DalSink 写 mm_metrics），
# 仅豁免 freshness；fomc_calendar/历史序列/fed_text 则整体 bypass Silver。
EVENT_DATE_SUB_CATEGORIES = CALENDAR_SUB_CATEGORIES | frozenset({"treasury_auction", "fed_text"})

# 异构 macro：事件日戳 + 同日多条（靠 cusip 等 key 区分）+ 稀疏数值。
# 走 Silver 时必须跳过清洗链（dedup 按 timestamp 合并同日 / resample / outlier clip /
# fillna(50) 会篡改或捏造数据），仅保留 adapter 往返 + gate 契约校验，再交 DalSink。
HETEROGENEOUS_MACRO_SUB_CATEGORIES = frozenset({"treasury_auction"})

# ---------------------------------------------------------------------------
# Washout 硬门禁（W3b-1 §9.3 测试 6-7）
# ---------------------------------------------------------------------------
# 洗盘判定输入数据的质量白名单：缺字段 / 非数值 / 越界 → 直接拦截
_WASHOUT_REQUIRED_FIELDS = ("timestamp", "symbol", "cvd_value", "ofi_value")
# CVD/OFI 合理量纲上限（绝对值超过此值视为异常注入）
_WASHOUT_VALUE_BOUND = 1e9


def validate_washout_data(data: dict) -> bool:
    """校验洗盘输入数据，全部通过返回 True，否则 False。

    校验项：
      1. 必备字段 timestamp/symbol/cvd_value/ofi_value 必须存在且非 None
      2. cvd_value / ofi_value 必须是数值且在 [-1e9, 1e9] 范围内
    """
    if not isinstance(data, dict):
        return False
    for field in _WASHOUT_REQUIRED_FIELDS:  # noqa: F402
        if field not in data or data[field] is None:
            return False
    # 数值边界校验
    for numeric_field in ("cvd_value", "ofi_value"):
        val = data[numeric_field]
        if not isinstance(val, (int, float)):
            return False
        if isinstance(val, bool):
            return False
        if abs(val) > _WASHOUT_VALUE_BOUND:
            return False
    return True


class QualityIssueCode(str, Enum):
    EMPTY_RESULT = "EMPTY_RESULT"
    CONTRACT_INVALID = "CONTRACT_INVALID"
    DUPLICATE_DETECTED = "DUPLICATE_DETECTED"
    TIMESTAMP_FRESHNESS = "TIMESTAMP_FRESHNESS"


@dataclass
class QualityIssue:
    code: QualityIssueCode
    message: str
    source: str = ""
    category: str = ""
    # 关联字段（如重复 key、违规字段名等）
    extra: dict = field(default_factory=dict)
    ts: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class QualityChecker:
    """对一批 DataRecord 做质量检查，返回问题列表。"""

    def __init__(
        self,
        *,
        freshness_threshold: timedelta = timedelta(hours=48),
        allow_empty_degraded_sources: Optional[Iterable[str]] = None,
    ) -> None:
        """
        Args:
            freshness_threshold: 最老记录距当前超过此阈值 → FRESHNESS issue
            allow_empty_degraded_sources: 这些 source 空列表不算问题（明确降级）
        """
        self.freshness_threshold = freshness_threshold
        self._degraded_ok = set(allow_empty_degraded_sources or ())

    # ------------------------------------------------------------------
    # 全量检查
    # ------------------------------------------------------------------
    def check_all(
        self,
        records: list[DataRecord],
        *,
        source: str = "",
        category: str = "",
        is_degraded: bool = False,
    ) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        issues.extend(
            self._check_empty(records, source=source, category=category, is_degraded=is_degraded)
        )
        issues.extend(self._check_contract(records, source=source, category=category))
        issues.extend(self._check_duplicate(records, source=source, category=category))
        issues.extend(self._check_freshness(records, source=source, category=category))
        return issues

    # ------------------------------------------------------------------
    # 单项检查
    # ------------------------------------------------------------------
    def _check_empty(
        self,
        records: list[DataRecord],
        *,
        source: str,
        category: str,
        is_degraded: bool,
    ) -> list[QualityIssue]:
        if records:
            return []
        if is_degraded or source in self._degraded_ok:
            return []
        return [
            QualityIssue(
                code=QualityIssueCode.EMPTY_RESULT,
                message=f"返回空列表：source={source} category={category}",
                source=source,
                category=category,
            )
        ]

    def _check_contract(
        self,
        records: list[DataRecord],
        *,
        source: str,
        category: str,
    ) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        for i, rec in enumerate(records):
            try:
                validate_record(rec)
            except ContractError as e:
                issues.append(
                    QualityIssue(
                        code=QualityIssueCode.CONTRACT_INVALID,
                        message=f"records[{i}] 契约异常: {e}",
                        source=source,
                        category=category,
                        extra={
                            "index": i,
                            "contract_error": str(e),
                            "sub_category": rec.sub_category,
                        },
                    )
                )
            except Exception as e:  # noqa: BLE001 — 防御性
                issues.append(
                    QualityIssue(
                        code=QualityIssueCode.CONTRACT_INVALID,
                        message=f"records[{i}] validate() 未预期异常: {type(e).__name__}: {e}",
                        source=source,
                        category=category,
                        extra={"index": i, "error_type": type(e).__name__},
                    )
                )
        return issues

    def _check_duplicate(
        self,
        records: list[DataRecord],
        *,
        source: str,
        category: str,
    ) -> list[QualityIssue]:
        seen: dict[str, list[int]] = {}
        for i, rec in enumerate(records):
            k = _canonical_dedupe_key(rec)
            seen.setdefault(k, []).append(i)

        issues: list[QualityIssue] = []
        for k, idxs in seen.items():
            if len(idxs) > 1:
                issues.append(
                    QualityIssue(
                        code=QualityIssueCode.DUPLICATE_DETECTED,
                        message=f"同批次发现 {len(idxs)} 条重复（key={k}），indices={idxs}",
                        source=source,
                        category=category,
                        extra={"dedupe_key": k, "duplicate_indices": idxs},
                    )
                )
        return issues

    def _check_freshness(
        self,
        records: list[DataRecord],
        *,
        source: str,
        category: str,
    ) -> list[QualityIssue]:
        if not records:
            return []
        now = datetime.now(timezone.utc)
        oldest: Optional[datetime] = None
        for rec in records:
            # 日历/事件日戳类记录 timestamp 是事件日期而非采集时间，跳过 freshness
            if rec.sub_category in EVENT_DATE_SUB_CATEGORIES:
                continue
            try:
                if isinstance(rec.timestamp, datetime):
                    ts = rec.timestamp
                else:
                    ts = datetime.fromisoformat(str(rec.timestamp).replace("Z", "+00:00"))
            except Exception:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if oldest is None or ts < oldest:
                oldest = ts

        if oldest is None:
            return []
        age = now - oldest
        if age > self.freshness_threshold:
            return [
                QualityIssue(
                    code=QualityIssueCode.TIMESTAMP_FRESHNESS,
                    message=(f"最老记录距当前 {age}，超过阈值 {self.freshness_threshold}"),
                    source=source,
                    category=category,
                    extra={
                        "oldest_ts": oldest.isoformat(),
                        "age_seconds": age.total_seconds(),
                        "threshold_seconds": self.freshness_threshold.total_seconds(),
                    },
                )
            ]
        return []
