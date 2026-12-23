"""aux_context — 四维辅证统一入口（SPEC-29 §3.2 / §3.3 / §3.4 / §3.6）。

定位（硬边界，违反即评审否决）：
    四维辅证只调「幅度预测的采信与置信」，**永不产生方向**。技术/广度/微观输出
    ``support ∈ [0,1]``（对「本次事件将出现**大幅**波动」的支持度，0.5 = 中性/不可判断）；
    宏观维按 SPEC §3.3「宏观语义修正」**不输出 support**，只输出单向收紧乘数
    ``tighten_mult ∈ (0,1]``，作用于 ``p_final = p_aux × tighten_mult``，永不抬高置信。

四维 provider（复用既有实现，不新造特征路径）：
    tech    → ``micro_features.MicroFeatureBuilder``（桶级日线特征，严格 as_of）；
              **分位 rank 映射**（2026-12-23 由 v0 先验线性公式改为 rank，依据：消融中
              A1 仅 1/4 窗为正、均值 +0.47pp，先验线性加权无增量）：日频
              ``raw = 0.5·clip(|ma200_dist|/0.1) + 0.5·clip(|atr_compress−1|/0.3)``
              （``mv_volume_ratio`` 可用时并入 |ratio−1|/0.5 项并归一化；核心两项按权重
              归一，纯收盘价桶无 ATR 时只靠 ``ma200_dist`` 一项），
              ``support = #{过去 120 个交易日 raw ≤ 当日 raw} / n``；n < 20 → 降级
    breadth → ``cross_asset_aggregates.compute``（support 只取 ``ev_x_breadth``；
              ``ev_x_matrix_corr`` / ``ev_x_ret60`` 等只进 detail）
    macro   → 40 ``macro_constraint.json``（存在且 state 可识别时按 state 映射）/ 否则
              ``macro_dal_context.MacroDalContext`` 的 fedwatch + DFII10 幅度映射
    micro   → ``dal_features.DalFeatureBuilder``（仅 crypto_l1l2）

环境开关（SPEC §3.6 双侧同开关：训练与生产必须同时开/关）：
    ``AUX_DIM_MICRO_ENABLED`` / ``AUX_DIM_MACRO_ENABLED`` 默认均为 ``0``；关闭时该维
    ``available=false`` 且 ``degraded="not_enabled"``（原因写在 ``detail.reason``）。

硬约束：
    * 严格 as_of：只用 ``ts <= as_of`` 的数据（``bisect_right`` 截断），
      ``detail.n_truncated`` 记录被丢弃的观测数；
    * 缺失/不可用 → ``available=false`` + ``support=0.5``，且**不计入** ``available_n``；
    * 任何 provider 异常一律 FAIL-OPEN（该维降级），不向调用方抛出；
    * 纯计算：不写盘、不联网、不改既有模块；只读 19 DAL 与跨域 JSON 产物。
"""

from __future__ import annotations

import json
import os
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from .cross_asset_aggregates import compute as cross_asset_compute
from .dal_features import POSITIONING_BUCKETS, DalFeatureBuilder
from .macro_dal_context import MacroDalContext
from .micro_features import MicroFeatureBuilder

__all__ = [
    "AUX_DIMS",
    "DEFAULT_PROVIDERS",
    "AuxProvider",
    "BreadthProvider",
    "MacroProvider",
    "MicroProvider",
    "TechProvider",
    "aux_context",
]

# 维度顺序即输出顺序（下游按此顺序拼接特征列，禁止插入）。
AUX_DIMS: tuple[str, ...] = ("tech", "breadth", "macro", "micro")

# SPEC §3.3（2026-12-23 改）：技术维走**分位 rank** 映射，不再用 v0 先验线性加权。
# 日频 raw 只表达「异常/扩张程度」（0 = 常态、1 = 满幅），再取过去 120 交易日的分位排名，
# 使 support 与「历史上此刻有多异常」可比（先验线性加权在同一桶内近似常数，无增量）。
_RANK_WINDOW = 120  # 过去 N 个交易日（日频 raw 观测，严格 ts ≤ as_of）
_RANK_MIN_N = 20  # 窗口观测数下限，不足即 degraded="insufficient_n"
_TECH_W_MA200 = 0.5
_TECH_W_ATR = 0.5
_TECH_W_VOLUME = 0.10  # v0 相对权重（0.10 对 0.25/0.25）折算到 0.5 基准
_MA200_SCALE = 0.10  # 偏离 MA200 ±10% 视为满幅
_ATR_SCALE = 0.30  # ATR5/ATR20 偏离 1 达 ±0.3 视为满幅
_VOLUME_SCALE = 0.50  # 量比偏离 1 达 ±0.5 视为满幅（SPEC 未给尺度，v0 取该值）
_W_FUNDING = 0.25
_W_OI = 0.25
_FUNDING_SCALE = 2.0  # funding z 达 ±2 视为满幅
_OI_SCALE = 0.20  # OI 7d 变化达 ±20% 视为满幅

