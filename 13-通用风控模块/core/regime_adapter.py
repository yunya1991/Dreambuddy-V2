"""13 域离场 regime 适配器
========================

把 54 域 L1 能力（T13 Hurst regime + D-E15 ADX 趋势强度）映射为离散离场 regime
标签，供 13 域离场规则按 regime 加载不同参数集。

设计原则（SPEC AC-3 / NFR-6）：
  - **热路径解耦**：`resolve_exit_regime` 默认走缓存 provider，模块级不 import 54 域，
    绝不在每 tick 同步触发 54 域重计算（Hurst 需 n≥2000、ADX 需 K 线，开销大）。
  - **fail-open**：54 域能力缺失 / 低置信 / 调用失败 / 缓存损坏 → 一律降级为
    `default`（保守默认参数集），永不抛错阻断离场。
  - **口径单一**：只做字段投影与阈值判定，不重算统计量（对齐经验 100030491
    「先选定口径再改代码」）。Hurst/ADX 的计算 SSoT 在 54 域。

54 域能力刷新由离线脚本 `scripts/refresh_regime_cache.py` 周期性执行，写入
`artifacts/regime_cache.json`；本模块只读缓存。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Literal, Optional, Protocol

# ---------------------------------------------------------------------------
# 类型与常量
# ---------------------------------------------------------------------------

ExitRegime = Literal["trend", "chop", "default"]

# 54 域 T13 Hurst regime 取值集合（见 l1agg/persistence/metrics.py）
_HURST_TREND = "persistent"
_HURST_CHOP = ("anti_persistent", "random_walk")

# ADX 默认趋势阈值：ADX≥25 视为有趋势（经典 Wilder 口径）
DEFAULT_ADX_TREND_THRESHOLD = 25.0

_DEFAULT_CACHE_PATH = Path(__file__).resolve().parent.parent / "artifacts" / "regime_cache.json"


@dataclass(frozen=True)
class RegimeSignal:
    """离场 regime 信号（不可变，避免热路径被意外改写）。"""

    symbol: str
    exit_regime: ExitRegime
    confidence: float  # 0.0 ~ 1.0
    source: str  # "l1" / "cache" / "default"
    ts: str  # ISO8601 UTC
    raw: Dict[str, Any] = field(default_factory=dict)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_signal(symbol: str) -> RegimeSignal:
    """fail-open 降级信号：default regime，零置信。"""
    return RegimeSignal(
        symbol=symbol,
        exit_regime="default",
        confidence=0.0,
        source="default",
        ts=_now_iso(),
        raw={},
    )


# ---------------------------------------------------------------------------
# 54 域能力块 → 离散 regime（纯函数，可单测）
# ---------------------------------------------------------------------------


def map_l1_caps_to_regime(
    symbol: str,
    caps: Dict[str, Any],
    *,
    adx_trend_threshold: float = DEFAULT_ADX_TREND_THRESHOLD,
) -> RegimeSignal:
    """把 54 域能力块字典映射为离场 regime 信号。

    caps 结构（与 l1agg/trading/paper_replay.py 一致）：
        caps["T13"]["hurst"] = {h, regime, confidence, regime_displayable, n, ...}
        caps["D-E15"]["adx"]  = {adx, plus_di, minus_di, ...}

    映射规则：
      1. Hurst 可展示 + persistent + ADX≥阈值 → trend（高置信）
      2. Hurst 可展示 + (anti_persistent | random_walk) → chop（高置信）
      3. Hurst 不可信，仅 ADX≥阈值 → trend（中置信，ADX 兜底）
      4. Hurst 不可信，仅 ADX<阈值 → chop（中置信，ADX 兜底）
      5. 其余（能力缺失/损坏/异常）→ default（零置信，fail-open）

    任何字段缺失或类型异常都不会抛错，统一降级 default。
    """
    try:
        hurst = (caps.get("T13") or {}).get("hurst") or {}
        h_regime = hurst.get("regime")
        h_displayable = bool(hurst.get("regime_displayable"))
        h_confident = hurst.get("confidence") == "high"

        adx_block = (caps.get("D-E15") or {}).get("adx") or {}
        adx14 = adx_block.get("adx")
        adx_val = float(adx14) if adx14 is not None else None
    except (TypeError, ValueError, AttributeError):
        return default_signal(symbol)

    # 1. Hurst 可信 + persistent + ADX 确认 → trend
    if (
        h_displayable
        and h_confident
        and h_regime == _HURST_TREND
        and adx_val is not None
        and adx_val >= adx_trend_threshold
    ):
        return RegimeSignal(
            symbol, "trend", 0.9, "l1", _now_iso(), {"hurst": h_regime, "adx14": adx_val}
        )

    # 2. Hurst 可信 + 均值回归/随机 → chop
    if h_displayable and h_confident and h_regime in _HURST_CHOP:
        return RegimeSignal(
            symbol, "chop", 0.8, "l1", _now_iso(), {"hurst": h_regime, "adx14": adx_val}
        )

    # 3/4. Hurst 不可信，ADX 兜底
    if adx_val is not None:
        if adx_val >= adx_trend_threshold:
            return RegimeSignal(symbol, "trend", 0.5, "l1", _now_iso(), {"adx14": adx_val})
        return RegimeSignal(symbol, "chop", 0.5, "l1", _now_iso(), {"adx14": adx_val})

    # 5. 全缺 → default
    return default_signal(symbol)


# ---------------------------------------------------------------------------
# Provider 抽象与缓存实现
# ---------------------------------------------------------------------------


class RegimeProvider(Protocol):
    def get(self, symbol: str) -> RegimeSignal:  # pragma: no cover - 协议
        ...


class CachedRegimeProvider:
    """读离线刷新脚本写入的 regime 缓存 JSON。

    缓存结构：
        {
          "_updated": "2026-12-01T10:00:00+00:00",
          "BTC": {"exit_regime": "trend", "confidence": 0.9, "source": "l1",
                  "ts": "...", "raw": {...}},
          ...
        }

    未命中 / 过期 / 坏 JSON / 读异常 → 返回 default，永不抛错。
    """

    # 缓存由每日定时脚本刷新，TTL 必须覆盖刷新周期（24h），否则每天只有刷新后
    # 1 小时内能命中 trend/chop，其余时间全部降级 default（2026-12-01 修正）。
    def __init__(self, cache_path: Path, ttl_sec: int = 86400) -> None:
        self.cache_path = Path(cache_path)
        self.ttl_sec = ttl_sec

    def get(self, symbol: str) -> RegimeSignal:
        try:
            if not self.cache_path.exists():
                return default_signal(symbol)
            data = json.loads(self.cache_path.read_text())
            if not isinstance(data, dict):
                return default_signal(symbol)

            updated = _parse_iso(data.get("_updated"))
            if updated is not None:
                age = (datetime.now(timezone.utc) - updated).total_seconds()
                if age > self.ttl_sec:
                    return default_signal(symbol)  # 过期 → 降级

            entry = data.get(symbol)
            if not isinstance(entry, dict):
                return default_signal(symbol)

            regime = entry.get("exit_regime")
            if regime not in ("trend", "chop", "default"):
                return default_signal(symbol)

            return RegimeSignal(
                symbol=symbol,
                exit_regime=regime,  # type: ignore[arg-type]
                confidence=float(entry.get("confidence", 0.0)),
                source=str(entry.get("source", "cache")),
                ts=str(entry.get("ts", _now_iso())),
                raw=dict(entry.get("raw", {})),
            )
        except Exception:
            return default_signal(symbol)


class L1CapabilityRegimeProvider:
    """直接消费 54 域能力块的 provider（供离线刷新脚本 / 测试用）。

    fetcher(symbol) -> caps dict；fetcher 抛错 → default。
    热路径不要用这个（每 tick 调 54 域太重）；用 CachedRegimeProvider。
    """

    def __init__(
        self,
        fetcher: Callable[[str], Dict[str, Any]],
        *,
        adx_trend_threshold: float = DEFAULT_ADX_TREND_THRESHOLD,
    ) -> None:
        self._fetcher = fetcher
        self._adx_threshold = adx_trend_threshold

    def get(self, symbol: str) -> RegimeSignal:
        try:
            caps = self._fetcher(symbol)
        except Exception:
            return default_signal(symbol)
        return map_l1_caps_to_regime(symbol, caps, adx_trend_threshold=self._adx_threshold)


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------


def resolve_exit_regime(
    symbol: str,
    provider: Optional[RegimeProvider] = None,
) -> RegimeSignal:
    """热路径入口：解析某 symbol 的离场 regime，永不抛错。

    默认走本地缓存（离线脚本刷新）；provider 故障 → default 降级。
    """
    if provider is None:
        provider = CachedRegimeProvider(_DEFAULT_CACHE_PATH)
    try:
        sig = provider.get(symbol)
        if sig.exit_regime not in ("trend", "chop", "default"):
            return default_signal(symbol)
        return sig
    except Exception:
        return default_signal(symbol)


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _parse_iso(ts: Any) -> Optional[datetime]:
    if not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
