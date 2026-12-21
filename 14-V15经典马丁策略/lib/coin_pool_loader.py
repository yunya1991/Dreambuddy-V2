#!/usr/bin/env python3
"""动态币池读取器（SPEC-V15-动态币池-季度刷新 §3 / §5）
================================================================

读 ``data/v15_coin_pool.json``（schema ``v15_coin_pool.v1``），校验后返回**稳定序**币池：
顺序一律跟随 40 域 ``asset_universe.json`` 的 ``crypto.members`` 声明序，
季度名次 ``selected[].rank`` 仅供审计，**不得**进入任何排序路径（N5）。

硬约束：
- 只读、无副作用；池文件缺失时**不读** ``asset_classes.py``（跨域只认 JSON 边界）。
- 不 import 40 域代码、不新增 ``sys.path.insert``（B-001 / B-003）。
- 超期（季度末 + 30 天）只降级打 ``pool_stale``，**仍返回池**，不停摆。
"""

from __future__ import annotations

import calendar
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

SCHEMA = "v15_coin_pool.v1"
STALE_GRACE_DAYS = 30

_BASE_DIR = Path(__file__).resolve().parent.parent  # 14-V15经典马丁策略/
_PROJECT_ROOT = _BASE_DIR.parent

DEFAULT_POOL_PATH = _BASE_DIR / "data" / "v15_coin_pool.json"
DEFAULT_UNIVERSE_PATH = _PROJECT_ROOT / "40-周期神经网络系统" / "config" / "asset_universe.json"

_QUARTER_RE = re.compile(r"^(\d{4})Q([1-4])$")


@dataclass(frozen=True)
class CoinPool:
    """池读取结果。``pool`` 为空表示不可用（调用方回落 env）。"""

    pool: Tuple[str, ...] = ()
    as_of_quarter: Optional[str] = None
    generated_at: Optional[str] = None
    selected: Tuple[str, ...] = ()
    carried_over: Tuple[str, ...] = ()
    watchlist: Tuple[str, ...] = ()
    degraded: Tuple[str, ...] = ()
    reason: Optional[str] = None

    @property
    def ok(self) -> bool:
        return bool(self.pool)

    @property
    def context_degraded(self) -> Tuple[str, ...]:
        """并入运行期 context 的降级码（``pool:`` 前缀）。"""
        codes: List[str] = []
        if self.reason and self.reason != "pool_missing":
            codes.append(self.reason)
        codes.extend(self.degraded)
        return tuple(f"pool:{c}" for c in dict.fromkeys(codes))


def _resolve(explicit: Optional[Path], env_key: str, default: Path) -> Path:
    if explicit is not None:
        return Path(explicit)
    env_val = os.environ.get(env_key, "").strip()
    return Path(env_val) if env_val else default


def _quarter_end(quarter: object) -> Optional[datetime]:
    if not isinstance(quarter, str):
        return None
    m = _QUARTER_RE.match(quarter.strip())
    if not m:
        return None
    year, n = int(m.group(1)), int(m.group(2))
    month = n * 3
    return datetime(year, month, calendar.monthrange(year, month)[1], tzinfo=timezone.utc)


def load_members_order(universe_path: Optional[Path] = None) -> Tuple[str, ...]:
    """读 40 域 ``asset_universe.json`` 的 ``classes.crypto.members`` 声明序。

    文件缺失/损坏/结构不符 → 返回 ``()``（调用方据此跳过排序修正）。
    """
    path = _resolve(universe_path, "V15_ASSET_UNIVERSE_PATH", DEFAULT_UNIVERSE_PATH)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return ()
    if not isinstance(raw, dict) or raw.get("schema") != "asset_universe.v1":
        return ()
    classes = raw.get("classes")
    crypto = classes.get("crypto") if isinstance(classes, dict) else None
    members = crypto.get("members") if isinstance(crypto, dict) else None
    if not isinstance(members, list):
        return ()
    return tuple(str(c).strip().upper() for c in members if isinstance(c, str) and c.strip())


