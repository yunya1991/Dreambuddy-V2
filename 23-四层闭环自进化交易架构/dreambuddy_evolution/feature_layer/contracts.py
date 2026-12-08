"""八维特征层数据契约（SPEC-20261207 §5.2 / §5.4）。

三层职责严格分离：
  - FeatureDefinition   唯一公式 SSoT（窗口/ddof/阈值/频率/时区固定）
  - MaterializedPoint   逐时点物化值 + mask（不可由 UI 改写）
  - FeatureEvent        价值点事件（occurred/detected/available/effective 分离）
  - VisualProjection    只绑定已注册定义与显示方式，不含公式/窗口/阈值

本模块只定义数据结构，不做计算。torch-free。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# 常量（枚举值字符串，避免引入额外依赖）
# ---------------------------------------------------------------------------

USAGE_VISUAL_ONLY = "visual_only"
USAGE_RESEARCH_CANDIDATE = "research_candidate"
USAGE_TRAINING_APPROVED = "training_approved"

ANCHOR_STRUCTURAL = "structural"  # 指标定义给出的平衡点（常量）
ANCHOR_STATISTICAL = "statistical"  # 自身历史分布位置（扩张中位数/分位）
ANCHOR_DYNAMIC = "dynamic"  # 随时间变化的局部基准（MA/EMA）
ANCHOR_EQUILIBRIUM = "equilibrium"  # 多变量长期关系（协整，首期 unavailable）
ANCHOR_EVENT = "event"  # 信息到达前预期（首期 unavailable）

SCALE_ROLLING_MAD = "rolling_mad"
SCALE_EXPANDING_MAD = "expanding_mad"
SCALE_ROLLING_STD = "rolling_std"

TRANSFORM_IDENTITY = "identity"
TRANSFORM_ROBUST_Z = "robust_z"  # (x - median) / MAD，单边
TRANSFORM_PERCENTILE = "percentile"  # 单边经验 CDF
TRANSFORM_LOG_CHANGE = "log_change"  # log(x_t / x_{t-k})，正数存量
TRANSFORM_DIFF = "diff"  # x_t - x_{t-k}，有符号流量

STATUS_OK = "ok"
STATUS_DEGENERATE = "degenerate"  # scale=0 或样本不足，标准化偏离不可用
STATUS_STALE = "stale"  # 最新观测超过登记的新鲜度阈值
STATUS_UNAVAILABLE = "unavailable"  # 无数据/未注册/不适用

AVAILABILITY_BASIS_TIMESTAMP_EOD = "timestamp_observed_end_of_day"

FORMULA_VERSION = "1.0"
CODE_VERSION = "feature_layer.v1"


# ---------------------------------------------------------------------------
# 子规格
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TransformSpec:
    transform_type: str
    window: int = 0  # 0 = 不适用（identity）
    min_samples: int = 1
    # 规范化参数（供 hash 稳定；不含运行期数值）
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class AnchorSpec:
    anchor_type: str
    anchor_id: str  # 注册表内唯一，供 VisualProjection.selected_anchor_id 绑定
    # 结构锚：constant；动态锚：window + kind(ema/sma)；统计锚：kind(expanding_median)
    params: dict = field(default_factory=dict)
    available: bool = True  # 协整/事件锚首期 False


@dataclass(frozen=True)
class ScaleSpec:
    scale_type: str
    window: int = 60
    min_samples: int = 30
    ddof: int = 1


# ---------------------------------------------------------------------------
# FeatureDefinition
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FeatureDefinition:
    feature_definition_id: str
    feature_version: str
    params_hash: str
    asset_class: str
    realization_id: str
    metric_name: str
    feature_family: str  # 维度，如 C1
    transform: TransformSpec
    anchor: AnchorSpec
    scale: ScaleSpec
    source: str  # 面板 source
    sub_category: str  # 面板 sub_category
    unit: str = ""
    native_frequency: str = "daily"
    timezone: str = "UTC"
    formula_version: str = FORMULA_VERSION
    code_version: str = CODE_VERSION
    usage_scope: str = USAGE_VISUAL_ONLY
    research_status: str = "idle"
    trial_universe_id: Optional[str] = None
    # 价值点规则首期为空（Phase 1d 事件锚才填）
    value_point_rule: dict = field(default_factory=dict)
    input_schema: dict = field(default_factory=dict)


def definition_canonical(d: FeatureDefinition) -> dict:
    """用于 params_hash 的规范化字段：只含决定数值的公式/参数，不含运行期元数据。"""
    return {
        "asset_class": d.asset_class,
        "realization_id": d.realization_id,
        "metric_name": d.metric_name,
        "feature_family": d.feature_family,
        "source": d.source,
        "sub_category": d.sub_category,
        "transform": {
            "type": d.transform.transform_type,
            "window": d.transform.window,
            "min_samples": d.transform.min_samples,
            "extra": d.transform.extra,
        },
        "anchor": {
            "type": d.anchor.anchor_type,
            "anchor_id": d.anchor.anchor_id,
            "params": d.anchor.params,
        },
        "scale": {
            "type": d.scale.scale_type,
            "window": d.scale.window,
            "min_samples": d.scale.min_samples,
            "ddof": d.scale.ddof,
        },
        "daily_aggregation": {
            "native_frequency": d.native_frequency,
            "timezone": d.timezone,
            "day_agg": d.input_schema.get("day_agg"),
            "agg_semantic": d.input_schema.get("agg_semantic"),
            "statistics_interval": d.input_schema.get("statistics_interval"),
        },
        "formula_version": d.formula_version,
        "value_point_rule": d.value_point_rule,
    }


def compute_params_hash(d: FeatureDefinition) -> str:
    """对规范化字段做 sha256，保证相同定义+参数复用同一物化序列。"""
    payload = json.dumps(definition_canonical(d), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# MaterializedPoint（逐时点）
# ---------------------------------------------------------------------------


@dataclass
class MaterializedPoint:
    feature_definition_id: str
    t: int  # 观察时点 unix 秒
    raw_value: Optional[float]
    transform_value: Optional[float]
    anchor_value: Optional[float]
    scale_value: Optional[float]
    absolute_deviation: Optional[float]
    deviation: Optional[float]  # 标准化偏离；scale=0 时 None（不补 0）
    percentile: Optional[float]
    duration: Optional[int]  # 处于尾部/越轨状态的持续期（点），首期可为 None
    window: int
    actual_samples: int
    observed_mask: bool
    estimated_mask: bool
    stale_mask: bool
    status: str
    status_reason: str
    observed_at: int
    available_at: int
    anchor_available_at: int
    published_at: Optional[int] = None
    vintage_id: str = ""
    source: str = "own"
    quality: str = "raw"
    snapshot_id: str = ""
    feature_version: str = ""
    params_hash: str = ""
    code_version: str = CODE_VERSION
    missing_reason: str = ""
    min_samples: int = 0
    independent_release_count: int = 0
    event_anchor: Optional[dict] = None


# ---------------------------------------------------------------------------
# FeatureEvent（价值点事件；首期产出基础事件，完整规则 Phase 1d）
# ---------------------------------------------------------------------------


@dataclass
class FeatureEvent:
    feature_definition_id: str
    event_type: str
    rule_version: str
    params_hash: str
    occurred_at: int
    detected_at: int
    available_at: int
    effective_at: int  # 实时图/训练在此之后才可见
    detection_lag: int
    value: Optional[float]
    snapshot_id: str = ""


# ---------------------------------------------------------------------------
# VisualProjection（只绑定定义，不携带公式）
# ---------------------------------------------------------------------------


@dataclass
class VisualProjection:
    projection_id: str
    mode: str  # realtime_vintage / revised_history
    as_of: int
    snapshot_id: str
    primary_feature_definition_id: str
    visible_feature_definition_ids: list = field(default_factory=list)
    selected_anchor_id: Optional[str] = None
    selected_regime_definition_id: Optional[str] = None
    visible_panes: list = field(default_factory=list)
    viewport: dict = field(default_factory=dict)
    reference_overlay: dict = field(default_factory=dict)
    display_only: bool = True


# 禁止 VisualProjection 出现的公式/参数字段（展示/训练隔离断言用）
PROJECTION_FORBIDDEN_FIELDS = frozenset(
    {
        "window",
        "ddof",
        "threshold",
        "formula",
        "params",
        "anchor_params",
        "scale_params",
        "transform_params",
    }
)


def projection_has_formula_fields(proj: VisualProjection) -> list:
    """返回 proj 中携带的公式/参数字段名（应为空）。"""
    found = []
    d = asdict(proj)
    for key in PROJECTION_FORBIDDEN_FIELDS:
        if key in d and d[key] not in (None, "", [], {}):
            found.append(key)
    # viewport/reference_overlay 是显示状态，但不得含 window 等语义字段
    for container in (d.get("viewport") or {}, d.get("reference_overlay") or {}):
        if isinstance(container, dict):
            for key in PROJECTION_FORBIDDEN_FIELDS:
                if key in container and container[key] not in (None, "", [], {}):
                    found.append(f"container.{key}")
    return found