# 40 macro_constraint.json 的 state → 单向收紧乘数（SPEC §3.3 硬映射）。
_MACRO_STATE_MULT: dict[str, float] = {
    "risk_on": 1.0,
    "neutral": 0.9,
    "defensive": 0.8,
    "risk_off": 0.6,
}
# 19 DAL 兜底：|变化| 越大 → mult 越低，最差与 risk_off 同地板 0.6。
_PROB_SCALE = 0.20  # fedwatch prob_change_7d 达 ±20pp 视为满幅
_RATE_SCALE_BP = 50.0  # DFII10 5 日变化达 ±50bp 视为满幅
_MACRO_W_PROB = 0.25
_MACRO_W_RATE = 0.15
_MACRO_MULT_FLOOR = 0.60

DEFAULT_MACRO_CONSTRAINT_PATH = (
    Path(__file__).resolve().parents[2] / "40-周期神经网络系统" / "macro_constraint.json"
)

NEUTRAL_SUPPORT = 0.5
_NO_TIGHTEN = 1.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _as_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):  # NaN / inf
        return default
    return number


def _parse_ts(value: Any) -> datetime | None:
    """把 as_of 归一为带时区 datetime；无法解析返回 None（由调用方降级）。"""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value is None or value == "":
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _env_enabled(name: str) -> bool:
    """环境开关：缺省/空/0/false/off 均视为关闭（默认关闭是硬约束）。"""
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return False
    return str(raw).strip().lower() not in {"0", "false", "off", "no"}


def _weighted_support(terms: Sequence[tuple[float, float]]) -> float:
    """把 [(权重, 子项 ∈[-1,1])] 归一为 [0,1]；子项缺失即不传，权重按比例归一。"""
    total = sum(weight for weight, _ in terms)
    if total <= 0:
        return NEUTRAL_SUPPORT
    blended = sum(weight * value for weight, value in terms) / total
    return _clamp(NEUTRAL_SUPPORT + NEUTRAL_SUPPORT * blended, 0.0, 1.0)