def _normalize_symbols(raw: object) -> Optional[List[str]]:
    """``pool`` 字段校验：非空字符串列表，去重后不得与原长不等。"""
    if not isinstance(raw, list) or not raw:
        return None
    out: List[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            return None
        out.append(item.strip().upper())
    if len(set(out)) != len(out):
        return None
    return out


def _coin_names(raw: object) -> Tuple[str, ...]:
    """``selected`` / ``carried_over`` 宽松解析（脏项跳过，不影响整份池）。"""
    if not isinstance(raw, list):
        return ()
    if raw and isinstance(raw[0], dict):
        items = [it.get("coin") if isinstance(it, dict) else None for it in raw]
    else:
        items = raw
    return tuple(
        dict.fromkeys(str(c).strip().upper() for c in items if isinstance(c, str) and c.strip())
    )


def inspect_coin_pool(
    pool_path: Optional[Path] = None,
    universe_path: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> CoinPool:
    """读取并校验池文件；**永不抛异常**，失败以 ``reason`` / ``degraded`` 表达。"""
    now = now or datetime.now(timezone.utc)
    path = _resolve(pool_path, "V15_COIN_POOL_PATH", DEFAULT_POOL_PATH)

    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        # 池未安装是常态：直接回落 env，不读任何跨域文件
        return CoinPool(reason="pool_missing")

    try:
        raw = json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return CoinPool(reason="pool_bad_json")
    if not isinstance(raw, dict):
        return CoinPool(reason="pool_bad_json")
    if raw.get("schema") != SCHEMA:
        return CoinPool(reason="pool_schema_mismatch")

    symbols = _normalize_symbols(raw.get("pool"))
    if symbols is None:
        return CoinPool(reason="pool_malformed")

    # 稳定序：跟随 40 域 members 声明序，非 members 币（持仓外来户）追加尾部
    members = load_members_order(universe_path)
    degraded: List[str] = []
    if members:
        index = {c: i for i, c in enumerate(members)}
        inside = sorted((c for c in symbols if c in index), key=lambda c: index[c])
        outside = [c for c in symbols if c not in index]
        ordered = inside + outside
        if ordered != symbols:
            degraded.append("universe_order_changed")
        pool = tuple(ordered)
    else:
        degraded.append("universe_stale")
        pool = tuple(symbols)

    end = _quarter_end(raw.get("as_of_quarter"))
    if end is None or now - end > timedelta(days=STALE_GRACE_DAYS):
        degraded.append("pool_stale")

    file_degraded = [d for d in (raw.get("degraded") or []) if isinstance(d, str) and d.strip()]
    merged = tuple(dict.fromkeys(degraded + file_degraded))

    return CoinPool(
        pool=pool,
        as_of_quarter=(
            raw.get("as_of_quarter") if isinstance(raw.get("as_of_quarter"), str) else None
        ),
        generated_at=raw.get("generated_at") if isinstance(raw.get("generated_at"), str) else None,
        selected=_coin_names(raw.get("selected")),
        carried_over=_coin_names(raw.get("carried_over")),
        watchlist=_coin_names(raw.get("watchlist")),
        degraded=merged,
        reason=None,
    )


def load_coin_pool(
    pool_path: Optional[Path] = None,
    universe_path: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> Optional[CoinPool]:
    """便捷入口：池不可用时返回 ``None``，调用方回落 ``V15_COINS`` env。"""
    result = inspect_coin_pool(pool_path, universe_path, now)
    return result if result.ok else None


__all__ = [
    "CoinPool",
    "DEFAULT_POOL_PATH",
    "DEFAULT_UNIVERSE_PATH",
    "SCHEMA",
    "STALE_GRACE_DAYS",
    "inspect_coin_pool",
    "load_coin_pool",
    "load_members_order",
]
