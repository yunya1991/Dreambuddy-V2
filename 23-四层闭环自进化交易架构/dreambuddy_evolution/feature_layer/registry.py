"""FeatureDefinition Registry：首期白名单（SPEC §7）。

为 P0 因子清单的每个 crypto realization 因子注册 1~3 个 FeatureDefinition：
  - 结构锚（仅当 factor_name 有明确经济平衡点，见 STRUCTURAL_ANCHOR_VALUE）
  - 动态锚 EMA(20)
  - 统计锚 扩张中位数
统一 transform=identity，scale=rolling MAD(60, min 30)；日聚合规则由
`day_agg_registry.py` 逐因子显式登记并写入定义与 params_hash。

所有 definition 的 usage_scope = visual_only（展示/训练隔离）。
params_hash 由 contracts.compute_params_hash 生成，相同定义+参数复用同一物化序列。

torch-free：因子清单优先 import（有 torch 时），失败回退 AST 解析源码。
"""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from typing import Optional

from . import contracts as C
from .contracts import (
    ANCHOR_DYNAMIC,
    ANCHOR_STATISTICAL,
    ANCHOR_STRUCTURAL,
    USAGE_VISUAL_ONLY,
    AnchorSpec,
    FeatureDefinition,
    ScaleSpec,
    TransformSpec,
    compute_params_hash,
)
from .day_agg_registry import get_day_aggregation

_DOMAIN_DIR = Path(__file__).resolve().parent.parent
_P0_FILE = _DOMAIN_DIR / "core" / "exogenous_data_bridge.py"

# factor_name → 结构锚常量（RESEARCH §3 经济平衡点）
STRUCTURAL_ANCHOR_VALUE: dict[str, float] = {
    "funding_rate": 0.0,  # 资金费率零轴
    "long_short_ratio": 1.0,  # 多空均衡
    "etf_total_flow": 0.0,  # 净流零轴
    "exchange_inflow_24h": 0.0,  # 净流入零轴
    "exchange_balance_chg": 0.0,  # 余额变化零轴
    "fear_greed": 50.0,  # 恐慌贪婪指数中性刻度（0-100）
    "cpi_z_momentum": 0.0,  # 通胀 z 中性
    "ppi_z_momentum": 0.0,
    "global_change_24h": 0.0,  # 全市场涨跌零轴
    "mvrv": 1.0,  # MVRV 价值回归均衡
    "nupl": 0.0,  # NUPL 盈亏均衡
    "puell_multiple": 1.0,  # Puell 发射倍数均衡
}

# 事件时间类因子：禁止动态/统计锚（SPEC §4：不得对 days_to_fomc 做均线）
NO_ANCHOR_FACTOR_NAMES = {"days_to_fomc"}

# 首期只处理 crypto realization
DEFAULT_ASSET_CLASS = "crypto"
DEFAULT_REALIZATION_ID = "crypto"


def load_p0_metrics() -> list[tuple]:
    """读取 CROSS_ATTENTION_FACTOR_METRICS_P0：[(sub, metric, factor_name, dim), ...]."""
    try:
        from dreambuddy_evolution.core.exogenous_data_bridge import (
            CROSS_ATTENTION_FACTOR_METRICS_P0,
        )

        return [tuple(e) for e in CROSS_ATTENTION_FACTOR_METRICS_P0]
    except Exception:
        return _load_p0_via_ast()


