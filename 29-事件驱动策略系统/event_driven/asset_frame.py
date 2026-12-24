"""asset_frame — L0 横切面 `AssetFrame v1`（SPEC-20261224 §3.1）。

给定 `(symbol, as_of)`，产出该资产在该时点**全部可见信息**的统一结构：C1–C8 + news
因子、价格派生、预昅市场占位、周期位置，每块带 `mask` 与血缘。

四条硬规定（SPEC §3.1，违反即评审否决）：

1. `as_of` 归一化到**事件发生日**（UTC+8）；取值截断到该日 `00:00+08` **之前**，
   即只用事件发生前已经走完的交易日。原始时间只写 `raw_as_of` 留痕，不参与取值。
   这样同一 `(symbol, 交易日)` 只构建一次（`frame_id` 可缓存），同时不会把同日盘中
   数据泄漏给当天早些时候的事件（H-1/H-2）。
2. `dims` 必须含**全部 35 个注册键**（17 可用 + 18 占位），键名与 23 域
   `CROSS_ATTENTION_FACTOR_METRICS_P0` 逐字一致。`days_to_fomc` 是日历派生量
   （需 transform 且非因子观测），不入 dims；除此之外双向差集为空。
3. `mask[dim]=1` 当且仅当该维至少一个因子在 `[as_of-30d, as_of]` 内有值；超窗视为
   `missing_at_as_of`，**不填 0、不插值、不回退上一期**（H-3）。
4. `lineage.truncated_future_rows > 0` 必须告警（面板里存在 2027 时间戳的行）。

只读取数，写入口唯一在 19 域门面 `dataset_query`：因子经 `fetch("mm.factor.p0")`、
价格序列经 `series("px.daily_close")`、聚类经 `fetch("visual.pool_analysis")`。
29 不直连 23 面板文件、不 subprocess 调 3.1 脚本（用户裁决 B）。
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

__all__ = [
    "FRAME_SCHEMA",
    "FRAME_FACTOR_NAMES",
    "FACTOR_GROUPS",
    "C6_FACTORS",
    "DEFAULT_FRESH_DAYS",
    "build_asset_frame",
    "default_cache_dir",
    "factor_applicable",
    "frame_cutoff",
    "frame_path",
]

logger = logging.getLogger(__name__)

FRAME_SCHEMA = "asset_frame.v1"
FACTOR_DATASET = "mm.factor.p0"
PRICE_DATASET = "px.daily_close"
POOL_DATASET = "visual.pool_analysis"

DEFAULT_FRESH_DAYS = 30
DEFAULT_SERIES_LIMIT = 260
CYCLE_WINDOW_DAYS = 1095
CYCLE_MIN_SAMPLES = 250
DEFAULT_CACHE_DIR = Path(__file__).resolve().parents[1] / "runtime" / "frames"

_CN_TZ = timezone(timedelta(hours=8))
_QUADRANTS = ("reflation", "recovery", "overheat", "stagflation")

#: 35 个横切面因子，按维度分组；顺序即输出顺序（禁止插入历史键之前的新键）。
FACTOR_GROUPS: dict[str, tuple[str, ...]] = {
    "C1": (
        "etf_total_flow",
        "funding_rate",
        "long_short_ratio",
        "open_interest",
        "exchange_inflow_24h",
        "liq_long_24h",
        "liq_short_24h",
    ),
    "C2": ("fear_greed", "fg_momentum", "fg_volatility", "fg_capital_flow", "fg_funding"),
    "C3": (
        "active_addresses",
        "tx_count_24h",
        "exchange_balance_chg",
        "profit_supply_pct",
        "hashrate",
        "sth_supply_pct",
    ),
    "C4": ("cpi_z_momentum", "ppi_z_momentum", "fed_hike_prob", "fed_hold_prob", "fed_funds"),
    "C6": ("mvrv", "nupl", "puell_multiple", "reserve_risk"),
    "C7": ("btc_dominance", "stablecoin_total", "global_change_24h"),
    "C8": ("us10y", "dxy_broad", "vix"),
    "news": ("news_count_24h", "total_news_records"),
}

FRAME_FACTOR_NAMES: tuple[str, ...] = tuple(
    name for names in FACTOR_GROUPS.values() for name in names
)

C6_FACTORS: tuple[str, ...] = FACTOR_GROUPS["C6"]

#: §4.3 白名单：只对 crypto 桶有语义（链上/衍生品/情绪专属）
_CRYPTO_ONLY: frozenset[str] = frozenset(
    {
        "funding_rate",
        "long_short_ratio",
        "open_interest",
        "exchange_inflow_24h",
        "liq_long_24h",
        "liq_short_24h",
        "fear_greed",
        "fg_momentum",
        "fg_volatility",
        "fg_capital_flow",
        "fg_funding",
        "active_addresses",
        "tx_count_24h",
        "exchange_balance_chg",
        "profit_supply_pct",
        "hashrate",
        "sth_supply_pct",
        "mvrv",
        "nupl",
        "puell_multiple",
        "reserve_risk",
        "btc_dominance",
        "stablecoin_total",
        "global_change_24h",
    }
)

#: 加密 ETF 资金流：crypto 为主，us_etf 参考（§4.3）
_CRYPTO_ETF: frozenset[str] = frozenset({"etf_total_flow"})

#: 跨资产 / 宏观：全部 11 桶适用
_ALL_BUCKETS: frozenset[str] = frozenset(
    {
        "us10y",
        "dxy_broad",
        "vix",
        "cpi_z_momentum",
        "ppi_z_momentum",
        "fed_funds",
        "news_count_24h",
        "fed_hike_prob",
        "fed_hold_prob",
        "total_news_records",
    }
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
for _ssot_dir in ("19-数据访问层", "40-周期神经网络系统"):
    _ssot_path = _REPO_ROOT / _ssot_dir
    if _ssot_path.is_dir() and str(_ssot_path) not in sys.path:
        # SPEC §1.4/§5.4 指定的两个跨域 SSoT 入口，行尾 noqa 为 B-003 的可审计豁免
        sys.path.insert(0, str(_ssot_path))  # noqa: guard-sys-path


# ── 时间归一化 ────────────────────────────────────────────────────


def _as_datetime(value: Any) -> datetime:
    """把 date / datetime / 字符串 / epoch 统一成 UTC aware datetime。"""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        moment = datetime.fromtimestamp(float(value), timezone.utc)
    else:
        text = str(value).strip().replace("Z", "+00:00")
        if len(text) == 10:
            text += "T00:00:00+00:00"
        moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def frame_cutoff(as_of: Any) -> tuple[str, int]:
    """返回 `(as_of_norm, cutoff_epoch)`：事件日（UTC+8）+ 该日 00:00+08 的 epoch。"""
    local = _as_datetime(as_of).astimezone(_CN_TZ)
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return local.strftime("%Y-%m-%d"), int(day_start.timestamp())


def _iso_z(epoch: int) -> str:
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_symbol(symbol: str) -> str:
    """文件名安全化：只影响落盘路径，`AssetFrame.symbol` 保留原值（复审 P2-1）。"""
    safe = "".join(char if char.isalnum() or char in "-." else "_" for char in str(symbol))
    return safe or "unknown"


def default_cache_dir() -> Path:
    return Path(os.environ.get("DREAMBUDDY_FRAME_DIR") or DEFAULT_CACHE_DIR)


def frame_path(cache_dir: str | Path | None, symbol: str, as_of_norm: str) -> Path:
    base = Path(cache_dir) if cache_dir else default_cache_dir()
    return base / as_of_norm / f"{_safe_symbol(symbol)}@{as_of_norm}.json"


# ── 因子适用范围 ──────────────────────────────────────────────────


def factor_applicable(factor: str, bucket: str | None) -> bool:
    """§4.3 白名单判定；未知因子默认适用，避免把新因子静默埋成 not_applicable。"""
    if factor in _ALL_BUCKETS:
        return True
    if factor in _CRYPTO_ETF:
        return bucket in {"crypto", "us_etf"}
    if factor in _CRYPTO_ONLY:
        return bucket == "crypto"
    return True


# ── 数值工具 ──────────────────────────────────────────────────────


def _round(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int,)):
        return int(value)
    if isinstance(value, float):
        return None if not math.isfinite(value) else round(value, 8)
    return value


def _closes(points: Iterable[Iterable[Any]]) -> list[float]:
    out: list[float] = []
    for _, value in points:
        if isinstance(value, bool) or value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            out.append(number)
    return out


def _ret(closes: list[float], lag: int) -> float | None:
    if len(closes) <= lag:
        return None
    prev = closes[-1 - lag]
    if prev == 0:
        return None
    return closes[-1] / prev - 1.0


def _rolling_std(values: list[float], window: int) -> list[float]:
    result: list[float] = []
    for end in range(window, len(values) + 1):
        chunk = values[end - window : end]
        avg = sum(chunk) / window
        result.append(math.sqrt(sum((item - avg) ** 2 for item in chunk) / window))
    return result


def _pct_rank(values: list[float], target: float) -> float | None:
    if not values:
        return None
    hits = sum(1 for item in values if item <= target)
    return hits / len(values)


def _price_block(points: Iterable[Iterable[Any]]) -> tuple[dict[str, Any], int, str | None]:
    closes = _closes(points)
    block = {
        "close": None,
        "ret_1d": None,
        "ret_5d": None,
        "ret_20d": None,
        "ma200_dev_pct": None,
        "vol_20d_pct_rank": None,
    }
    if not closes:
        return block, 0, "no_source"

    block["close"] = _round(closes[-1])
    block["ret_1d"] = _round(_ret(closes, 1))
    block["ret_5d"] = _round(_ret(closes, 5))
    block["ret_20d"] = _round(_ret(closes, 20))

    if len(closes) >= 200:
        ma200 = sum(closes[-200:]) / 200
        if ma200:
            block["ma200_dev_pct"] = _round((closes[-1] / ma200 - 1.0) * 100.0)

    logs = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0]
    vols = _rolling_std(logs, 20)
    if len(vols) >= 20:
        block["vol_20d_pct_rank"] = _round(_pct_rank(vols[-250:], vols[-1]))

    return block, 1, None


def _cycle_position(series: dict[str, list], cutoff_epoch: int) -> float | None:
    """SPEC §6.2：三因子滚动 3 年分位的等权均值，非 null 因子数 ≥2 才出值。"""
    percentiles: list[float] = []
    floor = cutoff_epoch - CYCLE_WINDOW_DAYS * 86400
    for points in series.values():
        window = [
            float(value)
            for moment, value in points
            if value is not None
            and not isinstance(value, bool)
            and int(moment) >= floor
            and int(moment) <= cutoff_epoch
        ]
        if len(window) < CYCLE_MIN_SAMPLES:
            continue
        rank = _pct_rank(window, window[-1])
        if rank is not None:
            percentiles.append(rank)
    if len(percentiles) < 2:
        return None
    return _round(sum(percentiles) / len(percentiles))


# ── 40 域资产分层 ─────────────────────────────────────────────────


def _load_asset_classes() -> Any:
    try:
        import asset_classes  # noqa: PLC0415 — 40 域 SSoT，惰性导入避免启动即依赖
    except ModuleNotFoundError:  # pragma: no cover - 正常环境已由模块级 bootstrap 挂好路径
        return None
    return asset_classes


def _bucket_of(symbol: str) -> str | None:
    module = _load_asset_classes()
    if module is None:
        return None
    try:
        return module.class_of(symbol)
    except Exception:  # pragma: no cover - SSoT 结构变化时降级
        return None


def _layer_of(symbol: str, bucket: str | None) -> str:
    module = _load_asset_classes()
    if module is None or not bucket:
        return "unknown"
    if symbol in getattr(module, "G1_ANCHORS", {}):
        return "anchor"
    leader = (getattr(module, "ASSET_CLASSES", {}) or {}).get(bucket, {}).get("leader")
    if leader is None:
        return "unknown"
    return "leader" if symbol == leader else "member"


def _leader_of(bucket: str | None) -> str | None:
    module = _load_asset_classes()
    if module is None or not bucket:
        return None
    return (getattr(module, "ASSET_CLASSES", {}) or {}).get(bucket, {}).get("leader")


# ── 维度 / 周期 / 聚类 ────────────────────────────────────────────


def _dims_block(
    got: dict[str, Any],
    bucket: str | None,
    cutoff_epoch: int,
    fresh_days: int,
) -> tuple[dict[str, dict[str, Any]], dict[str, int], dict[str, str], dict[str, str]]:
    values = got.get("values") or {}
    per_key = (got.get("lineage") or {}).get("per_key") or {}
    floor = cutoff_epoch - fresh_days * 86400

    dims: dict[str, dict[str, Any]] = {}
    reasons: dict[str, str] = {}
    for dim, factors in FACTOR_GROUPS.items():
        block: dict[str, Any] = {}
        for factor in factors:
            raw = values.get(factor)
            reason: str | None = None
            value = raw
            if not factor_applicable(factor, bucket):
                value, reason = None, "not_applicable"
            elif raw is None:
                info = per_key.get(factor) or {}
                reason = "missing_at_as_of" if info.get("exists") else "no_source"
            else:
                value_at = (per_key.get(factor) or {}).get("value_at")
                if value_at is not None and int(value_at) < floor:
                    value, reason = None, "missing_at_as_of"
            block[factor] = _round(value)
            if reason:
                reasons[factor] = reason
        dims[dim] = block

    masks = {
        dim: 1 if any(value is not None for value in block.values()) else 0
        for dim, block in dims.items()
    }
    dim_reasons: dict[str, str] = {}
    for dim, factors in FACTOR_GROUPS.items():
        if masks[dim]:
            continue
        dim_reasons[dim] = _aggregate_reason(factors, reasons)
    return dims, masks, reasons, dim_reasons


def _aggregate_reason(factors: Iterable[str], reasons: dict[str, str]) -> str:
    seen = {reasons.get(factor) for factor in factors}
    if seen == {"not_applicable"}:
        return "not_applicable"
    if seen <= {"no_source", "not_applicable"}:
        return "no_source"
    if "missing_at_as_of" in seen:
        return "missing_at_as_of"
    return "no_source"


def _cycle_block(
    service: Any, cutoff_iso: str, cutoff_epoch: int, bucket: str | None
) -> tuple[dict[str, Any], int, list[str]]:
    series: dict[str, list] = {}
    degraded = ["regime_missing"]
    if bucket == "crypto":
        for factor in C6_FACTORS:
            got = service.series(
                FACTOR_DATASET,
                as_of=cutoff_iso,
                limit=CYCLE_WINDOW_DAYS + 60,
                params={"factor": factor},
            )
            series[factor] = got.get("series") or []
    else:
        # C6 是链上估值（MVRV/NUPL/Puell），只对 crypto 桶有语义；别桶不借 BTC 代理
        degraded.append("c6_not_applicable")
    position = _cycle_position(series, cutoff_epoch)
    block = {
        "quadrant": "unknown",
        "quadrant_prob": dict.fromkeys(_QUADRANTS),
        "c6_cycle_pos": position,
        "next_quadrant_prob": None,
    }
    return block, 1 if position is not None else 0, degraded


def _same_cluster(
    service: Any, symbol: str, bucket: str | None, cutoff_iso: str
) -> tuple[bool | None, bool]:
    leader = _leader_of(bucket)
    if not leader:
        return None, False
    if leader == symbol:
        return True, True
    got = service.fetch(POOL_DATASET, as_of=cutoff_iso, keys=[symbol, leader])
    if got.get("degraded"):
        return None, False
    values = got.get("values") or {}
    mine, head = values.get(symbol), values.get(leader)
    if not mine or not head:
        return None, False
    return mine == head, True


# ── 主入口 ────────────────────────────────────────────────────────


def build_asset_frame(
    symbol: str,
    as_of: Any,
    *,
    bucket: str | None = None,
    service: Any | None = None,
    cache_dir: str | Path | None = None,
    force: bool = False,
    raw_as_of: Any = None,
    fresh_days: int = DEFAULT_FRESH_DAYS,
) -> dict[str, Any]:
    """构建（或命中缓存读取）一个 `AssetFrame v1`。"""
    as_of_norm, cutoff_epoch = frame_cutoff(as_of)
    path = frame_path(cache_dir, symbol, as_of_norm)
    if path.is_file() and not force:
        frame = json.loads(path.read_text(encoding="utf-8"))
        frame.setdefault("lineage", {})["cache_hit"] = True
        return frame

    if service is None:
        from dreambuddy_dal.services.dataset_query import DatasetQueryService  # noqa: PLC0415

        service = DatasetQueryService()

    cutoff_iso = _iso_z(cutoff_epoch)
    resolved_bucket = bucket or _bucket_of(symbol)
    degraded: list[str] = []

    factors = service.fetch(FACTOR_DATASET, as_of=cutoff_iso, keys=list(FRAME_FACTOR_NAMES))
    dims, dim_masks, reasons, dim_reasons = _dims_block(
        factors, resolved_bucket, cutoff_epoch, fresh_days
    )
    if factors.get("degraded"):
        degraded.append("factor_p0_unavailable")

    price_points = service.series(
        PRICE_DATASET, as_of=cutoff_iso, limit=DEFAULT_SERIES_LIMIT, params={"symbol": symbol}
    )
    price, price_mask, price_gap = _price_block(price_points.get("series") or [])
    if price_gap:
        degraded.append("price_source_unavailable")

    cycle, cycle_mask, cycle_degraded = _cycle_block(
        service, cutoff_iso, cutoff_epoch, resolved_bucket
    )
    degraded += cycle_degraded

    same_cluster, pool_ok = _same_cluster(service, symbol, resolved_bucket, cutoff_iso)
    if not pool_ok:
        degraded.append("pool_analysis_unavailable")

    degraded.append("pm_not_symbol_scoped")
    if resolved_bucket is None:
        degraded.append("bucket_unresolved")

    truncated = int((factors.get("lineage") or {}).get("truncated_future_rows") or 0) + int(
        (price_points.get("lineage") or {}).get("truncated_future_rows") or 0
    )
    pit_excluded = int((factors.get("lineage") or {}).get("pit_excluded_rows") or 0) + int(
        (price_points.get("lineage") or {}).get("pit_excluded_rows") or 0
    )
    if truncated > 0:
        logger.warning(
            "asset_frame truncated_future_rows=%s symbol=%s as_of=%s", truncated, symbol, as_of_norm
        )

    frame = {
        "schema": FRAME_SCHEMA,
        "frame_id": f"{symbol}@{as_of_norm}",
        "symbol": symbol,
        "bucket": resolved_bucket or "unknown",
        "layer": _layer_of(symbol, resolved_bucket),
        "same_cluster": same_cluster,
        "as_of": as_of_norm,
        "raw_as_of": None if raw_as_of is None else str(raw_as_of),
        "price": price,
        "dims": dims,
        "market_implied": {
            "pm_link": None,
            "pm_implied_bps": None,
            "pm_liquidity": None,
            "pm_resolved": None,
        },
        "cycle": cycle,
        "mask": {
            **dim_masks,
            "market_implied": 0,
            "cycle": cycle_mask,
            "price": price_mask,
        },
        "reasons": reasons,
        "dim_reasons": dim_reasons,
        "degraded": degraded,
        "lineage": {
            "parser": FRAME_SCHEMA,
            # 不写墙钟时间：同输入两次构建必须字节一致（AC-1）
            "built_at": None,
            "as_of_cutoff_utc": cutoff_iso,
            "truncated_future_rows": truncated,
            "pit_excluded_rows": pit_excluded,
            "source_keys": [FACTOR_DATASET, PRICE_DATASET, POOL_DATASET],
            "analysis_ref": "visual_pool.v2#pool_analysis.v2",
            "panel_db": (factors.get("lineage") or {}).get("locator"),
            "per_key": (factors.get("lineage") or {}).get("per_key") or {},
            "cache_hit": False,
        },
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(frame, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    return frame
