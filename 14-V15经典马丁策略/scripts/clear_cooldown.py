#!/usr/bin/env python3
"""受控清除 V15 交易冷却（替代手工改 state，全程可审计）。

背景（2026-12-28 云端事故）：有人直接造了 ``data/v15_state.json.bak-cooldown-clear-*``
并覆盖 state 绕过 48h 冷却，仓库内无任何对应脚本 → 无法回溯谁在何时因何放开风控。
本脚本把该操作固化为唯一入口：

用法：
  python3 scripts/clear_cooldown.py                      # 只查看当前冷却（退出码 2）
  python3 scripts/clear_cooldown.py --confirm --reason "复盘确认误触发"
  python3 scripts/clear_cooldown.py --confirm --reason "..." --reset-losses

审计：``data/audit/cooldown_clear_audit.jsonl`` 追加一行（操作者/主机/原因/前后快照）。
清除动作走 v15_trader.save_state（原子写 + .bak 轮转），运行中的 trader 下一轮
load_state 即生效，无需重启。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

V15_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(V15_ROOT / "core"), str(V15_ROOT / "lib")):
    if _p not in sys.path:
        # 理由：14-V15 子目录非合法包名（中文编号），脚本需按路径导入
        sys.path.insert(0, _p)  # noqa: guard-sys-path

AUDIT_FILE = V15_ROOT / "data" / "audit" / "cooldown_clear_audit.jsonl"
_COOLDOWN_FIELDS = ("cooldown_until", "cooldown_reason", "cooldown_triggered_at")


def _snapshot(state: dict) -> dict:
    return {
        "cooldown_until": state.get("cooldown_until", ""),
        "cooldown_reason": state.get("cooldown_reason", ""),
        "cooldown_triggered_at": state.get("cooldown_triggered_at", ""),
        "consecutive_losses": state.get("consecutive_losses", 0),
        "positions": sorted((state.get("positions") or {}).keys()),
    }


def clear_cooldown(
    *,
    reason: str,
    reset_losses: bool = False,
    actor: str = "",
    audit_file: Path | None = None,
    trader=None,
) -> dict:
    """清空冷却并写审计；返回审计记录。调用前必须已被人工 --confirm。"""
    vt = trader if trader is not None else __import__("v15_trader")
    state = vt.load_state()
    before = _snapshot(state)

    for f in _COOLDOWN_FIELDS:
        state[f] = ""
    if reset_losses:
        state["consecutive_losses"] = 0
    vt.save_state(state)

    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "actor": actor or os.environ.get("USER") or os.environ.get("LOGNAME") or "unknown",
        "host": os.uname().nodename,
        "reason": reason,
        "reset_losses": reset_losses,
        "before": before,
        "after": _snapshot(vt.load_state()),
    }
    af = Path(audit_file) if audit_file is not None else AUDIT_FILE
    af.parent.mkdir(parents=True, exist_ok=True)
    with open(af, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="受控清除 V15 交易冷却")
    ap.add_argument("--confirm", action="store_true", help="确认执行清除（不加则只查看）")
    ap.add_argument("--reason", default="", help="清除原因（写入审计）")
    ap.add_argument("--reset-losses", action="store_true", help="同时把连亏计数清零")
    ap.add_argument("--actor", default="", help="操作者标识（默认取 $USER）")
    ap.add_argument(
        "--audit-file",
        default="",
        help="审计文件路径（默认 data/audit/cooldown_clear_audit.jsonl）",
    )
    args = ap.parse_args(argv)

    vt = __import__("v15_trader")
    audit = Path(args.audit_file) if args.audit_file else AUDIT_FILE
    cur = _snapshot(vt.load_state())

    if not args.confirm:
        print(
            json.dumps(
                {"当前状态": cur, "提示": "未加 --confirm，未做任何修改"}, ensure_ascii=False
            )
        )
        return 2
    if not args.reason.strip():
        print(json.dumps({"错误": "必须写 --reason，审计需要可回溯原因"}, ensure_ascii=False))
        return 2
    if not cur["cooldown_until"]:
        print(json.dumps({"结果": "当前无冷却，无需清除", "当前状态": cur}, ensure_ascii=False))
        return 0

    rec = clear_cooldown(
        reason=args.reason.strip(),
        reset_losses=args.reset_losses,
        actor=args.actor,
        audit_file=audit,
        trader=vt,
    )
    print(
        json.dumps({"结果": "已清除冷却", "审计": rec, "审计文件": str(audit)}, ensure_ascii=False)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
