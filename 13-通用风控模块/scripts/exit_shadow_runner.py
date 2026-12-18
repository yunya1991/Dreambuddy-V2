#!/usr/bin/env python3
"""13 域离场影子模式 runner（只观察，绝不下单）
=================================================
读取 22 域持仓账本（只读），用 13 域 ExitEngine 对真实持仓给出"若不干预会怎样"的
离场决策，写入审计 JSONL 供前向验证。**不下单、不写账本、不改任何生产状态。**

用法::

    python3 exit_shadow_runner.py --once
    python3 exit_shadow_runner.py --interval 300
"""

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]  # 13-通用风控模块
REPO = BASE.parent
sys.path.insert(0, str(BASE))

from core.context import Direction, PositionState  # noqa: E402
from core.exit_engine import ExitEngine  # noqa: E402
from core.regime_adapter import resolve_exit_regime  # noqa: E402
from core.registry import RuleRegistry  # noqa: E402
from rules.exit_rules import register_default_exit_rules  # noqa: E402

try:  # 11 域 shadow 离场信号只读旁证（FAIL-OPEN：缺文件/异常不阻塞影子巡检）
    from core.yijing_shadow_exit import latest_by_symbol as _ying_latest  # noqa: E402
    from core.yijing_shadow_exit import load_shadow_exits as _ying_load  # noqa: E402
except Exception:  # pragma: no cover
    _ying_latest = None
    _ying_load = None

