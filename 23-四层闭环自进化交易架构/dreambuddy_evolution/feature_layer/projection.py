"""八维视觉投影：物化结果 → 前端可消费的 eight_dim payload。

设计决策（SPEC §0 / §5.4）：
  - eight_dim 作为 visual_overview payload 的**独立字段**，不混入现有 visuals 列表，
    避免干扰现有 VisualRenderer 渲染链；前端 EightDimBoard 专门消费本字段。
  - payload 携带绘图数值与 WP-R1 因子级血缘（单位、原生频率、覆盖、年龄、PIT 标记），
    不携带窗口/阈值/公式（展示/训练隔离）。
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

import numpy as np

from ..core.dimension_mapping import DIM_SPEC, EIGHT_DIMS  # torch-free 模块
from . import asset_definitions as AD
from . import contracts as C
from . import dimension_relations as DR
from . import factor_semantics as S
from . import force_layer as F
from . import group_competition as G
from . import macro_current as MC
from . import materializer as M
from . import price_context as PC
from . import price_relation as PR
from . import registry as R
from .contracts import (
    ANCHOR_DYNAMIC,
    ANCHOR_STATISTICAL,
    ANCHOR_STRUCTURAL,
    VisualProjection,
)
from .health_matrix import build_eight_dim_health_matrix  # noqa: F401  再导出，torch-free 健康矩阵

FORCE_POLICY = F.ForcePolicy()
DISPLAYABLE_STATUSES = frozenset({"available", "stale"})

# 每因子主锚选择优先级
_PRIMARY_ANCHOR_PRIORITY = (ANCHOR_DYNAMIC, ANCHOR_STATISTICAL, ANCHOR_STRUCTURAL)


def _select_primary(definitions: list) -> Optional[C.FeatureDefinition]:
    by_type = {d.anchor.anchor_type: d for d in definitions}
    for atype in _PRIMARY_ANCHOR_PRIORITY:
        if atype in by_type:
            return by_type[atype]
    return definitions[0] if definitions else None


def _empty_lineage() -> dict:
    return {
        "n_points": 0,
        "n_calendar_days": 0,
        "first": None,
        "last": None,
        "age_days": None,
        "native_frequency": None,
        "unit": "",
        "coverage_ratio": 0.0,
        "day_agg": None,
        "agg_semantic": None,
        "pit_unsafe": False,
    }


DEFAULT_SERIES_PAGE_LIMIT = 730


def _point_payload(p) -> dict:
    # NaN/inf → null（JSON 安全）：缺测日显示缺口，不补 0、不输出非法 JSON。
    return {
        "t": int(p.t),
        "raw": _f(p.raw_value),
        # 主图技术化序列（transform 后）；未通过价值验证时前端仍以 raw 为主图。
        "transformed": _f(p.transform_value),
        "anchor": _f(p.anchor_value),
        "abs_dev": _f(p.absolute_deviation),
        "dev": _f(p.deviation),
        "pct": _f(p.percentile),
        "status": p.status,
        # 金融语义方向（-1 空 / 0 中性 / 1 多）；由 factor_signal_by_day 按语义契约
        # 逐日计算后回填到展示页，缺省 null（不可定向/无规则），前端不重算。
        "dir": None,
        "signal": None,
    }


def _series_page(
    points: list,
    before: Optional[int] = None,
    start: Optional[int] = None,
    end: Optional[int] = None,
    limit: Optional[int] = DEFAULT_SERIES_PAGE_LIMIT,
) -> tuple[list[dict], dict]:
    """MaterializedPoint → 前端精简序列 + 分页元数据（WP-R3 完整时序契约）。

    物化仍全量（保证 latest/matrix 与 PIT 正确），这里只切出**展示页**；展示窗口
    ≠ 计算窗口，不违反 PIT。

    顺序固定 t 升序；同一 t 只保留最后一条（后写入物化优先）。过滤顺序
    start/end → before → limit 取最近 ``limit`` 个；``next_before`` 为页内最早 t，
    下一页传 ``before=next_before`` 向前翻页。``limit=None`` 返回完整序列（内部审计）。
    """
    seen: dict[int, object] = {}
    for p in sorted(points, key=lambda x: x.t):
        seen[int(p.t)] = p
    ordered = [seen[t] for t in sorted(seen)]
    if start is not None:
        ordered = [p for p in ordered if int(p.t) >= int(start)]
    if end is not None:
        ordered = [p for p in ordered if int(p.t) <= int(end)]
    if before is not None:
        ordered = [p for p in ordered if int(p.t) < int(before)]
    total = len(ordered)
    if limit is None:
        page = ordered
    else:
        page = ordered[-int(limit) :] if int(limit) > 0 else []
    has_more = len(page) < total
    meta = {
        "total_points": total,
        "returned_points": len(page),
        "has_more": has_more,
        "next_before": int(page[0].t) if page and has_more else None,
        "limit": None if limit is None else int(limit),
        "before": None if before is None else int(before),
        "start": None if start is None else int(start),
        "end": None if end is None else int(end),
    }
    return [_point_payload(p) for p in page], meta


def _empty_series_meta(
    as_of: int,
    snapshot_id: str,
    before: Optional[int],
    start: Optional[int],
    end: Optional[int],
    limit: Optional[int],
) -> dict:
    return {
        "total_points": 0,
        "returned_points": 0,
        "has_more": False,
        "next_before": None,
        "limit": None if limit is None else int(limit),
        "before": None if before is None else int(before),
        "start": None if start is None else int(start),
        "end": None if end is None else int(end),
        "as_of": int(as_of),
        "snapshot_id": snapshot_id,
    }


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


def _raw_percentiles(points: list[C.MaterializedPoint]) -> Optional[dict]:
    """因子 raw 的全局分位带（p10/p50/p90），供前端因子从图画尾部带。

    只在已物化的历史（t <= as_of）上计算，PIT 安全；样本不足返回 None。
    """
    vals = np.asarray(
        [p.raw_value for p in points if p.raw_value is not None and np.isfinite(p.raw_value)],
        dtype=float,
    )
    if vals.size < 30:
        return None
    q10, q50, q90 = np.percentile(vals, [10, 50, 90])
    return {
        "p10": _f(q10),
        "p50": _f(q50),
        "p90": _f(q90),
        "n": int(vals.size),
    }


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


def _semantics_payload(sem: Optional[S.FactorSemantics]) -> Optional[dict]:
    if sem is None:
        return None
    return {
        "display_name": sem.display_name,
        "force_axis": sem.force_axis,
        "direction_polarity": sem.direction_polarity,
        "level_polarity": sem.level_polarity,
        "extremum_reading": sem.extremum_reading,
        "force_channel": sem.force_channel,
        "competition_group": sem.competition_group,
        "parent_factor": sem.parent_factor or None,
        "leader_asset": sem.leader_asset,
        "direction_rule": sem.direction_rule,
        "level_direction_rule": sem.level_direction_rule,
        # 条件定向规则：前端展示「按语义直接定向」的依据（extreme_reversal/oi_price_quadrant）
        "conditional_rule": sem.conditional_rule,
    }


def _force_arrays(points: list[C.MaterializedPoint]) -> tuple[np.ndarray, np.ndarray]:
    vals = np.asarray(
        [p.raw_value if p.raw_value is not None else np.nan for p in points], dtype=float
    )
    ts = np.asarray([p.t for p in points], dtype=np.int64)
    return vals, ts


def _int_or_none(value) -> Optional[int]:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if not np.isfinite(out) else int(out)


def _f(value) -> Optional[float]:
    """float 化：None/NaN/inf → None（JSON 安全，前端显示缺口而非假值）。"""
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if np.isfinite(out) else None


def _force_point(ff: F.FactorForce, i: int) -> dict:
    return {
        "t": int(ff.timestamps[i]),
        "direction": _int_or_none(ff.direction[i]),
        "strength": _f(ff.strength[i]),
        "percentile": _f(ff.percentile[i]),
        "trajectory": str(ff.verdict[i]),
        "trajectory_multiplier": _f(ff.multiplier[i]),
        "va_modifier": _f(ff.va_modifier[i]),
        "force": _f(ff.force[i]),
    }


def _force_series_payload(ff: F.FactorForce, max_points: int = 730) -> list[dict]:
    n = ff.timestamps.size
    if n == 0:
        return []
    start = max(0, n - max_points)
    return [_force_point(ff, i) for i in range(start, n)]


def _latest_force(ff: F.FactorForce) -> Optional[dict]:
    idx = np.flatnonzero(ff.observed & np.isfinite(ff.percentile))
    if idx.size == 0:
        idx = np.flatnonzero(ff.observed)
    if idx.size == 0:
        return None
    i = int(idx[-1])
    point = _force_point(ff, i)
    point["duration"] = int(ff.duration[i])
    return point


def _competition_payload(
    ff: F.FactorForce, factor_name: str, allocation: F.ForceAllocation
) -> Optional[dict]:
    sem = ff.semantics
    if not sem.competition_group:
        return None
    key = G.competition_key(sem)
    alloc = allocation.allocations.get(key) if key else None
    weight = allocation.weight(factor_name)
    equal_weight = None
    excluded: list[str] = []
    applied = False
    insufficient = True
    stage = F.STAGE
    if alloc is not None:
        equal_weight = _f(alloc.equal_weights.get(factor_name))
        excluded = list(alloc.excluded)
        applied = bool(alloc.competition_applied)
        insufficient = bool(alloc.insufficient)
        stage = alloc.stage
    return {
        "group": sem.competition_group,
        "key": key,
        "leader_asset": sem.leader_asset,
        "weight": _f(weight),
        "equal_weight": equal_weight,
        "role": (
            "derivative"
            if sem.parent_factor
            else "observation_only" if sem.zero_weight else "primary"
        ),
        "parent_factor": sem.parent_factor or None,
        "sensitivity": _f(ff.sensitivity),
        "applied": applied,
        "insufficient": insufficient,
        "excluded": excluded,
        "stage": stage,
        "gate_passed": ff.gate_passed,
        "gate_reasons": list(ff.gate_reasons),
    }


def _force_payload(
    ff: Optional[F.FactorForce], factor_name: str, allocation: F.ForceAllocation
) -> Optional[dict]:
    if ff is None:
        return None
    latest = _latest_force(ff)
    competition = _competition_payload(ff, factor_name, allocation)
    weight = competition.get("weight") if competition else None
    weighted_force = None
    if weight == 0:
        # 同源派生项明确不贡献力量；即使自身统计强度尚未形成，加权结果也是 0。
        weighted_force = 0.0
    elif latest is not None:
        raw_force = latest.get("force")
        if raw_force is not None:
            weighted_force = raw_force if weight is None else _f(raw_force * weight)
    return {
        "available": ff.available,
        "reason": ff.reason,
        "sensitivity": _f(ff.sensitivity),
        "competition": competition,
        "weighted_force": weighted_force,
        "series": _force_series_payload(ff),
        "latest": latest,
    }


def _relation_payload(vals, ts, semantics, leader_close: dict[int, float]) -> Optional[dict]:
    """因子与龙头收益的领先/滞后关系；失败降级为 None，不阻塞主图。"""
    try:
        rel = PR.evaluate_price_relation(vals, ts, semantics=semantics, leader_close=leader_close)
    except Exception:
        return None
    return rel.payload()


def _research_payload(leader_close: dict[int, float], latest_t, research: bool):
    """研究模式的未来收益；live 恒为 None，避免未来信息泄漏。"""
    if not research or latest_t is None or not leader_close:
        return None
    day = int(latest_t) // PC.DAY_SECONDS
    return {
        "future_ret_7d": PR.future_log_return(leader_close, day, 7),
        "future_ret_30d": PR.future_log_return(leader_close, day, 30),
        "note": "retrospective_only",
    }


def build_eight_dim_payload(
    db_path: Path,
    as_of: Optional[int] = None,
    symbols: Optional[list[str]] = None,
    min_visual_samples: int = M.DEFAULT_MIN_VISUAL_SAMPLES,
    snapshot_id: str = "",
    force_dimensions: Optional[tuple[str, ...]] = None,
    research: bool = False,
    before: Optional[int] = None,
    start: Optional[int] = None,
    end: Optional[int] = None,
    limit: Optional[int] = DEFAULT_SERIES_PAGE_LIMIT,
    asset_class: str = AD.DEFAULT_ASSET_CLASS,
    asset: Optional[str] = None,
) -> dict:
    """构建八维面板 payload（供 visual_overview 追加到响应，前端 EightDimBoard 消费）。

    as_of=None 时取面板库最新观测时间戳（见 _panel_latest_timestamp），既如实反映数据
    截至时点，又保持缓存键稳定；调用方传入 int 时按该时点做 PIT 截断。

    除原始序列/锚/偏离外，逐因子附带 L1-L4 力量投影（语义、方向、强度、轨迹确认、
    组内竞赛权重、V/A 修正与合成力），全部由后端因果计算，前端只读。

    ``force_dimensions`` 是 G1 门控：只有列出的维度计算 force 与价格关系，其他维度
    ``force=null``；``None`` 表示全维度（兼容旧调用）。``research=True`` 才附加未来收益，
    live 固定不返回。

    多资产类别（SPEC-20261216 P0-C）：``asset_class``/``asset`` 选定「资产类别 → 类内
    标的」，只物化该类的定义；``asset_scope=f"{asset_class}:{asset}"``，矩阵列=该标的。
    每维带 ``source``（own/proxy/public）与 ``unavailable_reason``；``lighting`` 给出
    「own 可用维 ≥2」点亮门禁的判定，未达标类别由前端灰显。

    分页（WP-R3）：``before/start/end/limit`` 只切展示序列，物化仍全量；返回
    ``series_meta`` 与顶层 ``series_page``。跨页须回传首次 ``as_of/snapshot_id``，
    保证固定快照；``limit=None`` 返回完整序列（内部审计）。
    """
    if not AD.is_supported(asset_class):
        raise ValueError(f"unsupported asset_class: {asset_class}")
    requested_asset = (asset or "").strip().upper() or None
    # 首期只有龙头有 own 序列：类内其他成员回退龙头，并显式标注 requested ≠ asset，
    # 禁止「换名不换数」（如 XAG 面板显示 XAU 数据却标成 XAG）。
    asset_label = AD.realized_asset(asset_class, requested_asset)
    asset_fallback_reason = (
        ""
        if not requested_asset or requested_asset == asset_label
        else f"{requested_asset} 本类暂无 own 序列，已回退龙头 {asset_label}"
    )
    if not snapshot_id:
        snapshot_id = f"eight_dim_{int(time.time())}"
    as_of = int(as_of) if as_of is not None else _panel_latest_timestamp(db_path)
    force_dims = set(EIGHT_DIMS) if force_dimensions is None else set(force_dimensions)
    price_series = AD.price_series_for(asset_label)

    price_ctx = None
    leader_close: dict[int, float] = {}
    if force_dims:
        try:
            if price_series is not None:
                price_ctx = PC.load_price_context(
                    db_path,
                    as_of=as_of,
                    leader=price_series.sub_category,
                    metric_close=price_series.close_metric,
                    metric_open=price_series.open_metric or None,
                    metric_high=price_series.high_metric or None,
                    metric_low=price_series.low_metric or None,
                )
            if price_ctx is not None:
                leader_close = {
                    int(t) // PC.DAY_SECONDS: float(c)
                    for t, c in zip(price_ctx.timestamps, price_ctx.close, strict=True)
                    if np.isfinite(c) and float(c) > 0.0
                }
        except Exception:
            price_ctx = None

    # 敏感度端点必须与被估因子同类：无该资产价格时返回空，禁止用 BTC 收益代填。
    leader_returns = (
        F.load_leader_forward_returns(
            db_path,
            as_of=as_of,
            sub_category=price_series.sub_category,
            metric_name=price_series.close_metric,
            fallback=None,
        )
        if force_dims and price_series is not None
        else {}
    )
    # 条件定向只看过去收益；前瞻标签仅用于敏感度，禁止混用（否则偷看未来）。
    leader_past_returns = PR._log_return_by_day(leader_close) if leader_close else {}

    dimensions = []
    unavailable_notes = []
    factor_by_name: dict[str, dict] = {}
    force_by_name: dict[str, F.FactorForce] = {}
    dim_items: dict[str, list[tuple[str, str, object, object, object]]] = {}
    own_available_dims: list[str] = []
    for dim in EIGHT_DIMS:
        dim_defs = R.list_definitions(dimension=dim, asset_class=asset_class)
        factors = []
        seen: set[tuple[str, str]] = set()
        for fd in dim_defs:
            key = (fd.input_schema["panel_sub_category"], fd.input_schema["panel_metric_name"])
            if key in seen:
                continue
            seen.add(key)
            factor_name = fd.input_schema.get("factor_name", fd.metric_name)
            source_kind = fd.input_schema.get("source_kind", AD.SOURCE_OWN)
            sem = S.FACTOR_SEMANTICS.get(factor_name)
            all_fds = R.definitions_for_factor(key[0], key[1], asset_class=asset_class)
            primary = _select_primary(all_fds)
            if primary is None:
                factor = {
                    "factor_name": factor_name,
                    "display_name": sem.display_name if sem else factor_name,
                    "source_kind": source_kind,
                    "feature_definition_id": None,
                    "anchor": None,
                    "n": 0,
                    "status": "unavailable",
                    "unavailable_reason": "no_definition",
                    "series": [],
                    "series_meta": _empty_series_meta(
                        as_of, snapshot_id, before, start, end, limit
                    ),
                    "latest": None,
                    "current_assessment": None,
                    "available_anchors": [],
                    "semantics": _semantics_payload(sem),
                    "force": None,
                    "price_relation": None,
                    "research": None,
                    "raw_percentiles": None,
                    "feature_method_id": None,
                    "feature_role": None,
                    "leader_asset": None,
                    "value_validation_status": None,
                    **_empty_lineage(),
                }
                factors.append(factor)
                factor_by_name[factor_name] = factor
                continue
            result = M.materialize_with_metadata(
                db_path,
                primary,
                as_of=as_of,
                min_visual_samples=min_visual_samples,
                snapshot_id=snapshot_id,
                display_mode=True,
            )
            available_anchors = [
                {
                    "type": d.anchor.anchor_type,
                    "id": d.anchor.anchor_id,
                    "feature_definition_id": d.feature_definition_id,
                }
                for d in all_fds
            ]
            status = result.metadata["status"]
            pts = [] if status == C.STATUS_UNAVAILABLE else result.points
            lineage = {
                k: v
                for k, v in result.metadata.items()
                if k not in {"status", "unavailable_reason"}
            }
            series, series_meta = _series_page(
                pts, before=before, start=start, end=end, limit=limit
            )
            series_meta["as_of"] = int(as_of)
            series_meta["snapshot_id"] = snapshot_id
            current_assessment = None
            if dim == "C4":
                try:
                    current_assessment = MC.load_current_assessment(
                        db_path, factor_name, as_of=as_of, display_mode=True
                    )
                except Exception:
                    current_assessment = None
            factor = {
                "factor_name": factor_name,
                "display_name": sem.display_name if sem else factor_name,
                "source_kind": source_kind,
                "feature_definition_id": primary.feature_definition_id,
                "anchor": {"type": primary.anchor.anchor_type, "id": primary.anchor.anchor_id},
                "n": result.metadata["n_points"],
                "status": status,
                "unavailable_reason": result.metadata["unavailable_reason"],
                "series": series,
                "series_meta": series_meta,
                "latest": _latest(pts),
                "current_assessment": current_assessment,
                "available_anchors": available_anchors,
                "semantics": _semantics_payload(sem),
                "force": None,
                "price_relation": None,
                "research": None,
                "raw_percentiles": _raw_percentiles(pts),
                "feature_method_id": result.metadata.get("feature_method_id"),
                "feature_role": result.metadata.get("feature_role"),
                "leader_asset": result.metadata.get("leader_asset"),
                "value_validation_status": result.metadata.get(
                    "value_validation_status", "candidate_frozen"
                ),
                **lineage,
            }
            factors.append(factor)
            factor_by_name[factor_name] = factor
            if sem is not None and status in DISPLAYABLE_STATUSES and pts:
                vals, ts = _force_arrays(pts)
                # 逐点方向：按金融语义契约直接给出（conditional 走区间规则），
                # 只回填到展示页 series，不改物化/偏离计算。
                try:
                    signal_by_day = DR.factor_signal_by_day(vals, ts, sem, leader_close)
                except Exception:
                    signal_by_day = {}
                if signal_by_day:
                    for point in factor["series"]:
                        value = signal_by_day.get(int(point["t"]) // PC.DAY_SECONDS)
                        if value is not None:
                            point["dir"] = 1 if value > 0 else (-1 if value < 0 else 0)
                            point["signal"] = _f(value)
                # 维度内关系/维度力量覆盖全部八维（不只 force_scope），但只有
                # force_dims 才计算逐因子 force（保持 G1 门控口径）。
                dim_items.setdefault(dim, []).append((factor_name, sem.display_name, vals, ts, sem))
                if dim in force_dims:
                    force_by_name[factor_name] = F.evaluate_factor_force(
                        vals,
                        ts,
                        semantics=sem,
                        native_frequency=result.metadata.get("native_frequency")
                        or primary.native_frequency,
                        agg_semantic=result.metadata.get("agg_semantic"),
                        metadata=result.metadata,
                        leader_returns=leader_returns,
                        # 条件定向（OI 四象限）只能用已实现的过去收益，不能用前瞻标签
                        leader_past_returns=leader_past_returns,
                        policy=FORCE_POLICY,
                    )
                    factor["price_relation"] = _relation_payload(vals, ts, sem, leader_close)
        avail = [f for f in factors if f["status"] in DISPLAYABLE_STATUSES]
        dim_status = "available" if avail else "unavailable"
        source_mix: dict[str, int] = {}
        for f in factors:
            kind = f.get("source_kind") or AD.SOURCE_OWN
            source_mix[kind] = source_mix.get(kind, 0) + 1
        # 维度来源优先反映「当前真正有数据」的等级（own→proxy→public）；
        # 全部不可用时回退到声明等级，让缺失原因与来源同时可读。
        avail_sources = {f.get("source_kind") or AD.SOURCE_OWN for f in avail}
        dim_source = next((k for k in AD.SOURCE_KINDS if k in avail_sources), "") or next(
            (k for k in AD.SOURCE_KINDS if source_mix.get(k)), ""
        )
        gap_reason = AD.dimension_gap(asset_class, dim)
        unavailable_reason = ""
        if dim_status == "unavailable":
            unavailable_reason = gap_reason or (
                "全部因子样本不足或无数据" if factors else "本类该维未注册因子"
            )
            unavailable_notes.append(f"{dim} {DIM_SPEC[dim]['semantic']}：{unavailable_reason}")
        if any(
            f["status"] in DISPLAYABLE_STATUSES and f.get("source_kind") != AD.SOURCE_PUBLIC
            for f in factors
        ):
            own_available_dims.append(dim)
        dimensions.append(
            {
                "dimension": dim,
                "label": DIM_SPEC[dim]["semantic"],
                "status": dim_status,
                "source": dim_source,
                "source_mix": source_mix,
                "unavailable_reason": unavailable_reason,
                "factors": factors,
            }
        )

    allocation = F.allocate_force_weights(force_by_name, FORCE_POLICY)
    for name, factor in factor_by_name.items():
        factor["force"] = _force_payload(force_by_name.get(name), name, allocation)
        factor["research"] = _research_payload(
            leader_close, (factor.get("latest") or {}).get("t"), research
        )

    class_label = AD.asset_class_spec(asset_class).label
    matrix = _build_matrix(
        dimensions, asset_class=asset_class, asset=asset_label, label=class_label
    )
    table = _build_table(dimensions)
    intra_relations = {
        dim: DR.intra_dimension_relations(items)
        for dim, items in dim_items.items()
        if len(items) >= 2
    }
    dimension_price = DR.dimension_price_relations(dim_items, leader_close)
    required_own_dims = 2
    lit = len(own_available_dims) >= required_own_dims
    payload = {
        "as_of": as_of,
        "snapshot_id": snapshot_id,
        "series_page": {
            "as_of": as_of,
            "snapshot_id": snapshot_id,
            "before": None if before is None else int(before),
            "start": None if start is None else int(start),
            "end": None if end is None else int(end),
            "limit": None if limit is None else int(limit),
        },
        # 资产类别是一等公民：面板按 (类别, 标的) 分键，禁止跨类代填。
        "asset_class": asset_class,
        "asset": asset_label,
        "requested_asset": requested_asset or asset_label,
        "asset_fallback_reason": asset_fallback_reason,
        "asset_label": class_label,
        "asset_scope": f"{asset_class}:{asset_label}",
        "asset_classes": AD.asset_class_payload(),
        "lighting": {
            "lit": lit,
            "own_available_dimensions": own_available_dims,
            "required": required_own_dims,
            "reason": (
                ""
                if lit
                else f"本类 own 可用维 {len(own_available_dims)} < {required_own_dims}：回填中/源未接"
            ),
        },
        "symbols": [asset_label] if asset_label else (symbols or ["BTC"]),
        "availability_basis": C.AVAILABILITY_BASIS_TIMESTAMP_EOD,
        "dimensions": dimensions,
        "matrix": matrix,
        "table": table,
        "unavailable": unavailable_notes,
        "state_layer": {"available": False, "reason": "Phase 1e 状态切换层未开放"},
        "price_context": PC.price_context_payload(price_ctx) if price_ctx is not None else None,
        # 维度内因子两两关系（替代「维度内因子 vs 价格」的错位语义）。
        "intra_dimension_relations": intra_relations,
        # 各维归一化力量（因子方向信号 z 等权均值）× 价格。
        "dimension_price_relations": dimension_price,
        "force_scope": {
            "dimensions": sorted(force_dims),
            "research": bool(research),
            "as_of": as_of,
        },
        "force_layers": {
            "stage": F.STAGE,
            "layers": [
                "semantics",
                "trajectory",
                "history_strength",
                "group_competition",
                "va_modifier",
            ],
            "semantics_hash": S.semantics_hash()[:16],
            "competition_protocol": F.PROTOCOL,
        },
    }
    return payload


def _latest_direction(factor: dict) -> int | None:
    """最新方向：C4 当下语义优先，其余沿用力量/历史语义方向。"""
    return MC.latest_direction(factor)


def _build_matrix(
    dimensions: list[dict],
    *,
    asset_class: str = AD.DEFAULT_ASSET_CLASS,
    asset: str = "BTC",
    label: str = "加密",
) -> dict:
    rows = [d["dimension"] for d in dimensions]
    row_labels = [d["label"] for d in dimensions]
    values = []
    statuses = []
    for d in dimensions:
        avail = [f for f in d["factors"] if f["status"] in DISPLAYABLE_STATUSES and f.get("latest")]
        if not avail:
            values.append([None])
            statuses.append("unavailable")
            continue
        # 取该维第一个可用因子的最新 deviation 作为列代表
        f = avail[0]
        dev = f["latest"]["dev"] if f["latest"] else None
        values.append([dev])
        statuses.append("available")
    row_directions = []
    for d in dimensions:
        avail = [f for f in d["factors"] if f["status"] in DISPLAYABLE_STATUSES]
        row_directions.append(_latest_direction(avail[0]) if avail else None)
    return {
        "title": f"八维偏离热力（{label} · {asset}）",
        "rows": rows,
        "row_labels": row_labels,
        "row_directions": row_directions,
        "row_sources": [d.get("source", "") for d in dimensions],
        "cols": [asset],
        "col_labels": [f"{label} {asset}"],
        "values": values,
        "status": statuses,
        "value_unit": "robust_z_deviation",
        # crypto 仍为市场级代理（BTC 全市场口径）；其他类别是龙头自身的 own 序列。
        "market_level_proxy": asset_class == AD.DEFAULT_ASSET_CLASS,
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
        "latest_dir",
        "latest_force",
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
                    _latest_direction(f),
                    ((f.get("force") or {}).get("latest") or {}).get("force"),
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
