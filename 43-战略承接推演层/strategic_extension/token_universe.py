# -*- coding: utf-8 -*-
"""43 逐币宏观因子 — 币种池读取（P1-1）。

运行时不复制币种名单：直接读 11 域 BCRM2.0 共享池。

来源优先级：
1. 11 实时共享池 `config/token_registry.json`（enabled symbols，唯一 SSoT）
2. 11 只读导出产物 `11-易经推理系统/config/bcrm2_universe.json` 的 `symbols`
3. 同一产物的 `fallback_symbols`（由 11 polling_trader.DEFAULT_COINS 生成）
4. 全部缺失 → 空池 + `source=unavailable`（fail-open，不猜默认值；由发布闸门拦截）

刷新：内存缓存 8h（与 11 一致），`force=True` 立即重读；池变更写入 `changed` 供观测。
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTRY_PATH = Path(
    os.environ.get("TOKEN_REGISTRY_PATH") or str(_REPO_ROOT / "config" / "token_registry.json")
)
DEFAULT_ARTIFACT_PATH = Path(
    os.environ.get("BCRM2_UNIVERSE_PATH")
    or str(_REPO_ROOT / "11-易经推理系统" / "config" / "bcrm2_universe.json")
)
DEFAULT_TTL_SECONDS = 28800  # 8 小时，与 11 共享池一致

_SOURCE_REGISTRY = "11-token-registry"
_SOURCE_ARTIFACT = "11-bcrm2-universe-artifact"
_SOURCE_DEFAULT = "11-polling-trader-default-coins"
_SOURCE_UNAVAILABLE = "unavailable"

# 11 registry category → 43 五维资产类（strategy_algo_layer.ASSET_CLASSES）
_CATEGORY_TO_ASSET_CLASS = {
    "crypto": "crypto_usdt",
    "stock": "us_stock",
    "metal": "precious_metal",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dedup_upper(symbols) -> list:
    seen = set()
    out = []
    for s in symbols or []:
        sym = str(s).strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
    return out


def _read_registry_symbols(path: Path) -> list:
    """按 11 `_load_registry_symbols()` 语义解析 enabled 币种；失败返回空。"""
    return _read_registry_entries(path)[0]


def _read_registry_entries(path: Path) -> tuple:
    """解析 enabled 币种及资产类别；返回 (symbols, assets)。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return [], {}
    tokens = data.get("tokens") if isinstance(data, dict) else None
    if not isinstance(tokens, list):
        return [], {}
    out = []
    assets: Dict[str, Dict[str, Any]] = {}
    for t in tokens:
        if isinstance(t, dict):
            if not t.get("enabled", True):
                continue
            sym = str(t.get("symbol", "")).strip().upper()
            if sym:
                out.append(sym)
                category = str(t.get("category") or "").strip().lower()
                assets[sym] = {
                    "category": category or None,
                    "asset_class": _CATEGORY_TO_ASSET_CLASS.get(category, "unknown"),
                }
        elif isinstance(t, str) and t.strip():
            sym = t.strip().upper()
            out.append(sym)
            assets[sym] = {"category": None, "asset_class": "unknown"}
    return _dedup_upper(out), assets


def _read_artifact(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


class TokenUniverse:
    """共享币种池读取器（带 TTL 缓存与变更可观测）。"""

    def __init__(
        self,
        registry_path: Optional[Path] = None,
        artifact_path: Optional[Path] = None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        self.registry_path = Path(registry_path or DEFAULT_REGISTRY_PATH)
        self.artifact_path = Path(artifact_path or DEFAULT_ARTIFACT_PATH)
        self.ttl_seconds = max(0, int(ttl_seconds))
        self._lock = threading.Lock()
        self._snapshot: Optional[Dict[str, Any]] = None
        self._loaded_monotonic: float = 0.0

    def load(self, force: bool = False) -> Dict[str, Any]:
        with self._lock:
            age = time.monotonic() - self._loaded_monotonic if self._snapshot else None
            if (
                not force
                and self._snapshot is not None
                and age is not None
                and age < self.ttl_seconds
            ):
                cached = dict(self._snapshot)
                cached["from_cache"] = True
                cached["cache_age_seconds"] = round(age, 3)
                cached["changed"] = False
                return cached

            snapshot = self._build_snapshot()
            prev = self._snapshot
            snapshot["changed"] = bool(
                prev is not None and prev.get("symbols") != snapshot.get("symbols")
            )
            snapshot["from_cache"] = False
            snapshot["cache_age_seconds"] = 0.0
            self._snapshot = snapshot
            self._loaded_monotonic = time.monotonic()
            return dict(snapshot)

    def _build_snapshot(self) -> Dict[str, Any]:
        base: Dict[str, Any] = {
            "schema": "token_universe.v1",
            "symbols": [],
            "assets": {},
            "count": 0,
            "source": _SOURCE_UNAVAILABLE,
            "registry_path": str(self.registry_path),
            "artifact_path": str(self.artifact_path),
            "generated_at": None,
            "loaded_at": _now_iso(),
            "error": None,
        }

        symbols, assets = _read_registry_entries(self.registry_path)
        if symbols:
            base.update({"symbols": symbols, "assets": assets, "source": _SOURCE_REGISTRY})
            return self._finish(base)

        artifact = _read_artifact(self.artifact_path)
        if artifact is not None:
            base["generated_at"] = artifact.get("generated_at")
            artifact_symbols = _dedup_upper(artifact.get("symbols"))
            artifact_assets = artifact.get("assets")
            if artifact_symbols:
                base.update(
                    {
                        "symbols": artifact_symbols,
                        "assets": artifact_assets if isinstance(artifact_assets, dict) else {},
                        "source": _SOURCE_ARTIFACT,
                    }
                )
                return self._finish(base)
            fallback = _dedup_upper(artifact.get("fallback_symbols"))
            if fallback:
                base.update(
                    {
                        "symbols": fallback,
                        "assets": artifact_assets if isinstance(artifact_assets, dict) else {},
                        "source": _SOURCE_DEFAULT,
                    }
                )
                return self._finish(base)

        base["error"] = (
            "shared_pool_unavailable: registry and bcrm2_universe artifact missing/empty"
        )
        return self._finish(base)

    @staticmethod
    def _finish(snapshot: Dict[str, Any]) -> Dict[str, Any]:
        snapshot["count"] = len(snapshot["symbols"])
        return snapshot


_default_universe: Optional[TokenUniverse] = None
_default_lock = threading.Lock()


def get_universe(force: bool = False) -> Dict[str, Any]:
    """模块级单例读取快照（8h 缓存）。"""
    global _default_universe
    with _default_lock:
        if _default_universe is None:
            _default_universe = TokenUniverse()
        reader = _default_universe
    return reader.load(force=force)