# 标定得到的保守参数（2026-12-01 回测，详见 docs/TECHNICAL_DESIGN.md）
# 注意：50/23 域是波段持仓（实盘常见 12~17 天），max_hold_time 需按域标定，
# 此处放宽到 30 天仅供影子观察，避免 P0 误判全部强制平仓。
DEFAULT_EXIT_CONFIG = {
    "max_loss_stop": {"max_loss_margin_pct": 0.5},
    "max_hold_time": {"max_hold_sec": 30 * 86400},
    "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.04},
    "take_profit_barrier": {"tp_method": "pct", "take_profit_pct": 0.06, "tp_reduce_frac": 0.5},
    "time_barrier": {"time_barrier_sec": 86400, "time_barrier_min_profit_pct": 0.01},
    "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.025},
    # regime 覆盖层（结构与基础配置同构，按规则名覆盖）：
    #   trend → Chandelier 滚动极值跟踪，让趋势利润奔跑（修复趋势期跑输 OCO）
    #   chop  → 紧跟踪，快速锁定震荡浮盈
    #   无缓存/缺数据 → default，用上方基础参数集
    "exit_regimes": {
        "trend": {
            "trailing_stop": {
                "trailing_method": "chandelier",
                "trailing_arm_pct": 0.01,
                "chandelier_N": 22,
                "chandelier_k": 3.0,
            },
            # 趋势期豁免时间类离场：放宽 max_hold / time_barrier，让波段利润奔跑
            "max_hold_time": {"max_hold_sec": 365 * 86400},
            "time_barrier": {"time_barrier_sec": 365 * 86400, "time_barrier_min_profit_pct": 0.01},
        },
        "chop": {
            "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.02},
        },
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ms(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            return {"positions": {}}
    return {"positions": {}}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    tmp.replace(path)


def fetch_mark_prices(inst_ids, timeout: int = 8) -> dict:
    """从 OKX 公共行情取标记价；失败返回空 dict（调用方回退账本最新成交价）"""
    import urllib.request

    out = {}
    for inst in inst_ids:
        try:
            url = f"https://www.okx.com/api/v5/market/ticker?instId={inst}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            data = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
            rows = data.get("data") or []
            if rows:
                out[inst] = float(rows[0]["last"])
        except Exception:
            continue
    return out


def collect_positions(db_path: Path, default_leverage: float = 1.0, mark_map: dict = None):
    """只读读取 22 域 open 持仓；标记价优先用外部行情，回退账本最新成交价"""
    mark_map = mark_map or {}
    uri = f"file:{db_path}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT inst_id,pos_side,qty,avg_entry,opened_at,source "
            "FROM positions WHERE status='open' AND entry_known=1 AND qty>0 AND avg_entry>0"
        ).fetchall()
        out = []
        for r in rows:
            last = con.execute(
                "SELECT px FROM fills WHERE inst_id=? AND pos_side=? ORDER BY ts DESC LIMIT 1",
                (r["inst_id"], r["pos_side"]),
            ).fetchone()
            mark = mark_map.get(r["inst_id"]) or (
                float(last["px"]) if last and last["px"] else float(r["avg_entry"])
            )
            out.append(
                {
                    "inst_id": r["inst_id"],
                    "pos_side": r["pos_side"],
                    "qty": float(r["qty"]),
                    "avg_entry": float(r["avg_entry"]),
                    "opened_at": r["opened_at"],
                    "source": r["source"],
                    "mark_px": float(mark),
                    "leverage": default_leverage,
                }
            )
        return out
    finally:
        con.close()


def run_once(
    db_path: Path, state_path: Path, audit_path: Path, config: dict, price_source: str = "ledger"
) -> dict:
    state = load_state(state_path)
    positions = collect_positions(db_path)
    if price_source == "okx" and positions:
        mm = fetch_mark_prices([p["inst_id"] for p in positions])
        if mm:
            positions = collect_positions(db_path, mark_map=mm)

    reg = RuleRegistry()
    register_default_exit_rules(reg, {})
    engine = ExitEngine(registry=reg, config=config)

    # 11 域「建议离场但未执行」的只读旁证（不参与 13 决策，仅随审计落盘）
    ying_shadow = {}
    if _ying_load is not None:
        try:
            ying_shadow = _ying_latest(_ying_load(days=2, max_age_sec=86400))
        except Exception:
            ying_shadow = {}

    now_ts = time.time()
    summary = {
        "ts": _now(),
        "positions": len(positions),
        "actions": {},
        "decisions": [],
        "yijing_shadow_symbols": len(ying_shadow),
    }
    audit_path.parent.mkdir(parents=True, exist_ok=True)

    with audit_path.open("a") as fh:
        for p in positions:
            key = f"{p['inst_id']}|{p['pos_side']}"
            st = state["positions"].get(key, {})
            entry = float(st.get("entry_price") or p["avg_entry"])
            sign = 1 if p["pos_side"] == "long" else -1
            pnl_pct = (p["mark_px"] - entry) / entry * sign if entry > 0 else 0.0

            # 解析离场 regime（fail-open：无缓存/异常 → "default"，永不抛错）
            regime = resolve_exit_regime(p["inst_id"]).exit_regime

            pos = PositionState(
                coin=p["inst_id"],
                side=Direction.LONG if sign == 1 else Direction.SHORT,
                entry_price=entry,
                current_price=p["mark_px"],
                unrealized_pnl_pct=pnl_pct,
                leverage=p["leverage"],
                atr_pct=float(st.get("atr_pct", 0.02)),
                position_age_sec=max(0.0, now_ts - _ms(p["opened_at"])) if p["opened_at"] else 0.0,
                mfe_pnl_pct=float(st.get("mfe_pnl_pct", 0.0)),
                trailing_armed=bool(st.get("trailing_armed", False)),
                trailing_stop_price=float(st.get("trailing_stop_price", 0.0)),
                # Chandelier 自维护滚动窗口：跨进程 tick 持久化
                metadata={"_px_window": list(st.get("px_window", []))},
            )

            res = engine.check(pos, exit_regime=regime)

            state["positions"][key] = {
                "entry_price": entry,
                "opened_at": p["opened_at"],
                "mfe_pnl_pct": pos.mfe_pnl_pct,
                "trailing_armed": pos.trailing_armed,
                "trailing_stop_price": pos.trailing_stop_price,
                "px_window": pos.metadata.get("_px_window", []),
                "atr_pct": pos.atr_pct,
                "atr_source": st.get("atr_source")
                or ("state" if "atr_pct" in st else "default_constant_2pct"),
                "window_period": st.get("window_period") or "60s_service_tick",
                "exit_regime": regime,
                "last_px": p["mark_px"],
                "last_pnl_pct": pnl_pct,
                "updated_at": _now(),
            }

            action = res.action.value
            summary["actions"][action] = summary["actions"].get(action, 0) + 1
            rec = {
                "ts": _now(),
                "inst_id": p["inst_id"],
                "pos_side": p["pos_side"],
                "source": p["source"],
                "entry": entry,
                "mark_px": p["mark_px"],
                "pnl_pct": round(pnl_pct, 6),
                "exit_regime": regime,
                "action": action,
                "priority": res.priority.value,
                "reason": res.reason,
                "reduce_frac": res.reduce_frac,
                "mfe_pnl_pct": pos.mfe_pnl_pct,
                "trailing_armed": pos.trailing_armed,
                "trailing_stop_price": pos.trailing_stop_price,
                "candidate_stop_price": (res.details or {}).get("candidate_stop_price"),
                "atr_pct": pos.atr_pct,
                "atr_source": st.get("atr_source")
                or ("state" if "atr_pct" in st else "default_constant_2pct"),
                "window_period": st.get("window_period") or "60s_service_tick",
                "window_samples": len(pos.metadata.get("_px_window", [])),
                "net_pnl_after_fee": None,
                "fee_total": None,
                "shadow": True,
                "executed": False,
                # 11 域 shadow 离场旁证（只读；无信号为 None）
                "yijing_shadow_exit": ying_shadow.get(p["inst_id"]),
            }
            summary["decisions"].append(rec)
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    save_state(state_path, state)
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--db", default=str(REPO / "22-执行引擎中心" / "runtime" / "position_ledger.db")
    )
    ap.add_argument("--state", default=str(BASE / "runtime" / "shadow" / "state.json"))
    ap.add_argument("--audit", default=str(BASE / "runtime" / "shadow" / "shadow_decisions.jsonl"))
    ap.add_argument("--config", default="", help="退出规则配置 JSON（可选）")
    ap.add_argument(
        "--price-source",
        choices=["okx", "ledger"],
        default="okx",
        help="标记价来源：okx 公共行情（失败回退账本）或 ledger",
    )
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=int, default=300)
    args = ap.parse_args()

    config = DEFAULT_EXIT_CONFIG
    if args.config and os.path.exists(args.config):
        config = json.loads(Path(args.config).read_text())

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"[shadow] 账本不存在，跳过: {db_path}")
        return 1

    while True:
        s = run_once(
            db_path, Path(args.state), Path(args.audit), config, price_source=args.price_source
        )
        print(f"[shadow] {s['ts']} positions={s['positions']} actions={s['actions']}")
        if args.once:
            break
        time.sleep(max(30, args.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
