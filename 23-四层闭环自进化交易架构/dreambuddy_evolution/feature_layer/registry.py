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

from . import asset_definitions as AD
from . import contracts as C
from . import processing_registry as PR
from .contracts import (
    ANCHOR_DYNAMIC,
    ANCHOR_STATISTICAL,
    ANCHOR_STRUCTURAL,
    USAGE_VISUAL_ONLY,
    AnchorSpec,
    FeatureDefinition,
    ScaleSpec,
    compute_params_hash,
)
from .day_agg_registry import get_day_aggregation
from .panel_extra_factors import PANEL_EXTRA_FACTOR_METRICS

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
    # C2 扩容（2026-12-12）：有明确经济平衡点的快照因子
    "opt_put_call_oi_ratio": 1.0,  # put/call 平价轴
    "smart_buy_tx_ratio": 0.5,  # 买卖笔数均衡
    "social_sentiment_breadth": 0.5,  # 情绪中性（半数看多）
    # 多资产类别（SPEC-20261216 P0-C）：净持仓零轴 / 期限结构平水
    "gold_cot_noncomm_net": 0.0,
    "copper_cot_noncomm_net": 0.0,
    "wti_cot_noncomm_net": 0.0,
    "sp500_cot_noncomm_net": 0.0,
    "lme_copper_spread_3m_cash": 0.0,
    "cboe_index_pc_ratio": 1.0,
    "cboe_total_pc_ratio": 1.0,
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


def load_panel_metrics() -> list[tuple]:
    """面板注册表全量清单：P0 + PANEL_EXTRA（后者只展示/健康，不进矩阵）。

    注意：这里调用的是模块级 ``load_p0_metrics``（而非捕获引用），
    以便 health_matrix 的 torch-free 打桩（R.load_p0_metrics = AST 路径）同时生效。
    """
    return list(load_p0_metrics()) + list(PANEL_EXTRA_FACTOR_METRICS)


def _anchors_for(factor_name: str, native_frequency: str) -> list[AnchorSpec]:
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
        expanding_min = 12 if native_frequency == "1M" else 26 if native_frequency == "1w" else 30
        anchors.append(
            AnchorSpec(
                anchor_type=ANCHOR_STATISTICAL,
                anchor_id="expanding_median",
                params={"kind": "expanding_median", "min_samples": expanding_min},
            )
        )
    return anchors


def _make_definition(
    sub_category: str,
    metric_name: str,
    factor_name: str,
    dimension: str,
    anchor: AnchorSpec,
    panel_extra: bool = False,
    *,
    asset_class: str = DEFAULT_ASSET_CLASS,
    realization_id: str = DEFAULT_REALIZATION_ID,
    source_kind: str = AD.SOURCE_OWN,
    candidate_eligible_override: Optional[bool] = None,
) -> FeatureDefinition:
    day_spec = get_day_aggregation(sub_category, metric_name)
    processing = PR.get_processing(factor_name)
    native_frequency = day_spec.native_frequency if day_spec else "unregistered"
    scale_window, scale_min = (
        (24, 12) if native_frequency == "1M" else (52, 26) if native_frequency == "1w" else (60, 30)
    )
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
    transform = C.TransformSpec(transform_type=C.TRANSFORM_IDENTITY)
    if anchor.anchor_type == ANCHOR_DYNAMIC:
        transform = C.TransformSpec(
            transform_type=processing.transform_type,
            window=scale_window if processing.transform_type == "detrend_causal" else 0,
            min_samples=scale_min if processing.transform_type == "detrend_causal" else 1,
            extra=dict(processing.transform_extra),
        )
    # 首期只有 crypto 定义沿用旧 id 格式（保持物化缓存与既有契约不变）；
    # 其他类别按 realization 命名空间，避免同名因子（us10y/vix 等公共分量）冲突。
    fd_prefix = "" if asset_class == DEFAULT_ASSET_CLASS else f"{realization_id}:"
    candidate_eligible = (
        candidate_eligible_override
        if candidate_eligible_override is not None
        else (False if panel_extra else anchor.anchor_type == ANCHOR_DYNAMIC)
    )
    fd = FeatureDefinition(
        feature_definition_id=f"{fd_prefix}{dimension}_{factor_name}_raw_{anchor.anchor_id}",
        feature_version="2",
        params_hash="",  # 下面回填
        asset_class=asset_class,
        realization_id=realization_id,
        metric_name=factor_name,
        feature_family=dimension,
        transform=transform,
        anchor=anchor,
        scale=ScaleSpec(
            scale_type=processing.scale_type,
            window=scale_window,
            min_samples=scale_min,
            ddof=1,
        ),
        source="",
        sub_category=sub_category,
        unit=day_spec.unit if day_spec else "",
        native_frequency=native_frequency,
        input_schema={
            "panel_sub_category": sub_category,
            "panel_metric_name": metric_name,
            "factor_name": factor_name,
            "feature_method_id": f"{processing.method_id}.{anchor.anchor_id}",
            "feature_role": processing.feature_role,
            "leader_asset": processing.leader_asset,
            "primary_endpoint": processing.primary_endpoint,
            "value_validation_status": "candidate_frozen",
            # 多资产新因子一律只展示：入训练须另起 SPEC + A/B（SPEC §1.2 第 4 条）。
            "source_kind": source_kind,
            "candidate_eligible": candidate_eligible,
            **aggregation_schema,
        },
        usage_scope=USAGE_VISUAL_ONLY,
    )
    return replace(fd, params_hash=compute_params_hash(fd))


