"""event_evidence_pack — 调 54 层组装四组统计证据包（29 二层门禁 P0-7）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.5 / §9 P0-7 行 / 验收 #13

职责：
    对每个受影响类别（矩阵 sign≠0）取四组证据：
      1. 事件研究  — D-E04 event_study / D-G23 event_car_significance
      2. 周期状态  — D-A05 zscore / D-A04 percentile_rank / D-A07 drawdown / D-J05 cycle_spectrum
      3. 条件前瞻  — D-E02 percentile_forward / D-E01 conditional_return
      4. 跨资产    — D-E17 class_board / D-A11 rolling_correlation / D-A12 lead_lag / D-G04 dispersion_breadth
    每条证据带 evidence_id / capability_id / value / as_of / sample_n / degraded。

硬约束：
    - as_of ≤ 事件处理时点，禁止未来数据（loader 截断 + 构建期钳制）；
    - 样本不足（quality.status != good 或 sample_n < min_n）→ 标 degraded；
    - 54 层 / 数据不可用 → FAIL-OPEN：证据 degraded，不阻塞其他类别；
    - 单包 token 超预算 → 按优先级裁剪 detail → 跨资产 → …，标 truncated；
    - 类别可用证据 < min_evidence_per_class → sufficient=False（下游不产 target）。

本模块不接入门禁决策（P1-6 stat_baseline + LLM 融合才接入）；P0 先产出可回放、可回溯的结构化包。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

# ── 常量 ──────────────────────────────────────────────────────────

GROUP_EVENT_STUDY = "event_study"
GROUP_CYCLE_STATE = "cycle_state"
GROUP_CONDITIONAL_FORWARD = "conditional_forward"
GROUP_CROSS_ASSET = "cross_asset"
GROUP_VOL_LINKAGE = "vol_linkage"

GROUPS: tuple[str, ...] = (
    GROUP_EVENT_STUDY,
    GROUP_CYCLE_STATE,
    GROUP_CONDITIONAL_FORWARD,
    GROUP_CROSS_ASSET,
    GROUP_VOL_LINKAGE,
)

# 裁剪优先级（数值越小越先被丢）：detail 永远先剥，然后按此顺序丢组内证据。
GROUP_TRIM_PRIORITY: dict[str, int] = {
    GROUP_CROSS_ASSET: 1,
    GROUP_VOL_LINKAGE: 2,
    GROUP_CONDITIONAL_FORWARD: 2,
    GROUP_CYCLE_STATE: 3,
    GROUP_EVENT_STUDY: 4,
}

DEFAULT_TOKEN_BUDGET = 2500  # SPEC §5.5：单包 ≤2500 token
DEFAULT_MIN_EVIDENCE_PER_CLASS = 2  # 验收 #13：任一 target 可回溯到 ≥2 条 evidence_id
DEFAULT_LOOKBACK_DAYS = 400  # 覆盖 max(min_n)=250 + 事件窗/估计窗缓冲

# 12 桶 → 代表标的（54 层按 symbol 取数）；可被 bucket_symbols 覆盖。
BUCKET_REPRESENTATIVE: dict[str, str] = {
    "us_index": "SPX",
    "us_stock": "NVDA",
    "us_etf": "SPY",
    "rates_credit": "TLT",
    "fx": "DXY",
    "precious_metal": "XAU",
    "energy": "CL",
    "industrial_metal": "XCU",
    "crypto_l1l2": "BTC",
    "crypto_l3l4": "ETH",
    "apac_index": "JP225",
    "cn_equity": "CSI300",
}

# 跨资产相关的基准（D-A11 / D-A12 滚动相关 / 领先滞后）。
# 基准不能等于桶代表标的本身（否则相关恒为 1，无意义）。
BUCKET_BENCHMARK: dict[str, str] = {
    "crypto_l1l2": "US500",
    "crypto_l3l4": "US500",
    "precious_metal": "US500",
    "energy": "US500",
    "industrial_metal": "US500",
    "us_index": "US500",
    "us_stock": "US500",
    "us_etf": "US500",
    "rates_credit": "US500",
    "fx": "DXY",
    "apac_index": "US500",
    "cn_equity": "US500",
}
DEFAULT_BENCHMARK = "US500"

# 每桶 → 看板 view（D-E17 展示用，不影响数值）。
BUCKET_VIEW: dict[str, str] = {
    "crypto_l1l2": "加密",
    "crypto_l3l4": "加密",
    "precious_metal": "避险",
    "energy": "商品",
    "industrial_metal": "商品",
    "us_index": "美股",
    "us_stock": "美股",
    "us_etf": "美股",
    "rates_credit": "利率",
    "fx": "汇率",
    "apac_index": "亚太",
}

__all__ = [
    "GROUPS",
    "GROUP_EVENT_STUDY",
    "GROUP_CYCLE_STATE",
    "GROUP_CONDITIONAL_FORWARD",
    "GROUP_CROSS_ASSET",
    "GROUP_VOL_LINKAGE",
    "BUCKET_REPRESENTATIVE",
    "EvidenceItem",
    "ClassEvidence",
    "EvidencePack",
    "SeriesLoader",
    "CapabilityRunner",
    "build_evidence_pack",
    "save_pack",
    "default_series_loader",
    "default_capability_runner",
    "capability_min_n",
    "manifest_fingerprint",
    "VOL_STATE_KEYS",
]

# ── 类型协议 ──────────────────────────────────────────────────────

# (symbol, as_of) → (dates, closes) 或 None（无数据/失败）。
SeriesLoader = Callable[[str, datetime], Optional[tuple[list[str], list[float]]]]
# (capability_id, kwargs) → 54 信封 dict。
CapabilityRunner = Callable[[str, dict[str, Any]], dict[str, Any]]


# ── 数据类 ────────────────────────────────────────────────────────


@dataclass
class EvidenceItem:
    evidence_id: str
    capability_id: str
    group: str
    asset_class: str
    symbol: str
    value: Optional[float]
    as_of: str  # ISO UTC，保证 ≤ pack.as_of
    sample_n: int
    min_n: int
    degraded: bool
    degraded_reason: Optional[str]
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "capability_id": self.capability_id,
            "group": self.group,
            "asset_class": self.asset_class,
            "symbol": self.symbol,
            "value": self.value,
            "as_of": self.as_of,
            "sample_n": self.sample_n,
            "min_n": self.min_n,
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
            "detail": self.detail,
        }


@dataclass
class ClassEvidence:
    asset_class: str
    direction: int
    symbol: str
    evidence: list[EvidenceItem] = field(default_factory=list)
    sufficient: bool = False  # 可用（非 degraded）证据 ≥ min_evidence_per_class
    degraded_count: int = 0
    # G-07：类级 vol_state 摘要（rv/iv/vrp/term_structure），非证据组
    vol_state: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_class": self.asset_class,
            "direction": self.direction,
            "symbol": self.symbol,
            "evidence": [e.to_dict() for e in self.evidence],
            "sufficient": self.sufficient,
            "degraded_count": self.degraded_count,
            "vol_state": self.vol_state,
        }


@dataclass
class EvidencePack:
    pack_id: str
    pack_hash: str
    event_id: str
    event_type: str
    sub_type: Optional[str]
    as_of: str
    created_at: str
    classes: list[ClassEvidence]
    token_estimate: int
    token_budget: int
    truncated: bool
    manifest_hash: Optional[str] = None
    shadow_prediction_market: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "pack_id": self.pack_id,
            "pack_hash": self.pack_hash,
            "manifest_hash": self.manifest_hash,
            "schema": "event_evidence_pack.1",
            "event_id": self.event_id,
            "event_type": self.event_type,
            "sub_type": self.sub_type,
            "as_of": self.as_of,
            "created_at": self.created_at,
            "classes": [c.to_dict() for c in self.classes],
            "token_estimate": self.token_estimate,
            "token_budget": self.token_budget,
            "truncated": self.truncated,
        }
        if self.shadow_prediction_market is not None:
            payload["shadow_prediction_market"] = self.shadow_prediction_market
        return payload


# ── 能力规格：组 + value 提取路径（按优先级）─────────────────────
# value 路径为 tuple，支持 dict 嵌套与 list 下标（int）。空 list 表示由 _board_value 特判。

_VALUE_PATHS: dict[str, tuple[tuple[Any, ...], ...]] = {
    "D-E04": (("car",), ("win_rate",)),
    "D-G23": (("patell_bmp",), ("car",)),
    "D-A05": (("zscore",),),
    "D-A04": (("percentile",), ("value",)),
    "D-A07": (("current_drawdown",), ("mdd",)),
    "D-J05": (("power_ratio",), ("amplitude",)),
    "D-E02": (
        ("conditional_distribution", "result", "current_percentile"),
        ("conditional_distribution", "result", "by_horizon", 0, "mean"),
    ),
    "D-E01": (("baseline_t", "t"), ("baseline_t", "mean")),
    "D-A11": (("corr",), ("mean_r",)),
    "D-A12": (("best_corr",), ("best_p_adj",)),
    "D-G04": (("breadth",), ("dispersion",)),
    "D-G09": (("scale",), ("realized_vol",)),
    "D-E17": (),  # 看板：取该桶代表标的的 ret_60
}

# 每组默认跑哪些能力（SPEC §5.5 表）。可被 build_evidence_pack(capabilities=...) 覆盖。
DEFAULT_GROUP_CAPABILITIES: dict[str, tuple[str, ...]] = {
    GROUP_EVENT_STUDY: ("D-E04", "D-G23"),
    GROUP_CYCLE_STATE: ("D-A05", "D-A04", "D-A07", "D-J05"),
    GROUP_CONDITIONAL_FORWARD: ("D-E02", "D-E01"),
    GROUP_CROSS_ASSET: ("D-A11", "D-A12", "D-E17", "D-G04"),
    GROUP_VOL_LINKAGE: ("D-G09",),
}

# 需要两个序列（x=标的, y=基准）的能力。
_PAIR_CAPABILITIES = frozenset({"D-A11", "D-A12"})
# 全局截面能力（一次调用服务所有类别）。
_GLOBAL_CAPABILITIES = frozenset({"D-E17", "D-G04"})

# manifest 不可用时的 min_n 兜底（与 capability_manifest.yaml 一致）。
_FALLBACK_MIN_N: dict[str, int] = {
    "D-E04": 250,
    "D-G23": 30,
    "D-A05": 30,
    "D-A04": 30,
    "D-A07": 250,
    "D-J05": 60,
    "D-E02": 250,
    "D-E01": 250,
    "D-A11": 60,
    "D-A12": 120,
    "D-G09": 60,
    "D-E17": 30,
    "D-G04": 30,
}


# ── 54 层懒加载（FAIL-OPEN：导入失败则默认 loader/runner 降级）───

_L1AGG_ROOT = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "54-L1架构能力聚合层")
)


def _ensure_l1agg_path() -> bool:
    """把 54 层加入 sys.path；返回是否可用。失败不抛，由调用方降级。"""
    if os.path.isdir(_L1AGG_ROOT) and _L1AGG_ROOT not in sys.path:
        sys.path.insert(0, _L1AGG_ROOT)
    try:
        import l1agg  # noqa: F401

        return True
    except Exception:  # noqa: BLE001 — 54 不可用是可降级路径
        return False


def capability_min_n(capability_id: str) -> int:
    """取能力 min_n：优先 manifest，失败用兜底表。"""
    if _ensure_l1agg_path():
        try:
            from l1agg.capabilities.manifest import get_capability  # noqa: WPS433

            return int(get_capability(capability_id).min_n)
        except Exception:  # noqa: BLE001
            pass
    return int(_FALLBACK_MIN_N.get(capability_id, 30))


def manifest_fingerprint(capability_ids: Iterable[str]) -> str:
    """证据可复现指纹（REVIEW P1-4）：能力 min_n + manifest 版本 → sha256。

    只要任一能力的样本下限或版本变化，指纹即变化；manifest 不可用时退化为
    「能力 ID + 兜底 min_n」，仍然稳定可追溯。
    """
    entries: dict[str, dict[str, Any]] = {}
    for capability_id in sorted({str(cid) for cid in capability_ids if cid}):
        entry: dict[str, Any] = {"min_n": capability_min_n(capability_id)}
        try:
            from l1agg.capabilities.manifest import get_capability  # noqa: WPS433

            capability = get_capability(capability_id)
            entry["version"] = str(
                getattr(capability, "version", "") or getattr(capability, "spec_version", "") or ""
            )
        except Exception:  # noqa: BLE001
            entry["version"] = ""
        entries[capability_id] = entry
    blob = json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


# ── 默认 loader / runner ──────────────────────────────────────────


def default_series_loader(symbol: str, as_of: datetime) -> Optional[tuple[list[str], list[float]]]:
    """经 54 层 L0 取日线并截断到 as_of（无未来）。任何失败 → None（降级）。"""
    if not _ensure_l1agg_path():
        return None
    try:
        from l1agg.candles import load as load_candles  # noqa: WPS433
        from l1agg.capabilities.stats import from_l0_envelope  # noqa: F401  (warm import)
    except Exception:  # noqa: BLE001
        return None
    try:
        cs = load_candles(symbol, bar="1d", days=DEFAULT_LOOKBACK_DAYS, source_policy="auto")
    except Exception:  # noqa: BLE001
        return None
    ts = getattr(cs, "ts", None) or ()
    close = getattr(cs, "close", None) or ()
    if not ts or not close:
        return None
    as_of_ts = as_of.timestamp()
    dates: list[str] = []
    values: list[float] = []
    for t, c in zip(ts, close, strict=False):
        if t is None or c is None:
            continue
        if float(t) > as_of_ts:
            continue  # 硬截断：禁止未来数据
        try:
            dates.append(datetime.fromtimestamp(float(t), tz=timezone.utc).strftime("%Y-%m-%d"))
            values.append(float(c))
        except (TypeError, ValueError):
            continue
    if not values:
        return None
    return dates, values


def default_capability_runner(capability_id: str, kwargs: dict[str, Any]) -> dict[str, Any]:
    """调 54 run_capability；异常 → empty 信封（降级，不阻塞）。"""
    if not _ensure_l1agg_path():
        return _unavailable_envelope(capability_id, "l1agg_unavailable")
    try:
        from l1agg.capabilities.stats import run_capability  # noqa: WPS433
    except Exception:  # noqa: BLE001
        return _unavailable_envelope(capability_id, "run_capability_import_error")
    try:
        out = run_capability(capability_id, **kwargs)
        if isinstance(out, dict):
            return out
        return _unavailable_envelope(capability_id, "non_dict_result")
    except Exception as exc:  # noqa: BLE001 — 54 计算失败是可降级路径
        return _unavailable_envelope(capability_id, f"runner_error:{type(exc).__name__}")


def _unavailable_envelope(capability_id: str, reason: str) -> dict[str, Any]:
    return {
        "ok": False,
        "capability": capability_id,
        "intent": "",
        "answer": f"unavailable: {reason}",
        "data": {},
        "quality": {
            "status": "empty",
            "sample_n": 0,
            "is_stale": False,
            "degraded_reason": reason,
        },
    }


# ── 工具函数 ──────────────────────────────────────────────────────


def _to_utc_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(tz=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dig(value: Any, path: Sequence[Any]) -> Any:
    cur = value
    for key in path:
        if isinstance(key, int):
            if not isinstance(cur, Sequence) or key >= len(cur):  # type: ignore[arg-type]
                return None
            cur = cur[key]  # type: ignore[index]
        elif isinstance(cur, Mapping):
            if key not in cur:
                return None
            cur = cur[key]
        else:
            return None
    return cur


def _to_float(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if f == f else None  # 排除 NaN
    return None


def _extract_scalar(block: Mapping[str, Any], capability_id: str) -> Optional[float]:
    for path in _VALUE_PATHS.get(capability_id, ()):
        got = _dig(block, path)
        f = _to_float(got)
        if f is not None:
            return f
    return None


def _board_value(block: Mapping[str, Any], symbol: str) -> tuple[Optional[float], dict[str, Any]]:
    """D-E17 看板：取该 symbol 行的 ret_60；保留裁剪后的行明细。"""
    rows = block.get("rows")
    if not isinstance(rows, list):
        return None, {}
    trimmed: list[dict[str, Any]] = []
    value: Optional[float] = None
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        sym = str(row.get("symbol") or "")
        item = {
            "symbol": sym,
            "class": row.get("class"),
            "ret_60": row.get("ret_60"),
            "ret_20": row.get("ret_20"),
            "status": row.get("status"),
        }
        trimmed.append(item)
        if sym.upper() == str(symbol).upper() and value is None:
            value = _to_float(row.get("ret_60"))
    detail = {"rows": trimmed[:20]}  # 最多留 20 行，控 token
    return value, detail


def _estimate_tokens(obj: Any) -> int:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    # 粗略 4 字符 ≈ 1 token（中英文混合偏保守）。
    return max(1, (len(text) + 3) // 4)


def _pack_hash(event_id: str, as_of: str, classes: list[ClassEvidence]) -> str:
    parts: list[str] = [event_id, as_of]
    for cls in sorted(classes, key=lambda c: c.asset_class):
        for ev in sorted(cls.evidence, key=lambda e: (e.capability_id, e.symbol)):
            v = "" if ev.value is None else f"{ev.value:.6f}"
            parts.append(f"{cls.asset_class}|{ev.capability_id}|{ev.symbol}|{v}|{ev.sample_n}")
        # G-07：vol_state 摘要参与指纹（可复现）
        if cls.vol_state:
            parts.append(
                f"{cls.asset_class}|vol_state|"
                + json.dumps(cls.vol_state, sort_keys=True, ensure_ascii=False)
            )
    raw = "\n".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _prediction_market_shadow(
    items: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    normalized = json.loads(
        json.dumps(list(items), ensure_ascii=False, sort_keys=True, default=str)
    )
    for item in normalized:
        if not isinstance(item, dict) or item.get("shadow_only") is not True:
            raise ValueError("prediction market shadow item 必须 shadow_only=true")
        if item.get("eligible_for_stat") is not False:
            raise ValueError("prediction market shadow item 必须 eligible_for_stat=false")
    canonical = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        "schema": "prediction_market_shadow.1",
        "items": normalized,
        "shadow_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


# ── G-07：vol_state 摘要（RV/IV/VRP/期限结构）──────────────────────

VOL_STATE_KEYS: tuple[str, ...] = ("rv", "iv", "vrp", "term_structure")
VolLoader = Callable[[str, datetime], Optional[Mapping[str, Any]]]


def _build_vol_state(
    symbol: str,
    series: tuple[list[str], list[float]] | None,
    as_of: datetime,
    *,
    runner: Callable[[str, dict[str, Any]], dict[str, Any]],
    iv_loader: Optional[VolLoader] = None,
) -> dict[str, Any]:
    """RV 走 54 D-A06；IV/期限结构由可选 iv_loader 提供；缺失标 degraded。

    只做汇总，不阻塞证据包；任何异常按缺失处理（FAIL-OPEN）。
    """
    rv: Optional[float] = None
    if series is not None:
        dates, values = series
        if len(values) >= 30:
            kw = {
                "symbol": symbol,
                "dates": dates,
                "values": values,
                "window": min(len(values), 120),
            }
            envelope = runner("D-A06", kw)
            if isinstance(envelope, Mapping):
                rv = _to_float(_dig(_cap_block(envelope, "D-A06"), ("volatility",)))

    iv = iv_front = iv_back = None
    if iv_loader is not None:
        try:
            payload = iv_loader(symbol, as_of)
        except Exception:  # noqa: BLE001 — IV 源不可用不得阻断证据包
            payload = None
        if isinstance(payload, Mapping):
            iv = _to_float(payload.get("iv"))
            iv_front = _to_float(payload.get("iv_front"))
            iv_back = _to_float(payload.get("iv_back"))

    vrp = round(iv - rv, 6) if iv is not None and rv is not None else None
    term_structure = (
        round(iv_front / iv_back - 1.0, 6)
        if iv_front is not None and iv_back is not None and iv_back > 0
        else None
    )
    fields: dict[str, Optional[float]] = {
        "rv": rv,
        "iv": iv,
        "vrp": vrp,
        "term_structure": term_structure,
    }
    missing = [key for key in VOL_STATE_KEYS if fields[key] is None]
    reason = "vol_state"
    if missing:
        reason += "; missing:" + ",".join(missing)
    return {
        **fields,
        "missing": missing,
        "available": rv is not None or iv is not None,
        "degraded": bool(missing),
        "symbol": symbol,
        "as_of": _iso(as_of),
        "reason": reason,
    }


# ── 单能力执行 ────────────────────────────────────────────────────


def _cap_block(envelope: Mapping[str, Any], capability_id: str) -> dict[str, Any]:
    data = envelope.get("data") if isinstance(envelope.get("data"), Mapping) else {}
    caps = data.get("capabilities") if isinstance(data.get("capabilities"), Mapping) else {}
    block = caps.get(capability_id)
    return dict(block) if isinstance(block, Mapping) else {}


def _build_item(
    *,
    pack_hash: str,
    capability_id: str,
    group: str,
    asset_class: str,
    symbol: str,
    envelope: Mapping[str, Any],
    event_as_of: datetime,
) -> EvidenceItem:
    block = _cap_block(envelope, capability_id)
    quality = envelope.get("quality") if isinstance(envelope.get("quality"), Mapping) else {}
    status = str(quality.get("status") or "empty")
    sample_n = int(quality.get("sample_n") or 0)
    min_n = capability_min_n(capability_id)

    # value
    if capability_id == "D-E17":
        value, detail = _board_value(block, symbol)
    else:
        value = _extract_scalar(block, capability_id)
        detail = {k: v for k, v in block.items() if k not in {"gate", "methods"}}
        # detail 只留标量/短串，控 token
        detail = {k: v for k, v in detail.items() if isinstance(v, (int, float, str)) or v is None}

    # as_of：取信封 data.as_of，钳制到 ≤ 事件时点（禁止未来）
    data = envelope.get("data") if isinstance(envelope.get("data"), Mapping) else {}
    raw_as_of = data.get("as_of")
    item_as_of_dt = _to_utc_dt(raw_as_of) if raw_as_of else event_as_of
    if item_as_of_dt > event_as_of:
        item_as_of_dt = event_as_of  # 硬钳制

    # degraded 判定
    degraded = status != "good" or sample_n < min_n or value is None
    reason = quality.get("degraded_reason")
    if degraded and not reason:
        if value is None:
            reason = "value_unavailable"
        elif sample_n < min_n:
            reason = "insufficient_samples"
        elif status != "good":
            reason = status

    evidence_id = f"EV-{pack_hash}:{asset_class}:{capability_id}"
    return EvidenceItem(
        evidence_id=evidence_id,
        capability_id=capability_id,
        group=group,
        asset_class=asset_class,
        symbol=symbol,
        value=value,
        as_of=_iso(item_as_of_dt),
        sample_n=sample_n,
        min_n=min_n,
        degraded=bool(degraded),
        degraded_reason=str(reason) if reason else None,
        detail=detail,
    )


# ── 入参构造 ──────────────────────────────────────────────────────


def _kwargs_for(
    capability_id: str,
    symbol: str,
    series: tuple[list[str], list[float]] | None,
    *,
    benchmark_series: tuple[list[str], list[float]] | None = None,
    event_type: str = "",
    events: Sequence[str] | None = None,
) -> Optional[dict[str, Any]]:
    """按能力构造 54 入参；缺必需序列返回 None（调用方降级）。"""
    if capability_id in _PAIR_CAPABILITIES:
        if series is None or benchmark_series is None:
            return None
        x = series[1]
        y = benchmark_series[1]
        if capability_id == "D-A12":
            return {"x": x, "y": y, "max_lag": 10, "x_name": symbol, "y_name": "benchmark"}
        return {"x": x, "y": y, "window": 30}
    if series is None:
        return None
    dates, values = series
    base: dict[str, Any] = {"symbol": symbol, "dates": dates}
    if capability_id in {"D-A04", "D-A05"}:
        return {**base, "values": values, "lookback": min(len(values), 250)}
    if capability_id == "D-A07":
        return {**base, "prices": values}
    if capability_id == "D-J05":
        return {**base, "series": values}
    if capability_id == "D-E02":
        return {**base, "prices": values}
    if capability_id == "D-E01":
        # factor 用价格自身的滞后收益近似（无外部因子时降级为自条件）
        return {"factor": values, "prices": values, "k": 5}
    if capability_id == "D-G09":
        # 波动率目标：只需价格序列（scale = target_vol / realized_vol）
        return {**base, "prices": values}
    if capability_id in {"D-E04", "D-G23"}:
        evs = list(events or [])
        if not evs:
            return None  # 无事件日 → 事件研究不可用
        kw = {**base, "prices": values, "events": evs, "event_type": event_type}
        if capability_id == "D-E04":
            kw["k"] = 5
        return kw
    return None


def _global_kwargs(
    capability_id: str,
    universe: Mapping[str, tuple[list[str], list[float]]],
    target_symbol: str,
) -> Optional[dict[str, Any]]:
    """D-E17 / D-G04 全局截面能力入参。"""
    if not universe:
        return None
    if capability_id == "D-E17":
        assets: dict[str, Any] = {}
        for sym, (_d, vals) in universe.items():
            bucket = _bucket_of_symbol(sym) or "crypto"
            assets[sym] = {
                "prices": list(vals),
                "view": BUCKET_VIEW.get(bucket, "其他"),
                "role": "leader" if sym.upper() == target_symbol.upper() else "member",
                "label": sym,
            }
        return {"assets": assets}
    if capability_id == "D-G04":
        panel = {sym: list(vals[-60:]) for sym, (_d, vals) in universe.items()}
        return {"panel": panel}
    return None


def _bucket_of_symbol(symbol: str) -> Optional[str]:
    try:
        from event_driven.event_asset_matrix import bucket_of  # noqa: WPS433

        return bucket_of(symbol)
    except Exception:  # noqa: BLE001
        return None


# ── 主构建器 ──────────────────────────────────────────────────────


def build_evidence_pack(
    event_id: str,
    event_type: str,
    sub_type: Optional[str],
    targets: Mapping[str, int],
    *,
    as_of: Any,
    now: Any = None,
    series_loader: Optional[SeriesLoader] = None,
    capability_runner: Optional[CapabilityRunner] = None,
    bucket_symbols: Optional[Mapping[str, Sequence[str]]] = None,
    events: Optional[Sequence[str]] = None,
    capabilities: Optional[Mapping[str, Sequence[str]]] = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    min_evidence_per_class: int = DEFAULT_MIN_EVIDENCE_PER_CLASS,
    include_global_cross_asset: bool = True,
    vol_loader: Optional[VolLoader] = None,
    shadow_prediction_market: Optional[Sequence[Mapping[str, Any]]] = None,
    prediction_market_provider: Optional[Any] = None,
    prediction_market_context: Optional[Mapping[str, Any]] = None,
) -> EvidencePack:
    """构建单事件证据包。

    ``targets``: resolve_targets() 输出 — macro 作用域为 ``{bucket: direction}``，
    single 作用域为 ``{symbol: direction}``。
    """
    as_of_dt = _to_utc_dt(as_of)
    now_dt = _to_utc_dt(now) if now is not None else datetime.now(tz=timezone.utc)
    loader = series_loader or default_series_loader
    runner = capability_runner or default_capability_runner

    group_caps: dict[str, tuple[str, ...]] = (
        {g: tuple(capabilities.get(g, DEFAULT_GROUP_CAPABILITIES[g])) for g in GROUPS}
        if capabilities
        else DEFAULT_GROUP_CAPABILITIES
    )

    # 1. 归一化受影响目标 → (asset_class, direction, symbol)
    resolved: list[tuple[str, int, str]] = []
    for key, direction in (targets or {}).items():
        direction = int(direction)
        if direction == 0:
            continue
        if key in BUCKET_REPRESENTATIVE:
            syms = list(bucket_symbols.get(key, ())) if bucket_symbols else []
            symbol = syms[0] if syms else BUCKET_REPRESENTATIVE[key]
            resolved.append((key, direction, symbol))
        else:
            resolved.append((key, direction, str(key)))

    # 2. 预载序列（含基准），按 symbol 缓存
    series_cache: dict[str, Optional[tuple[list[str], list[float]]]] = {}

    def get_series(sym: str) -> Optional[tuple[list[str], list[float]]]:
        if sym not in series_cache:
            try:
                series_cache[sym] = loader(sym, as_of_dt)
            except Exception:  # noqa: BLE001
                series_cache[sym] = None
        return series_cache[sym]

    def safe_run(cap_id: str, kw: dict[str, Any]) -> dict[str, Any]:
        """注入的 runner 抛异常也 FAIL-OPEN：降级为 unavailable 信封，不中断构建。"""
        try:
            out = runner(cap_id, kw)
            return (
                out if isinstance(out, dict) else _unavailable_envelope(cap_id, "non_dict_result")
            )
        except Exception as exc:  # noqa: BLE001 — 54/调用方异常均可降级
            return _unavailable_envelope(cap_id, f"runner_error:{type(exc).__name__}")

    # 3. 全局截面能力一次调用
    global_blocks: dict[str, dict[str, Any]] = {}
    if include_global_cross_asset:
        universe_symbols: list[str] = []
        if bucket_symbols:
            for syms in bucket_symbols.values():
                universe_symbols.extend(syms)
        if not universe_symbols:
            universe_symbols = list(BUCKET_REPRESENTATIVE.values())
        universe: dict[str, tuple[list[str], list[float]]] = {}
        for sym in dict.fromkeys(universe_symbols):
            s = get_series(sym)
            if s is not None:
                universe[sym] = s
        for cap_id in group_caps.get(GROUP_CROSS_ASSET, ()):
            if cap_id not in _GLOBAL_CAPABILITIES:
                continue
            target_symbol = resolved[0][2] if resolved else ""
            kw = _global_kwargs(cap_id, universe, target_symbol)
            if kw is None:
                global_blocks[cap_id] = _unavailable_envelope(cap_id, "no_universe")
                continue
            global_blocks[cap_id] = safe_run(cap_id, kw)

    # 占位 pack_hash：先建 item 再算最终 hash（evidence_id 依赖 hash → 用事件级预哈希）
    pre_hash = hashlib.sha256(f"{event_id}|{as_of_dt.isoformat()}".encode()).hexdigest()[:16]

    classes: list[ClassEvidence] = []
    for asset_class, direction, symbol in resolved:
        cls = ClassEvidence(asset_class=asset_class, direction=direction, symbol=symbol)
        main_series = get_series(symbol)
        benchmark = BUCKET_BENCHMARK.get(asset_class, DEFAULT_BENCHMARK)
        bench_series = get_series(benchmark) if benchmark != symbol else main_series

        for group in GROUPS:
            for cap_id in group_caps.get(group, ()):
                if cap_id in _GLOBAL_CAPABILITIES:
                    envelope = global_blocks.get(cap_id) or _unavailable_envelope(
                        cap_id, "global_not_run"
                    )
                else:
                    if cap_id in _PAIR_CAPABILITIES:
                        kw = _kwargs_for(cap_id, symbol, main_series, benchmark_series=bench_series)
                    else:
                        kw = _kwargs_for(
                            cap_id,
                            symbol,
                            main_series,
                            event_type=event_type,
                            events=events,
                        )
                    if kw is None:
                        envelope = _unavailable_envelope(cap_id, "missing_inputs")
                    else:
                        envelope = safe_run(cap_id, kw)
                item = _build_item(
                    pack_hash=pre_hash,
                    capability_id=cap_id,
                    group=group,
                    asset_class=asset_class,
                    symbol=symbol,
                    envelope=envelope,
                    event_as_of=as_of_dt,
                )
                cls.evidence.append(item)

        cls.degraded_count = sum(1 for e in cls.evidence if e.degraded)
        usable = [e for e in cls.evidence if not e.degraded]
        cls.sufficient = len(usable) >= min_evidence_per_class
        # G-07：类级波动状态摘要（不新增证据组，不影响 sufficient）
        cls.vol_state = _build_vol_state(
            symbol,
            main_series,
            as_of_dt,
            runner=safe_run,
            iv_loader=vol_loader,
        )
        classes.append(cls)

    # 4. 最终 pack_hash（用证据内容）→ 回填 evidence_id
    final_hash = _pack_hash(event_id, _iso(as_of_dt), classes)
    for cls in classes:
        for ev in cls.evidence:
            ev.evidence_id = f"EV-{final_hash}:{ev.asset_class}:{ev.capability_id}"

    pack = EvidencePack(
        pack_id=f"EP-{final_hash}",
        pack_hash=final_hash,
        event_id=event_id,
        event_type=event_type,
        sub_type=sub_type,
        as_of=_iso(as_of_dt),
        created_at=_iso(now_dt),
        classes=classes,
        token_estimate=0,
        token_budget=int(token_budget),
        truncated=False,
        manifest_hash=manifest_fingerprint(
            {ev.capability_id for cls in classes for ev in cls.evidence}
        ),
    )

    # 5. token 预算裁剪
    _enforce_token_budget(pack)
    pack.token_estimate = _estimate_tokens(pack.to_dict())
    if shadow_prediction_market is None and prediction_market_provider is not None:
        try:
            context = dict(prediction_market_context or {})
            symbols = sorted({symbol for _asset_class, _direction, symbol in resolved})
            query = {
                "intent": "event_analysis",
                "as_of": as_of_dt,
                "symbol": str(context.get("symbol") or (symbols[0] if symbols else "")),
            }
            for key in ("topic", "entity", "standard_event"):
                if context.get(key):
                    query[key] = str(context[key])
            shadow_prediction_market = prediction_market_provider.shadow(**query) or None
        except Exception:  # noqa: BLE001 — shadow 失败不影响原证据包
            shadow_prediction_market = None
    if shadow_prediction_market is not None:
        # P0 独立留痕：不参与原 hash、token 预算、统计、LLM 或方向融合。
        pack.shadow_prediction_market = _prediction_market_shadow(shadow_prediction_market)
    return pack


def _enforce_token_budget(pack: EvidencePack) -> None:
    """超预算先剥 detail，再按组优先级丢证据（保 sufficient 下限 + 事件研究最稳）。"""
    if _estimate_tokens(pack.to_dict()) <= pack.token_budget:
        return
    # 第一轮：剥所有 detail
    for cls in pack.classes:
        for ev in cls.evidence:
            ev.detail = {}
    if _estimate_tokens(pack.to_dict()) <= pack.token_budget:
        pack.truncated = True
        return
    # 第二轮：按组优先级从低到高丢非事件研究证据，保留每类至少 min 条非 degraded
    ordered_groups = sorted(GROUPS, key=lambda g: GROUP_TRIM_PRIORITY.get(g, 0))
    for group in ordered_groups:
        if group == GROUP_EVENT_STUDY:
            continue  # 事件研究最后保留
        for cls in pack.classes:
            usable = [e for e in cls.evidence if not e.degraded]
            for ev in list(cls.evidence):
                if ev.group != group:
                    continue
                usable = [e for e in cls.evidence if not e.degraded and e is not ev]
                if len(usable) < DEFAULT_MIN_EVIDENCE_PER_CLASS and not ev.degraded:
                    continue  # 不丢到不足下限
                cls.evidence.remove(ev)
            cls.degraded_count = sum(1 for e in cls.evidence if e.degraded)
            cls.sufficient = (
                sum(1 for e in cls.evidence if not e.degraded) >= DEFAULT_MIN_EVIDENCE_PER_CLASS
            )
        if _estimate_tokens(pack.to_dict()) <= pack.token_budget:
            pack.truncated = True
            return
    pack.truncated = True


# ── 落盘（P0-5 回放 / P2 样本构造留痕）────────────────────────────


def save_pack(pack: EvidencePack, runtime_dir: str | os.PathLike[str]) -> str:
    """把证据包写到 ``runtime/event_evidence/<event_id>_<as_of_date>.json``，返回路径。"""
    base = os.path.join(str(runtime_dir), "event_evidence")
    os.makedirs(base, exist_ok=True)
    as_of_date = pack.as_of[:10]
    shadow = pack.shadow_prediction_market or {}
    shadow_suffix = f"_{shadow['shadow_hash'][:8]}" if shadow.get("shadow_hash") else ""
    fname = f"{pack.event_id}_{as_of_date}_{pack.pack_hash[:8]}{shadow_suffix}.json"
    path = os.path.join(base, fname)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(pack.to_dict(), fh, ensure_ascii=False, indent=2)
    return path
