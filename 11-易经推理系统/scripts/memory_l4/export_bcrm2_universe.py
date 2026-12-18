#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""11 侧公共代币池只读导出（P1-0）。

把 11 的 BCRM2.0 共享币种池导出为只读产物，供 43 逐币宏观因子运行时读取。
不修改任何交易逻辑：仅复用现有 `_load_registry_symbols()`，缺失时回退
`polling_trader.DEFAULT_COINS`（唯一来源，不在 43 侧复制名单）。

用法（在 11-易经推理系统 目录下）：
    python3 scripts/memory_l4/export_bcrm2_universe.py
产物：11-易经推理系统/config/bcrm2_universe.json
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_L4_ROOT = Path(__file__).resolve().parents[2]  # 11-易经推理系统
if str(_L4_ROOT) not in sys.path:
    sys.path.insert(0, str(_L4_ROOT))

from scripts.memory_l4.polling_trader import (  # noqa: E402
    _REGISTRY_PATHS,
    DEFAULT_COINS,
    _load_registry_symbols,
)

_OUT_PATH = _L4_ROOT / "config" / "bcrm2_universe.json"

_CATEGORY_TO_ASSET_CLASS = {
    "crypto": "crypto_usdt",
    "stock": "us_stock",
    "metal": "precious_metal",
}


def _registry_assets() -> dict:
    """解析共享池 enabled 币种的资产类别（只读；损坏/缺失返回空）。"""
    for p in _REGISTRY_PATHS:
        if p is None or not Path(p).exists():
            continue
        try:
            data = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        assets = {}
        for t in data.get("tokens", []) if isinstance(data, dict) else []:
            if not isinstance(t, dict) or not t.get("enabled", True):
                continue
            sym = str(t.get("symbol", "")).strip().upper()
            if not sym:
                continue
            category = str(t.get("category") or "").strip().lower()
            assets[sym] = {
                "category": category or None,
                "asset_class": _CATEGORY_TO_ASSET_CLASS.get(category, "unknown"),
            }
        if assets:
            return assets
    return {}


def build_universe() -> dict:
    """构建共享池快照（只读，幂等）。"""
    registry_symbols = [str(s).strip().upper() for s in (_load_registry_symbols() or []) if s]
    fallback = [str(s).strip().upper() for s in DEFAULT_COINS]
    symbols = registry_symbols or fallback
    # 去重保序
    seen = set()
    deduped = [s for s in symbols if not (s in seen or seen.add(s))]
    return {
        "schema": "bcrm2_universe.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "11-token-registry" if registry_symbols else "11-polling_trader-default_coins",
        "registry_path": "config/token_registry.json",
        "symbols": deduped,
        "fallback_symbols": fallback,
        "assets": _registry_assets(),
        "count": len(deduped),
    }


def main() -> int:
    payload = build_universe()
    _OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(_OUT_PATH) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _OUT_PATH)
    print(
        json.dumps(
            {
                "status": "ok",
                "output": str(_OUT_PATH),
                "source": payload["source"],
                "count": payload["count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
