#!/usr/bin/env python3
"""23 域真实下单受控验证（开仓 → 平仓闭环）。

定位：dream-signal-chain-diagnosis 的「链路端到端」验收工具。
用途：当 23 链路被排查出「恒定值 / 不生效 / 不开仓」，并已确认是信号层（非执行层）
      问题时，用本脚本一次性验证 决策 → 13 风控 → 16 定容 → 22 执行 → 落账 → 平仓
      全链路是否可用。它验证「链路能不能下单」，不替代策略信号。

安全设计（默认安全，必须显式放行才真实下单）：
  - 默认 dry-run（shadow_only，仅跑 13 风控，不产生任何真实订单）。
  - 仅 `--live` 才真实下单，且名义额必须 <= --max-notional-usdt（默认 200U）。
  - 同标的已有持仓 → 直接拒绝（避免叠加 / 方向冲突）。
  - try/finally 兜底平仓；结束后复查 flat，残留则退出码 4。
  - dry-run 审计写临时文件，不污染生产 gateway.jsonl；live 正常写生产审计。

用法（云端推荐）：
  sudo -n -u luke -H /home/luke/venv-trading/bin/python \
    .trae/skills/dream-signal-chain-diagnosis/scripts/verify_23_real_order.py \
    --live --inst BTC-USDT-SWAP --notional-usdt 50

本地 dry-run 自检：
  python3 .trae/skills/dream-signal-chain-diagnosis/scripts/verify_23_real_order.py --inst BTC-USDT-SWAP

退出码：0 成功 / 2 安全拒绝 / 3 执行失败 / 4 残留持仓 / 5 环境错误
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path


def _repo_root() -> Path:
    """脚本位于 <repo>/.trae/skills/<skill>/scripts/x.py，向上 4 级即仓库根。"""
    here = Path(__file__).resolve()
    candidates = [here.parents[4], Path("/home/luke/dreambuddy")]
    for root in candidates:
        if (root / "22-执行引擎中心" / "trade_execution_gateway.py").exists():
            return root
    raise SystemExit("环境错误：找不到仓库根（22-执行引擎中心/trade_execution_gateway.py）")


def _bootstrap_path(root: Path) -> None:
    engine = root / "22-执行引擎中心"
    evo = root / "23-四层闭环自进化交易架构"
    for p in (str(engine), str(engine / "executors"), str(evo)):
        if p not in sys.path:
            sys.path.insert(0, p)  # noqa: guard-sys-path — 存量脚本随 SKILL 提升入库，未改导入方式


def _log(msg: str) -> None:
    print(f"[verify23] {msg}", file=sys.stderr, flush=True)


def _parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="23 域真实下单受控验证（开→平闭环）")
    ap.add_argument("--inst", default="BTC-USDT-SWAP", help="合约标的（默认 BTC-USDT-SWAP）")
    ap.add_argument("--direction", default="long", choices=["long", "short"], help="方向")
    ap.add_argument("--notional-usdt", type=float, default=50.0, help="名义额 USDT（默认 50）")
    ap.add_argument(
        "--max-notional-usdt", type=float, default=200.0, help="安全上限 USDT（默认 200）"
    )
    ap.add_argument("--leverage", type=int, default=3, help="杠杆（默认 3）")
    ap.add_argument("--domain", default="23", help="域（默认 23）")
    ap.add_argument("--hold-seconds", type=float, default=4.0, help="开仓后持有秒数再平仓")
    ap.add_argument(
        "--live", action="store_true", help="真实下单（不加则 shadow 干跑，不产生订单）"
    )
    return ap.parse_args()


def _snapshot(client, inst: str) -> dict:
    ticker = client.get_ticker(inst)
    price = float(ticker.get("last") or 0)
    info = client.get_instrument(inst)
    ct_val = float(info.get("ct_val") or info.get("ctVal") or 0.01)
    lot_sz = float(info.get("lot_sz") or info.get("lotSz") or 0.01)
    min_sz = float(info.get("min_sz") or info.get("minSz") or lot_sz)
    balance = client.get_balance()
    avail = float(((balance.get("assets") or {}).get("USDT") or {}).get("avail") or 0)
    positions = client.get_positions(inst).get("positions") or []
    mine = [
        p
        for p in positions
        if str(p.get("instId") or p.get("inst_id") or p.get("symbol") or "") == inst
    ]
    held = sum(float(p.get("pos") or p.get("sz") or 0) for p in mine)
    return {
        "price": price,
        "ct_val": ct_val,
        "lot_sz": lot_sz,
        "min_sz": min_sz,
        "avail": avail,
        "held": held,
        "positions": mine,
    }


def _round_qty(raw: float, lot_sz: float, min_sz: float) -> float:
    if lot_sz <= 0:
        lot_sz = 0.01
    steps = round(raw / lot_sz)
    qty = round(steps * lot_sz, 10)
    if qty < min_sz:
        qty = min_sz
    return qty


def _decision(
    inst: str,
    direction: str,
    action: str,
    qty: float,
    notional: float,
    leverage: int,
    domain: str,
    mode: str,
    reason: str,
) -> dict:
    from dreambuddy_evolution.execution.decision_signal import (
        build_entry_decision,
        build_exit_decision,
    )

    if action == "open":
        dec = build_entry_decision(
            symbol=inst,
            direction=direction,
            confidence=0.65,
            notional_usdt=notional,
            tier="probe",
            reason=reason,
            source_tag=f"evo{domain}",
            d_star=direction,
            ri=0.65,
            l4_v=0.0,
            regime="unknown",
        )
    else:
        dec = build_exit_decision(
            symbol=inst,
            direction=direction,
            sz=qty,
            notional_usdt=notional,
            reduce_ratio=1.0,
            reason=reason,
            d_star=direction,
            regime="unknown",
            mode=mode,
        )
    dec["sz"] = qty
    dec["source"] = f"{domain}-evolution"
    dec["mode"] = mode
    payload = dec.get("payload")
    if isinstance(payload, dict):
        payload["sz"] = qty
        payload["leverage"] = leverage
        payload["notional_usdt"] = notional
        payload["position_tier"] = "probe"
        payload["position_mult"] = 1.0
        payload["d_star"] = direction
        payload["ri"] = 0.65
        payload["l4_v"] = 0.0
        payload["regime"] = "unknown"
    return dec


def _result_dict(res) -> dict:
    d = res.__dict__ if hasattr(res, "__dict__") else dict(res)
    return {k: d.get(k) for k in ("passed", "executed", "reason", "reason_code", "order_result")}


def main() -> int:
    args = _parse_args()
    root = _repo_root()
    _bootstrap_path(root)

    from credentials import load_okx_config  # noqa: E402
    from executors.okx_client import OKXSimulatedClient  # noqa: E402
    from trade_execution_gateway import TradeExecutionGateway  # noqa: E402

    live = args.live
    if args.notional_usdt <= 0:
        _log("拒绝：notional 必须 > 0")
        return 2
    if live and args.notional_usdt > args.max_notional_usdt:
        _log(f"拒绝：notional {args.notional_usdt} > 上限 {args.max_notional_usdt}")
        return 2

    try:
        client = OKXSimulatedClient(load_okx_config())
    except Exception as exc:  # 本地无凭据 / keychain 不可用等
        _log(f"环境错误：OKX 客户端初始化失败：{exc}")
        return 5
    if live:
        gw = TradeExecutionGateway(okx_client=client)
        _log(f"模式=LIVE 真实下单 inst={args.inst} notional={args.notional_usdt}U")
    else:
        tmp_audit = Path(tempfile.gettempdir()) / "verify23-shadow-gateway.jsonl"
        gw = TradeExecutionGateway(shadow_only=True, audit_path=tmp_audit)
        _log(f"模式=DRY(shadow) 仅验 13 风控 inst={args.inst} notional={args.notional_usdt}U")

    snap = _snapshot(client, args.inst)
    _log(
        f"预检 price={snap['price']:.4f} ctVal={snap['ct_val']} avail={snap['avail']:.2f} "
        f"held={snap['held']} pos={snap['positions']}"
    )
    if snap["price"] <= 0:
        _log("拒绝：拿不到有效价格")
        return 5
    if abs(snap["held"]) > 0:
        _log(f"拒绝：{args.inst} 已有持仓 {snap['held']}，避免叠加/方向冲突")
        return 2

    qty = _round_qty(
        args.notional_usdt / (snap["price"] * snap["ct_val"]), snap["lot_sz"], snap["min_sz"]
    )
    real_notional = qty * snap["price"] * snap["ct_val"]
    _log(f"下单量 sz={qty} 张 ≈ {real_notional:.2f}U")

    mode = "live" if live else "paper"
    out: dict = {
        "inst": args.inst,
        "direction": args.direction,
        "qty": qty,
        "real_notional": round(real_notional, 4),
        "mode": mode,
    }

    opened = False
    residual = False
    try:
        open_dec = _decision(
            args.inst,
            args.direction,
            "open",
            qty,
            args.notional_usdt,
            args.leverage,
            args.domain,
            mode,
            "skill-verify-open",
        )
        open_res = _result_dict(gw.submit(open_dec))
        out["open"] = open_res
        _log(f"开仓结果 {json.dumps(open_res, ensure_ascii=False, default=str)}")
        if not open_res.get("passed"):
            out["verdict"] = "REJECTED"
            return 2
        if not live:
            out["verdict"] = "SHADOW_PASS"
            return 0
        opened = bool(open_res.get("executed"))
        if not opened:
            out["verdict"] = "NOT_EXECUTED"
            return 3
        time.sleep(max(0.0, args.hold_seconds))
    finally:
        if live and opened:
            post = _snapshot(client, args.inst)
            _log(f"开仓后持仓 held={post['held']}")
            if abs(post["held"]) > 0:
                close_dec = _decision(
                    args.inst,
                    args.direction,
                    "close",
                    abs(post["held"]),
                    args.notional_usdt,
                    args.leverage,
                    args.domain,
                    mode,
                    "skill-verify-close",
                )
                close_res = _result_dict(gw.submit(close_dec))
                out["close"] = close_res
                _log(f"平仓结果 {json.dumps(close_res, ensure_ascii=False, default=str)}")
                time.sleep(3)
        if live:
            final = _snapshot(client, args.inst)
            out["final_held"] = final["held"]
            out["final_avail"] = round(final["avail"], 4)
            if abs(final["held"]) > 0:
                out["verdict"] = "RESIDUAL_POSITION"
                residual = True
                _log(f"⚠️ 残留持仓 {final['held']}，需人工平仓")

    out.setdefault("verdict", "OK")
    _log(f"完成 verdict={out['verdict']}")
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 4 if residual else 0


if __name__ == "__main__":
    sys.exit(main())