def _load_p0_via_ast() -> list[tuple]:
    tree = ast.parse(_P0_FILE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        value = None
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "CROSS_ATTENTION_FACTOR_METRICS_P0":
                    value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == "CROSS_ATTENTION_FACTOR_METRICS_P0":
                value = node.value
        if value is not None:
            return [tuple(e) for e in ast.literal_eval(value)]
    return []


def _anchors_for(factor_name: str) -> list[AnchorSpec]:
    anchors: list[AnchorSpec] = []
    if factor_name in STRUCTURAL_ANCHOR_VALUE:
        anchors.append(
            AnchorSpec(
                anchor_type=ANCHOR_STRUCTURAL,
                anchor_id=f"struct_{factor_name}",
                params={"constant": STRUCTURAL_ANCHOR_VALUE[factor_name]},
            )
        )
    if factor_name not in NO_ANCHOR_FACTOR_NAMES:
        anchors.append(
            AnchorSpec(
                anchor_type=ANCHOR_DYNAMIC, anchor_id="ema20", params={"window": 20, "kind": "ema"}
            )
        )
        anchors.append(
            AnchorSpec(
                anchor_type=ANCHOR_STATISTICAL,
                anchor_id="expanding_median",
                params={"kind": "expanding_median"},
            )
        )
    return anchors


def _make_definition(
    sub_category: str,
    metric_name: str,
    factor_name: str,
    dimension: str,
    anchor: AnchorSpec,
) -> FeatureDefinition:
    day_spec = get_day_aggregation(sub_category, metric_name)
    aggregation_schema = (
        {
            "day_agg": day_spec.day_agg,
            "agg_semantic": day_spec.agg_semantic,
            "statistics_interval": day_spec.statistics_interval,
            "stale_threshold_days": day_spec.stale_threshold_days,
            "requires_release_vintage": day_spec.requires_release_vintage,
        }
        if day_spec
        else {}
    )
    fd = FeatureDefinition(
        feature_definition_id=f"{dimension}_{factor_name}_raw_{anchor.anchor_id}",
        feature_version="1",
        params_hash="",  # 下面回填
        asset_class=DEFAULT_ASSET_CLASS,
        realization_id=DEFAULT_REALIZATION_ID,
        metric_name=factor_name,
        feature_family=dimension,
        transform=TransformSpec(transform_type=C.TRANSFORM_IDENTITY),
        anchor=anchor,
        scale=ScaleSpec(scale_type=C.SCALE_ROLLING_MAD, window=60, min_samples=30, ddof=1),
        source="",
        sub_category=sub_category,
        unit=day_spec.unit if day_spec else "",
        native_frequency=day_spec.native_frequency if day_spec else "unregistered",
        input_schema={
            "panel_sub_category": sub_category,
            "panel_metric_name": metric_name,
            "factor_name": factor_name,
            **aggregation_schema,
        },
        usage_scope=USAGE_VISUAL_ONLY,
    )
    return replace(fd, params_hash=compute_params_hash(fd))


# 模块级缓存：白名单不可变（展示/训练隔离：UI 不写注册表）
_REGISTRY: Optional[dict[str, FeatureDefinition]] = None
_FACTOR_INDEX: Optional[dict[tuple[str, str], list[str]]] = None  # (sub, metric) -> [fd_id]


def _build() -> tuple[dict[str, FeatureDefinition], dict[tuple[str, str], list[str]]]:
    registry: dict[str, FeatureDefinition] = {}
    index: dict[tuple[str, str], list[str]] = {}
    for entry in load_p0_metrics():
        sub, metric, factor_name, dim = entry[0], entry[1], entry[2], entry[3]
        for anchor in _anchors_for(factor_name):
            fd = _make_definition(sub, metric, factor_name, dim, anchor)
            registry[fd.feature_definition_id] = fd
            index.setdefault((sub, metric), []).append(fd.feature_definition_id)
    return registry, index


def _ensure() -> None:
    global _REGISTRY, _FACTOR_INDEX
    if _REGISTRY is None:
        _REGISTRY, _FACTOR_INDEX = _build()


def get(feature_definition_id: str) -> Optional[FeatureDefinition]:
    _ensure()
    return _REGISTRY.get(feature_definition_id)


def list_definitions(
    asset_class: Optional[str] = None,
    realization_id: Optional[str] = None,
    dimension: Optional[str] = None,
) -> list[FeatureDefinition]:
    _ensure()
    out = []
    for fd in _REGISTRY.values():
        if asset_class and fd.asset_class != asset_class:
            continue
        if realization_id and fd.realization_id != realization_id:
            continue
        if dimension and fd.feature_family != dimension:
            continue
        out.append(fd)
    return out


def definitions_for_factor(sub_category: str, metric_name: str) -> list[FeatureDefinition]:
    """返回该 (sub_category, metric_name) 因子的所有注册定义。"""
    _ensure()
    ids = _FACTOR_INDEX.get((sub_category, metric_name), [])
    return [_REGISTRY[i] for i in ids]


def all_definition_ids() -> list[str]:
    _ensure()
    return list(_REGISTRY.keys())


def reset_cache_for_tests() -> None:
    """仅测试用：清空缓存强制重建（验证可复现性）。"""
    global _REGISTRY, _FACTOR_INDEX
    _REGISTRY = None
    _FACTOR_INDEX = None
