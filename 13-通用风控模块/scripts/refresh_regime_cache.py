#!/usr/bin/env python3
"""13 域 regime 缓存离线刷新脚本
================================

把 54 域 L1 能力（T13 Hurst 持续性 + D-E15 ADX 趋势强度）映射为离散离场
regime（trend / chop / default），写入 `artifacts/regime_cache.json` 供热路径
`core.regime_adapter.CachedRegimeProvider` 消费。

设计（SPEC AC-1/AC-3，对齐经验 100030491「口径单一」）：
  - **离线解耦**：本脚本是唯一触达 54 域的入口；热路径只读缓存，绝不 import 54 域、
    绝不在每 tick 重算 Hurst/ADX（Hurst 需 n≥2000、ADX 需高低价，开销大）。
  - **口径单一**：Hurst 计算 SSoT = 54 域 `l1agg.persistence.metrics.hurst_rs`，
    ADX SSoT = 54 域 `run_capability("D-E15", ...)`；本脚本只做投影与阈值判定，
    不重算统计量。
  - **fail-open**：单 symbol 取数/映射失败 → 该 symbol 降级 default，绝不中断整批
    或抛错；缓存文件过期时热路径同样降级 default。

用法::

    python scripts/refresh_regime_cache.py --symbols BTC,ETH,SOL
    python scripts/refresh_regime_cache.py --symbols BTC --days 400 --adx-threshold 25
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent  # 13-通用风控模块
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
# 54 域根目录（同仓同级）；供离线脚本懒加载，热路径不触达
_REPO_ROOT = BASE_DIR.parent
_L1_ROOT = _REPO_ROOT / "54-L1架构能力聚合层"
if _L1_ROOT.exists() and str(_L1_ROOT) not in sys.path:
    sys.path.insert(0, str(_L1_ROOT))

from core.regime_adapter import (  # noqa: E402
    _DEFAULT_CACHE_PATH,
    DEFAULT_ADX_TREND_THRESHOLD,
    map_l1_caps_to_regime,
)


def build_cache(
    symbols: Iterable[str],
    fetch_caps: Callable[[str], Dict[str, Any]],
    *,
    adx_trend_threshold: float = DEFAULT_ADX_TREND_THRESHOLD,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """把 symbols 的能力块映射为缓存字典（纯函数，可注入 fetch_caps 单测）。

    任何单 symbol 失败都 fail-open 为该 symbol 的 default 条目，不抛出。
    """
    entries: Dict[str, Any] = {}
    for sym in symbols:
        try:
            caps = fetch_caps(sym) or {}
        except Exception:
            caps = {}
        try:
            sig = map_l1_caps_to_regime(sym, caps, adx_trend_threshold=adx_trend_threshold)
        except Exception:
            caps = {}
            sig = map_l1_caps_to_regime(sym, {}, adx_trend_threshold=adx_trend_threshold)
        entries[sym] = {
            "exit_regime": sig.exit_regime,
            "confidence": sig.confidence,
            "source": sig.source,
            "ts": sig.ts,
            "raw": sig.raw,
        }
    ts = (now or datetime.now(timezone.utc)).isoformat()
    return {"_updated": ts, **entries}


def write_cache(path: Path, data: Dict[str, Any]) -> None:
    """原子写缓存（临时文件 + os.replace），避免热路径读到半截 JSON。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _l1_capability_fetcher(symbol: str, *, days: int = 365) -> Dict[str, Any]:
    """从 54 域取 symbol 的 {T13: {hurst}, D-E15: {adx}} 能力块（离线 lazy import）。

    任一步失败都不影响另一项；两项都缺 → 返回空 dict（映射为 default）。
    """
    from l1agg.candles import load as load_candles  # noqa: F401
    from l1agg.capabilities.stats import run_capability
    from l1agg.persistence.metrics import hurst_rs

    cs = load_candles(symbol, days=int(days))
    close: List[float] = [float(x) for x in cs.close if x is not None]
    highs = [float(x) for x in cs.high] if cs.has_ohlc and cs.high else None
    lows = [float(x) for x in cs.low] if cs.has_ohlc and cs.low else None

    caps: Dict[str, Any] = {}

    # T13 Hurst：输入应为收益序列（价格直接算 H≈1.5 无意义）
    try:
        returns = [
            close[i + 1] / close[i] - 1.0 for i in range(len(close) - 1) if close[i] not in (0.0,)
        ]
        if len(returns) >= 64:
            caps["T13"] = {"hurst": hurst_rs(returns)}
    except Exception:
        pass

    # D-E15 ADX：SSoT 在 54 域 run_capability，取 data.capabilities["D-E15"]["adx"]
    try:
        env = run_capability("D-E15", prices=close, highs=highs, lows=lows, symbol=symbol)
        adx = ((env.get("data") or {}).get("capabilities") or {}).get("D-E15", {}).get("adx")
        if adx:
            caps["D-E15"] = {"adx": adx}
    except Exception:
        pass

    return caps


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="刷新 13 域离场 regime 缓存")
    parser.add_argument(
        "--symbols",
        required=True,
        help="逗号分隔的交易对，如 BTC,ETH,SOL（与 22 域账本 inst_id 口径一致）",
    )
    parser.add_argument(
        "--cache-path",
        default=str(_DEFAULT_CACHE_PATH),
        help=f"缓存输出路径（默认 {_DEFAULT_CACHE_PATH}）",
    )
    parser.add_argument("--days", type=int, default=365, help="K 线历史天数（默认 365）")
    parser.add_argument(
        "--adx-threshold",
        type=float,
        default=DEFAULT_ADX_TREND_THRESHOLD,
        help=f"ADX 趋势阈值（默认 {DEFAULT_ADX_TREND_THRESHOLD}）",
    )
    args = parser.parse_args(argv)

    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        parser.error("--symbols 不能为空")

    def _fetch(sym: str) -> Dict[str, Any]:
        try:
            return _l1_capability_fetcher(sym, days=args.days)
        except Exception as exc:  # 单 symbol 取数失败 → fail-open
            print(f"[WARN] {sym} 取数失败，降级 default: {exc}", file=sys.stderr)
            return {}

    data = build_cache(symbols, _fetch, adx_trend_threshold=args.adx_threshold)
    write_cache(Path(args.cache_path), data)

    dist: Dict[str, int] = {}
    for sym in symbols:
        r = data[sym]["exit_regime"]
        dist[r] = dist.get(r, 0) + 1
    print(f"[OK] 写入 {args.cache_path}  symbols={len(symbols)}  dist={dist}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
