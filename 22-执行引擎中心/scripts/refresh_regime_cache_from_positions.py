#!/usr/bin/env python3
"""按当前真实持仓刷新 13 域离场 regime 缓存（每日定时）。

职责链：
  22 读 OKX 真实持仓（22 是持仓 SSoT）→ 取基础币种集合（含 BTC/ETH/SOL 基线）
  → 调用 13 域 ``scripts/refresh_regime_cache.py`` 计算并原子写
  ``13-通用风控模块/artifacts/regime_cache.json`` → 22 ``exit_authority`` 热路径只读缓存。

设计：
  - 只刷新「当前持有 + 主要基准」标的，避免每日对全量标的重算（Hurst/ADX 开销大）；
  - 凭证缺失/持仓查询失败 → 退化为只刷基准币种，不阻断；
  - 刷新脚本自身 fail-open（单标的失败降级 default），进程退出码透传。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_MODULE_DIR = REPO_ROOT / "22-执行引擎中心"
_REFRESH_SCRIPT = REPO_ROOT / "13-通用风控模块" / "scripts" / "refresh_regime_cache.py"
BASELINE_SYMBOLS = ("BTC", "ETH", "SOL")

if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))


def _position_symbols() -> set[str]:
    symbols: set[str] = set(BASELINE_SYMBOLS)
    try:
        from executors.credentials import load_okx_config  # noqa: PLC0415
        from executors.okx_client import OKXSimulatedClient  # noqa: PLC0415

        cfg = load_okx_config()
        if not cfg:
            return symbols
        resp = OKXSimulatedClient(cfg).get_positions()
        for row in (resp or {}).get("positions") or []:
            base = str(row.get("inst_id") or "").split("-")[0].strip().upper()
            if base:
                symbols.add(base)
    except Exception as exc:  # noqa: BLE001 — 持仓不可用 → 只刷基准
        print(f"[WARN] 持仓读取失败，仅刷新基准币种: {exc}", file=sys.stderr)
    return symbols


def main() -> int:
    symbols = sorted(_position_symbols())
    cmd = [
        sys.executable,
        str(_REFRESH_SCRIPT),
        "--symbols",
        ",".join(symbols),
    ]
    print(f"[refresh] symbols={','.join(symbols)}", flush=True)
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.stdout.strip():
        print(result.stdout.strip(), flush=True)
    if result.returncode != 0 and result.stderr.strip():
        print(result.stderr.strip(), file=sys.stderr)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
