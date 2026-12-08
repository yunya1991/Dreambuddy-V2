"""八维视觉投影：物化结果 → 前端可消费的 eight_dim payload。

设计决策（SPEC §0 / §5.4）：
  - eight_dim 作为 visual_overview payload 的**独立字段**，不混入现有 visuals 列表，
    避免干扰现有 VisualRenderer 渲染链；前端 EightDimBoard 专门消费本字段。
  - payload 只携带 feature_definition_id / anchor_id / 数值，**不携带窗口/阈值/公式**
    （展示/训练隔离）。
  - 缺失诚实：C6 / stablecoin 等样本不足或无数据 → status=unavailable + 原因，不补 0。
  - 首期每维每因子物化主锚（优先 dynamic ema20，其次 statistical expanding_median，
    最后 structural）；锚点切换留后续迭代。
  - 矩阵为市场级单列（crypto 面板数据不分 symbol），标注 market_level_proxy，
    不假装 per-symbol 差异。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from ..core.dimension_mapping import DIM_SPEC, EIGHT_DIMS  # torch-free 模块
from . import contracts as C
from . import materializer as M
from . import registry as R
from .contracts import (
    ANCHOR_DYNAMIC,
    ANCHOR_STATISTICAL,
    ANCHOR_STRUCTURAL,
    VisualProjection,
)

# 每因子主锚选择优先级
_PRIMARY_ANCHOR_PRIORITY = (ANCHOR_DYNAMIC, ANCHOR_STATISTICAL, ANCHOR_STRUCTURAL)


def _select_primary(definitions: list) -> Optional[C.FeatureDefinition]:
    by_type = {d.anchor.anchor_type: d for d in definitions}
    for atype in _PRIMARY_ANCHOR_PRIORITY:
        if atype in by_type:
            return by_type[atype]
    return definitions[0] if definitions else None


def _series_payload(points: list, max_points: int = 730) -> list[dict]:
    """MaterializedPoint → 前端精简序列（仅绘图必需字段）。

    物化仍全量（保证 latest/matrix 与 PIT 正确），这里只截断**展示**到最近
    max_points 个观测点，减小 payload；展示窗口 ≠ 计算窗口，不违反 PIT。
    """
    pts = points[-max_points:] if max_points and len(points) > max_points else points
    out = []
    for p in pts:
        out.append(
            {
                "t": p.t,
                "raw": p.raw_value,
                "anchor": p.anchor_value,
                "abs_dev": p.absolute_deviation,
                "dev": p.deviation,
                "pct": p.percentile,
                "status": p.status,
            }
        )
    return out


def _latest(points: list[C.MaterializedPoint]) -> Optional[dict]:
    for p in reversed(points):
        if p.observed_mask:
            return {
                "t": p.t,
                "raw": p.raw_value,
                "anchor": p.anchor_value,
                "dev": p.deviation,
                "pct": p.percentile,
                "status": p.status,
            }
    return None


def _panel_latest_timestamp(db_path: Path) -> int:
    """面板库最新观测时间戳（unix 秒），作为 eight_dim 默认 as_of。

    取 MAX(timestamp) 且上限为当前时刻（过滤未来脏数据）；查询失败/空库回退 time.time()。
    用真实最新数据时间戳而非调用时刻：① UI「数据截至」如实反映面板数据；② 缓存键稳定，
    避免每秒变化导致跨调用缓存永远 miss。
    """
    try:
        import sqlite3

        now = int(time.time())
        with sqlite3.connect(str(db_path)) as conn:
            row = conn.execute(
                "SELECT MAX(timestamp) FROM mm_metrics WHERE timestamp <= ?",
                (now,),
            ).fetchone()
        if row and row[0] is not None:
            return int(row[0])
    except Exception:
        pass
    return int(time.time())


def build_eight_dim_payload(
    db_path: Path,
    as_of: Optional[int] = None,
    symbols: Optional[list[str]] = None,
    min_visual_samples: int = M.DEFAULT_MIN_VISUAL_SAMPLES,
    snapshot_id: str = "",
) -> dict:
    """构建八维面板 payload（供 visual_overview 追加到响应，前端 EightDimBoard 消费）。

    as_of=None 时取面板库最新观测时间戳（见 _panel_latest_timestamp），既如实反映数据
    截至时点，又保持缓存键稳定；调用方传入 int 时按该时点做 PIT 截断。
    """
    if not snapshot_id:
        snapshot_id = f"eight_dim_{int(time.time())}"
    as_of = int(as_of) if as_of is not None else _panel_latest_timestamp(db_path)

    dimensions = []
    unavailable_notes = []
    for dim in EIGHT_DIMS:
        dim_defs = R.list_definitions(dimension=dim)
        factors = []
        seen: set[tuple[str, str]] = set()
        for fd in dim_defs:
            key = (fd.input_schema["panel_sub_category"], fd.input_schema["panel_metric_name"])
            if key in seen:
                continue
            seen.add(key)
            factor_name = fd.input_schema.get("factor_name", fd.metric_name)
            all_fds = R.definitions_for_factor(key[0], key[1])
            primary = _select_primary(all_fds)
            if primary is None:
                factors.append(
                    {
                        "factor_name": factor_name,
                        "feature_definition_id": None,
                        "anchor": None,
                        "n": 0,
                        "status": "unavailable",
                        "unavailable_reason": "no_definition",
                        "series": [],
                        "latest": None,
                        "available_anchors": [],
                    }
                )
                continue
            pts = M.materialize(
                db_path,
                primary,
                as_of=as_of,
                min_visual_samples=min_visual_samples,
                snapshot_id=snapshot_id,
            )
            available_anchors = [
                {
                    "type": d.anchor.anchor_type,
                    "id": d.anchor.anchor_id,
                    "feature_definition_id": d.feature_definition_id,
                }
                for d in all_fds
            ]
            if not pts:
                factors.append(
                    {
                        "factor_name": factor_name,
                        "feature_definition_id": primary.feature_definition_id,
                        "anchor": {
                            "type": primary.anchor.anchor_type,
                            "id": primary.anchor.anchor_id,
                        },
                        "n": 0,
                        "status": "unavailable",
                        "unavailable_reason": f"insufficient_or_no_data(<{min_visual_samples})",
                        "series": [],
                        "latest": None,
                        "available_anchors": available_anchors,
                    }
                )
                continue
            factors.append(
                {
                    "factor_name": factor_name,
                    "feature_definition_id": primary.feature_definition_id,
                    "anchor": {"type": primary.anchor.anchor_type, "id": primary.anchor.anchor_id},
                    "n": len(pts),
                    "status": "available",
                    "unavailable_reason": "",
                    "series": _series_payload(pts),
                    "latest": _latest(pts),
                    "available_anchors": available_anchors,
                }
            )
        avail = [f for f in factors if f["status"] == "available"]
        dim_status = "available" if avail else "unavailable"
        if dim_status == "unavailable":
            unavailable_notes.append(f"{dim} {DIM_SPEC[dim]['semantic']}：全部因子样本不足或无数据")
        dimensions.append(
            {
                "dimension": dim,
                "label": DIM_SPEC[dim]["semantic"],
                "status": dim_status,
                "factors": factors,
            }
        )

    matrix = _build_matrix(dimensions)
    table = _build_table(dimensions)
    payload = {
        "as_of": as_of,
        "snapshot_id": snapshot_id,
        "asset_scope": "crypto_market_level",  # 首期：市场级代理，不分 symbol
        "symbols": symbols or ["BTC"],
        "availability_basis": C.AVAILABILITY_BASIS_TIMESTAMP_EOD,
        "dimensions": dimensions,
        "matrix": matrix,
        "table": table,
        "unavailable": unavailable_notes,
        "state_layer": {"available": False, "reason": "Phase 1e 状态切换层未开放"},
    }
    return payload


def _build_matrix(dimensions: list[dict]) -> dict:
    rows = [d["dimension"] for d in dimensions]
    row_labels = [d["label"] for d in dimensions]
    values = []
    statuses = []
    for d in dimensions:
        avail = [f for f in d["factors"] if f["status"] == "available" and f.get("latest")]
        if not avail:
            values.append([None])
            statuses.append("unavailable")
            continue
        # 取该维第一个可用因子的最新 deviation 作为列代表
        f = avail[0]
        dev = f["latest"]["dev"] if f["latest"] else None
        values.append([dev])
        statuses.append("available")
    return {
        "title": "八维偏离热力（crypto 市场级代理）",
        "rows": rows,
        "row_labels": row_labels,
        "cols": ["crypto"],
        "col_labels": ["crypto 市场"],
        "values": values,
        "status": statuses,
        "value_unit": "robust_z_deviation",
        "market_level_proxy": True,
    }


def _build_table(dimensions: list[dict]) -> dict:
    columns = [
        "dimension",
        "factor",
        "anchor_type",
        "anchor_id",
        "n",
        "latest_dev",
        "latest_pct",
        "status",
    ]
    rows = []
    for d in dimensions:
        for f in d["factors"]:
            latest = f.get("latest") or {}
            rows.append(
                [
                    d["dimension"],
                    f["factor_name"],
                    (f.get("anchor") or {}).get("type"),
                    (f.get("anchor") or {}).get("id"),
                    f["n"],
                    latest.get("dev"),
                    latest.get("pct"),
                    f["status"],
                ]
            )
    return {"columns": columns, "rows": rows}


def assert_payload_isolation(payload: dict) -> list[str]:
    """展示/训练隔离断言：payload 不得携带窗口/阈值/公式字段。返回违规字段列表（应为空）。"""
    forbidden = {
        "window",
        "ddof",
        "threshold",
        "formula",
        "formula_version",
        "anchor_params",
        "scale_params",
        "transform_params",
    }
    violations = []

    def _scan(obj, path=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in forbidden and v not in (None, "", [], {}):
                    violations.append(f"{path}.{k}")
                _scan(v, f"{path}.{k}")
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                _scan(v, f"{path}[{i}]")

    _scan(payload)
    return violations


def build_visual_projections(payload: dict) -> list[VisualProjection]:
    """把 payload 中每个可用因子映射为 VisualProjection（供隔离校验 / 未来扩展）。"""
    projs = []
    for d in payload["dimensions"]:
        for f in d["factors"]:
            if not f.get("feature_definition_id"):
                continue
            projs.append(
                VisualProjection(
                    projection_id=f"vp-{f['feature_definition_id']}",
                    mode="realtime_vintage",
                    as_of=payload["as_of"],
                    snapshot_id=payload["snapshot_id"],
                    primary_feature_definition_id=f["feature_definition_id"],
                    visible_feature_definition_ids=[f["feature_definition_id"]],
                    selected_anchor_id=(f.get("anchor") or {}).get("id"),
                )
            )
    return projs