# 模块级缓存：白名单不可变（展示/训练隔离：UI 不写注册表）
_REGISTRY: Optional[dict[str, FeatureDefinition]] = None
_FACTOR_INDEX: Optional[dict[tuple[str, str, str], list[str]]] = None  # (class, sub, metric)


def _build() -> tuple[dict[str, FeatureDefinition], dict[tuple[str, str, str], list[str]]]:
    registry: dict[str, FeatureDefinition] = {}
    index: dict[tuple[str, str, str], list[str]] = {}
    entries = [(entry, False) for entry in load_p0_metrics()] + [
        (entry, True) for entry in PANEL_EXTRA_FACTOR_METRICS
    ]
    for entry, panel_extra in entries:
        sub, metric, factor_name, dim = entry[0], entry[1], entry[2], entry[3]
        day_spec = get_day_aggregation(sub, metric)
        native_frequency = day_spec.native_frequency if day_spec else "unregistered"
        # C4 宏观日历 / C8 跨市场是公共分量（逐资产只估 beta），不是 crypto realization。
        source_kind = AD.SOURCE_PUBLIC if dim in {"C4", "C8"} else AD.SOURCE_OWN
        for anchor in _anchors_for(factor_name, native_frequency):
            fd = _make_definition(
                sub,
                metric,
                factor_name,
                dim,
                anchor,
                panel_extra=panel_extra,
                source_kind=source_kind,
            )
            registry[fd.feature_definition_id] = fd
            index.setdefault((DEFAULT_ASSET_CLASS, sub, metric), []).append(
                fd.feature_definition_id
            )

    # 非 crypto 类别：声明式矩阵 → 每因子按锚优先级出 1~3 个定义（与 crypto 同口径）。
    for asset_class in AD.SUPPORTED_ASSET_CLASSES:
        for decl in AD.definitions_for(asset_class):
            native_frequency = decl.native_frequency
            for anchor in _anchors_for(decl.factor_name, native_frequency):
                fd = _make_definition(
                    decl.sub_category,
                    decl.metric_name,
                    decl.factor_name,
                    decl.dimension,
                    anchor,
                    asset_class=asset_class,
                    realization_id=decl.realization_id,
                    source_kind=decl.source_kind,
                    candidate_eligible_override=False,
                )
                registry[fd.feature_definition_id] = fd
                index.setdefault((asset_class, decl.sub_category, decl.metric_name), []).append(
                    fd.feature_definition_id
                )
    return registry, index


def _ensure() -> None:
    global _REGISTRY, _FACTOR_INDEX
    if _REGISTRY is None:
        _REGISTRY, _FACTOR_INDEX = _build()


def get(feature_definition_id: str) -> Optional[FeatureDefinition]:
    _ensure()
    return _REGISTRY.get(feature_definition_id)


def list_definitions(
    asset_class: Optional[str] = DEFAULT_ASSET_CLASS,
    realization_id: Optional[str] = None,
    dimension: Optional[str] = None,
) -> list[FeatureDefinition]:
    """按类别列出定义；``asset_class=None`` 返回全部类别（审计用）。

    默认 crypto：健康矩阵 / 价值校验 / 训练侧都只消费 crypto 白名单，
    多资产新因子只服务八维展示，避免把 visual_only 定义漏进训练路径。
    """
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


def definitions_for_factor(
    sub_category: str,
    metric_name: str,
    asset_class: str = DEFAULT_ASSET_CLASS,
) -> list[FeatureDefinition]:
    """返回该类别下 (sub_category, metric_name) 因子的所有注册定义。"""
    _ensure()
    ids = _FACTOR_INDEX.get((asset_class, sub_category, metric_name), [])
    return [_REGISTRY[i] for i in ids]


def list_asset_classes() -> tuple[str, ...]:
    """首期可点亮类别（含 crypto）。"""
    return AD.SUPPORTED_ASSET_CLASSES


def all_definition_ids() -> list[str]:
    _ensure()
    return list(_REGISTRY.keys())


def reset_cache_for_tests() -> None:
    """仅测试用：清空缓存强制重建（验证可复现性）。"""
    global _REGISTRY, _FACTOR_INDEX
    _REGISTRY = None
    _FACTOR_INDEX = None