# ----------------------------------------------------------------------
# provider 协议
# ----------------------------------------------------------------------
class AuxProvider(Protocol):
    """单维 provider 协议；缺某维不实现也能跑（该维由默认 provider 兜底降级）。"""

    name: str

    def support(
        self, bucket: str, as_of: datetime, context: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """返回 {available, support, tighten_mult, degraded, source, as_of, detail}。"""
        ...


def _closes_from_bars(bars: Sequence[Any] | None) -> list[tuple[datetime, float]]:
    """把 bar 序列投影为 (ts, close)，供 ``cross_asset_aggregates`` 使用。

    兼容完整 bar ``(ts, o, h, l, c, v)`` 与最简 ``(ts, close)``；非有限价一律丢弃。
    """
    rows: list[tuple[datetime, float]] = []
    for bar in bars or ():
        if not isinstance(bar, (tuple, list)) or len(bar) < 2:
            continue
        moment = _parse_ts(bar[0])
        if moment is None:
            continue
        raw = bar[4] if len(bar) >= 5 else bar[1]
        try:
            close = float(raw)
        except (TypeError, ValueError):
            continue
        if close > 0:
            rows.append((moment, close))
    rows.sort(key=lambda item: item[0])
    return rows


def _count_truncated(bars: Sequence[Any] | None, moment: datetime) -> int:
    """统计 as_of 之后（被丢弃）的观测数，供 §3.4 ``detail.n_truncated`` 审计。"""
    times = []
    for bar in bars or ():
        if isinstance(bar, (tuple, list)) and bar:
            moment_bar = _parse_ts(bar[0])
            if moment_bar is not None:
                times.append(moment_bar)
    times.sort()
    return len(times) - bisect_right(times, moment)


def _tech_raw(values: Mapping[str, float], provided: set[str]) -> float | None:
    """单日 raw 异常度 ∈[0,1]（SPEC §3.3 rank 映射的分子）。

    子项缺失按权重归一（沿用 v0「不补值」口径）：``mv_atr_compress`` 需要 OHLC，纯收盘价
    桶（fx/us_index/energy 等）只有 ``mv_ma200_dist``，若强制两项齐全会把这些桶整维判死。
    但核心项（``ma200_dist`` / ``atr_compress``）**至少要有 1 项**才算出 raw——量能项是辅助，
    单靠量比的日子不进窗口（否则同一窗口会混两种尺度的 raw）。
    """
    core: list[tuple[float, float]] = []
    if "mv_ma200_dist" in provided:
        core.append((_TECH_W_MA200, min(1.0, abs(values["mv_ma200_dist"]) / _MA200_SCALE)))
    if "mv_atr_compress" in provided:
        core.append((_TECH_W_ATR, min(1.0, abs(values["mv_atr_compress"] - 1.0) / _ATR_SCALE)))
    if not core:
        return None
    terms = list(core)
    if "mv_volume_ratio" in provided:
        terms.append(
            (
                _TECH_W_VOLUME,
                min(1.0, abs(values["mv_volume_ratio"] - 1.0) / _VOLUME_SCALE),
            )
        )
    total = sum(weight for weight, _ in terms)
    if total <= 0:
        return None
    return sum(weight * value for weight, value in terms) / total


def _bars_signature(bucket: str, bars: Sequence[Any]) -> tuple[Any, ...] | None:
    """bar 内容签名（同内容复用日频 raw 序列）；不可哈希时返回 None（放弃缓存）。"""
    try:
        return (bucket, len(bars), hash(tuple(tuple(bar) for bar in bars)))
    except TypeError:
        return None


class TechProvider:
    """技术维：桶级异常/扩张状态 → 过去 120 交易日 raw 的**分位 rank**（SPEC §3.3）。

    日频 raw 序列每桶只算**一次**（按 bar 内容签名缓存），逐 as_of 用 ``bisect_right``
    取尾部窗口算 rank，**不**在每次调用时重算历史（物化时同桶不同小时键会反复调用）。
    """

    name = "tech"

    def __init__(self) -> None:
        self._series: dict[tuple[Any, ...], tuple[list[datetime], list[float]]] = {}

    def _daily_raw(self, bucket: str, bars: Sequence[Any]) -> tuple[list[datetime], list[float]]:
        """桶级日频 raw 序列（``(times, raws)``，按时间升序，只保留可算日）。"""
        key = _bars_signature(bucket, bars)
        if key is not None:
            cached = self._series.get(key)
            if cached is not None:
                return cached
        times: list[datetime] = []
        raws: list[float] = []
        moments = sorted(
            {
                moment
                for moment in (
                    _parse_ts(bar[0]) for bar in bars if isinstance(bar, (tuple, list)) and bar
                )
                if moment is not None
            }
        )
        if moments:
            builder = MicroFeatureBuilder({bucket: list(bars)})
            for moment in moments:
                values, provided = builder.features_with_provenance(bucket, moment)
                raw = _tech_raw(values, provided)
                if raw is None:
                    continue
                times.append(moment)
                raws.append(raw)
        if key is not None:
            self._series[key] = (times, raws)
        return times, raws

    def support(
        self, bucket: str, as_of: datetime, context: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        builder: MicroFeatureBuilder = context["micro_builder"]
        values, provided = builder.features_with_provenance(bucket, as_of)
        bars = (context.get("bars_by_bucket") or {}).get(str(bucket)) or ()
        times, raws = self._daily_raw(str(bucket), bars)

        end = bisect_right(times, as_of)
        start = max(0, end - _RANK_WINDOW)
        window = raws[start:end]
        missing = [
            name
            for name in ("mv_ma200_dist", "mv_atr_compress", "mv_volume_ratio")
            if name not in provided
        ]
        used = [
            name
            for name in ("mv_ma200_dist", "mv_atr_compress", "mv_volume_ratio")
            if name in provided
        ]
        detail = {
            "values": dict(values),
            "used_terms": used,
            "missing_terms": missing,
            "available_n_features": int(values.get("mv_available_n", 0.0)),
            "n_bars": len(bars),
            "n_truncated": _count_truncated(bars, as_of),
            "rank_window": _RANK_WINDOW,
            "rank_min_n": _RANK_MIN_N,
            "window_n": len(window),
            "window_start": times[start].isoformat() if window else None,
            "window_end": times[end - 1].isoformat() if window else None,
            "raw": None,
            "rank": None,
        }
        if not window:
            return {
                "available": False,
                "degraded": "no_series",
                "source": "29/micro_features",
                "detail": detail,
            }
        current = window[-1]
        detail["raw"] = round(float(current), 6)
        if len(window) < _RANK_MIN_N:
            return {
                "available": False,
                "degraded": "insufficient_n",
                "source": "29/micro_features",
                "detail": detail,
            }
        rank = sum(1 for value in window if value <= current) / float(len(window))
        detail["rank"] = round(float(rank), 6)
        return {
            "available": True,
            "support": _clamp(rank, 0.0, 1.0),
            "degraded": "",
            "source": "29/micro_features",
            "detail": detail,
        }


class BreadthProvider:
    """广度维：全市场同向程度（``support = |ev_x_breadth − 0.5| · 2``）。"""

    name = "breadth"

    def support(
        self, bucket: str, as_of: datetime, context: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        bars_by_bucket: Mapping[str, Sequence[Any]] = context.get("bars_by_bucket") or {}
        closes_by_bucket = {
            str(name): _closes_from_bars(rows) for name, rows in bars_by_bucket.items()
        }
        values, reasons = cross_asset_compute(bucket, as_of, closes_by_bucket)
        n_truncated = sum(_count_truncated(rows, as_of) for rows in bars_by_bucket.values())
        detail = {
            "breadth": values.get("ev_x_breadth"),
            "n_buckets": sum(1 for closes in closes_by_bucket.values() if len(closes) >= 2),
            "reasons": dict(reasons),
            "cross_agg": dict(values),
            "n_truncated": n_truncated,
        }
        if "*" in reasons:
            return {
                "available": False,
                "degraded": "insufficient_n",
                "source": "29/cross_asset_aggregates",
                "detail": detail,
            }
        breadth = _clamp(_as_float(values.get("ev_x_breadth"), NEUTRAL_SUPPORT), 0.0, 1.0)
        return {
            "available": True,
            "support": _clamp(abs(breadth - NEUTRAL_SUPPORT) * 2.0, 0.0, 1.0),
            "degraded": "",
            "source": "29/cross_asset_aggregates",
            "detail": detail,
        }


def _load_macro_product(source: Any, moment: datetime) -> dict[str, Any] | None:
    """取 40 宏观约束产物：Mapping 直接使用，路径/缺省读 JSON；不满足 as_of 视为缺失。"""
    product: Any = source
    if isinstance(source, (str, Path)):
        product = _read_json(Path(source))
    elif source is None:
        product = _read_json(DEFAULT_MACRO_CONSTRAINT_PATH)
    if not isinstance(product, Mapping):
        return None
    data = dict(product)
    product_as_of = _parse_ts(data.get("as_of") or data.get("asof") or data.get("updated_at"))
    if product_as_of is not None and product_as_of > moment:
        return None  # 未来产物不可见（严格 as_of）
    return data


def _read_json(path: Path) -> Any:
    try:
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class _AsOfMacroDalContext(MacroDalContext):
    """父类只有 ``now_fn`` 没有上界，这里补一层 as_of 上界截断（严格 PIT）。"""

    def _series(
        self, sub_category: str, metric_name: str, since: datetime
    ) -> list[tuple[float, float]]:
        points = super()._series(sub_category, metric_name, since)
        limit = self.now_fn().timestamp()
        return [point for point in points if point[0] <= limit]


class MacroProvider:
    """宏观维：只用 ``tighten_mult``（单向收紧），不参与 support 的双向投票。"""

    name = "macro"

    def support(
        self, bucket: str, as_of: datetime, context: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if not _env_enabled("AUX_DIM_MACRO_ENABLED"):
            return {
                "available": False,
                "degraded": "not_enabled",
                "source": "env",
                "detail": {"reason": "AUX_DIM_MACRO_ENABLED=0（双侧同开关）"},
            }
        source = context.get("macro")
        if not callable(source):
            product = _load_macro_product(source, as_of)
            mapped = _mult_from_product(product)
            if mapped is not None:
                mult, state = mapped
                return {
                    "available": True,
                    "tighten_mult": mult,
                    "degraded": "",
                    "source": "40/macro_constraint.json",
                    "detail": {"state": state, "product_as_of": product.get("as_of")},
                }
            if source is not None:
                # 调用方显式注入了 40 产物但不可用：不越权改读其他源，直接标注缺口
                return {
                    "available": False,
                    "degraded": "no_macro_product",
                    "source": "40/macro_constraint.json",
                    "detail": {"product": dict(product) if product else None},
                }
        dal_out = self._dal_snapshot(source, as_of)
        mapped = _mult_from_dal(dal_out)
        if mapped is None:
            return {
                "available": False,
                "degraded": "no_macro_product",
                "source": "dal/fedwatch+DFII10",
                "detail": {"dal": dict(dal_out)},
            }
        mult, used = mapped
        return {
            "available": True,
            "tighten_mult": mult,
            "degraded": "",
            "source": "dal/fedwatch+DFII10",
            "detail": {"dal": dict(dal_out), "used_terms": used},
        }

    @staticmethod
    def _dal_snapshot(source: Any, as_of: datetime) -> dict[str, Any]:
        """调用 macro_dal_context（缺省构造严格 as_of 版本）；任何异常返回空字典。"""
        try:
            if callable(source):
                out = source()
            else:
                out = _AsOfMacroDalContext(now_fn=lambda: as_of)()
        except Exception:  # noqa: BLE001 — FAIL-OPEN：宏观缺数据不得阻塞其他维
            return {}
        return dict(out) if isinstance(out, Mapping) else {}


def _mult_from_product(product: Mapping[str, Any] | None) -> tuple[float, str] | None:
    """40 产物 state → 收紧乘数；state 不可识别或产物缺失返回 None。"""
    if not product:
        return None
    state = (
        str(product.get("state") or product.get("macro_state") or product.get("regime") or "")
        .strip()
        .lower()
    )
    mult = _MACRO_STATE_MULT.get(state)
    if mult is None:
        return None
    return mult, state


def _mult_from_dal(dal_out: Mapping[str, Any]) -> tuple[float, list[str]] | None:
    """19 DAL 兜底：|fedwatch 概率变化| 与 |DFII10 变化| 越大 → 乘数越低。"""
    terms: list[tuple[float, float]] = []
    used: list[str] = []
    if "prob_change_7d" in dal_out:
        magnitude = abs(_as_float(dal_out["prob_change_7d"], 0.0))
        terms.append((_MACRO_W_PROB, min(1.0, magnitude / _PROB_SCALE)))
        used.append("prob_change_7d")
    if "dfii10_delta_5d_bp" in dal_out:
        magnitude = abs(_as_float(dal_out["dfii10_delta_5d_bp"], 0.0))
        terms.append((_MACRO_W_RATE, min(1.0, magnitude / _RATE_SCALE_BP)))
        used.append("dfii10_delta_5d_bp")
    if not terms:
        return None
    penalty = sum(weight * value for weight, value in terms)
    return _clamp(_NO_TIGHTEN - penalty, _MACRO_MULT_FLOOR, _NO_TIGHTEN), used


class MicroProvider:
    """微观维：仓位拥挤度（仅 crypto_l1l2，默认关闭——双侧同开关）。"""

    name = "micro"

    def support(
        self, bucket: str, as_of: datetime, context: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if not _env_enabled("AUX_DIM_MICRO_ENABLED"):
            return {
                "available": False,
                "degraded": "not_enabled",
                "source": "env",
                "detail": {"reason": "AUX_DIM_MICRO_ENABLED=0（训练/生产双侧关闭）"},
            }
        if str(bucket) not in POSITIONING_BUCKETS:
            return {
                "available": False,
                "degraded": "no_series",
                "source": "29/dal_features",
                "detail": {"reason": "bucket_not_supported", "bucket": str(bucket)},
            }
        builder = context.get("dal")
        if not isinstance(builder, DalFeatureBuilder):
            builder = DalFeatureBuilder(builder, query_end=as_of)
        values, provided = builder.features_with_provenance(str(bucket), as_of)

        terms: list[tuple[float, float]] = []
        missing: list[str] = []
        if "dal_funding_z" in provided:
            terms.append((_W_FUNDING, _clamp(values["dal_funding_z"] / _FUNDING_SCALE, -1.0, 1.0)))
        else:
            missing.append("dal_funding_z")
        if "dal_oi_change_7d" in provided:
            terms.append((_W_OI, _clamp(values["dal_oi_change_7d"] / _OI_SCALE, -1.0, 1.0)))
        else:
            missing.append("dal_oi_change_7d")

        detail = {
            "values": dict(values),
            "missing_terms": missing,
            "available_n_features": int(values.get("dal_available_n", 0.0)),
            "n_truncated": 0,  # 取数上界已由 query_end/bisect 截断，不会再载入未来点
        }
        if not terms:
            return {
                "available": False,
                "degraded": "no_series",
                "source": "29/dal_features",
                "detail": detail,
            }
        return {
            "available": True,
            "support": _weighted_support(terms),
            "degraded": "",
            "source": "29/dal_features",
            "detail": detail,
        }


DEFAULT_PROVIDERS: tuple[AuxProvider, ...] = (
    TechProvider(),
    BreadthProvider(),
    MacroProvider(),
    MicroProvider(),
)


def _normalise_dim(raw: Mapping[str, Any] | None, moment: datetime | None) -> dict[str, Any]:
    """统一每维输出结构；不可用一律回落 support=0.5（禁止把 0.5 当真实取值用）。"""
    data = dict(raw or {})
    available = bool(data.get("available", False))
    support = _clamp(_as_float(data.get("support"), NEUTRAL_SUPPORT), 0.0, 1.0)
    tighten = _as_float(data.get("tighten_mult"), _NO_TIGHTEN)
    if not 0.0 < tighten <= _NO_TIGHTEN:
        tighten = _NO_TIGHTEN
    if not available:
        support = NEUTRAL_SUPPORT
    return {
        "available": available,
        "support": round(support, 6),
        "tighten_mult": round(tighten, 6),
        "degraded": str(data.get("degraded") or ""),
        "source": str(data.get("source") or ""),
        "as_of": str(data.get("as_of") or (moment.isoformat() if moment else "")),
        "detail": dict(data.get("detail") or {}),
    }


def aux_context(
    bucket: str,
    as_of: Any,
    *,
    bars_by_bucket: Mapping[str, Sequence[Any]] | None = None,
    dal: Any = None,
    macro: Any = None,
    providers: Sequence[AuxProvider] | None = None,
) -> dict[str, Any]:
    """四维辅证统一入口：返回 {bucket, as_of, dims, available_n, degraded}。

    参数：
        bucket          桶名（``crypto_l1l2`` / ``fx`` / ``us_index`` …）；
        as_of           严格时点（datetime 或 ISO8601 字符串），只用 ``<= as_of`` 的数据；
        bars_by_bucket  桶 → bar 序列（完整 ``(ts,o,h,l,c,v)`` 或最简 ``(ts,close)``）；
        dal             19 DAL 适配：``DalFeatureBuilder`` 实例或 repo 对象（微观维用）；
        macro           40 产物 Mapping / 产物路径 / DAL 上下文可调用对象（宏观维用）；
        providers       自定义 provider 序列；缺省用 ``DEFAULT_PROVIDERS``。

    降级口径（SPEC §3.4）：缺数据 → 该维 ``available=false, support=0.5``，不计入
    ``available_n``；顶层 ``degraded`` 记 ``"<dim>:<原因>"``；任何异常不向上抛。
    """
    moment = _parse_ts(as_of)
    bars_map = {str(name): list(rows or ()) for name, rows in (bars_by_bucket or {}).items()}
    resolved = list(providers) if providers is not None else list(DEFAULT_PROVIDERS)

    context: dict[str, Any] = {
        "bars_by_bucket": bars_map,
        "dal": dal,
        "macro": macro,
        "micro_builder": MicroFeatureBuilder(bars_map),
    }

    dims: dict[str, dict[str, Any]] = {}
    degraded: list[str] = []
    if moment is None:
        for name in AUX_DIMS:
            dims[name] = _normalise_dim({"available": False, "degraded": "as_of_invalid"}, None)
        degraded = [f"{name}:as_of_invalid" for name in AUX_DIMS]
        return {
            "bucket": str(bucket),
            "as_of": None,
            "dims": dims,
            "available_n": 0,
            "degraded": degraded,
        }

    for provider in resolved:
        name = str(getattr(provider, "name", "") or "unknown")
        try:
            raw = provider.support(str(bucket), moment, context)
        except Exception:  # noqa: BLE001 — 单维异常不得阻塞其他维（FAIL-OPEN）
            raw = {"available": False, "degraded": "provider_error"}
        dims[name] = _normalise_dim(raw, moment)
        reason = dims[name]["degraded"]
        if reason:
            degraded.append(f"{name}:{reason}")

    for name in AUX_DIMS:
        if name not in dims:
            dims[name] = _normalise_dim({"available": False, "degraded": "not_provided"}, moment)
            degraded.append(f"{name}:not_provided")

    return {
        "bucket": str(bucket),
        "as_of": moment.isoformat(),
        "dims": dims,
        "available_n": sum(1 for dim in dims.values() if dim["available"]),
        "degraded": degraded,
    }
