#!/usr/bin/env python3
"""刷新 13 域离场 regime 缓存（每日定时）。

职责链：
  22 取「当前持仓 + 账本全部训练标的 + BTC/ETH/SOL 基准」基础币种集合
  → 调用 13 域 ``scripts/refresh_regime_cache.py`` 计算并原子写
  ``13-通用风控模块/artifacts/regime_cache.json`` → 22 ``exit_authority`` 热路径只读缓存。

设计：
  - 覆盖**账本内所有训练标的**（open+closed），使 live 与训练 regime 键一致，
    不再出现「训练用 trend、live 查 default」的静默失配；
  - 凭证缺失/持仓查询失败 → 退化为只刷「账本标的 + 基准」，不阻断；
  - 刷新脚本自身 fail-open（单标的失败降级 default），进程退出码透传。
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_MODULE_DIR = REPO_ROOT / "22-执行引擎中心"
_REFRESH_SCRIPT = REPO_ROOT / "13-通用风控模块" / "scripts" / "refresh_regime_cache.py"
_LEDGER_DB = REPO_ROOT / "22-执行引擎中心" / "runtime" / "position_ledger.db"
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


def _ledger_symbols(db: Path = _LEDGER_DB) -> set[str]:
    """账本全部 inst_id 的基础币种（open+closed）——让 regime 覆盖所有训练标的。"""
    symbols: set[str] = set()
    try:
        if not Path(db).exists():
            return symbols
        conn = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
        try:
            conn.execute("PRAGMA query_only=ON")
            for (inst,) in conn.execute("SELECT DISTINCT inst_id FROM position_lots"):
                base = str(inst or "").split("-")[0].strip().upper()
                if base:
                    symbols.add(base)
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — 账本不可读 → 仅用持仓+基准
        print(f"[WARN] 账本标的读取失败: {exc}", file=sys.stderr)
    return symbols


def main() -> int:
    symbols = sorted(_position_symbols() | _ledger_symbols())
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
