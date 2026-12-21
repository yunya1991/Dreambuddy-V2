#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""22 执行层 live 执行器：消费 50 live 决策 → 22 风控/审计 → 22 域下单桥真实下单。

职责边界（49 SPEC / execution_rights）：
- 22 负责：执行权复核、kill-switch、标的/名义金额/杠杆/持仓数校验、幂等、审计
- 13 负责：事前风控判定 + 真实权益 + 定容（经 risk_bridge，fail-closed）
- 22 负责：持有 OKX 凭据（加密库）并真实下单（经 executors/live_order_bridge.py）

用法：
  python3 x1_live_executor.py [--outbox PATH] [--dry-run] [--limit N]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import event_veto  # noqa: E402
from risk_bridge import precheck, to_40_asset_class  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[1]
_MODULE_DIR = Path(__file__).resolve().parent
_BRIDGE = _MODULE_DIR / "executors" / "live_order_bridge.py"
_DEFAULT_OUTBOX = _REPO_ROOT / "50-NN主矛盾评估器" / "runtime" / "live" / "outbox.jsonl"
_LEDGER_DIR = _MODULE_DIR / "audit"
_LEDGER = _LEDGER_DIR / "x1_live_fills.jsonl"
_STATE = _MODULE_DIR / "runtime" / "x1_live_processed.json"

_SYMBOL_REGISTRY = _MODULE_DIR / "config" / "live_symbols.json"
_RUNTIME = _MODULE_DIR / "runtime"
_42_ROOT = _REPO_ROOT / "42-神经网络交易协调层"
if str(_42_ROOT) not in sys.path:
    sys.path.insert(0, str(_42_ROOT))

from chain_events import emit_stage  # noqa: E402


def _load_registry() -> dict[str, Any]:
    """读取标的注册表；文件缺失/损坏时返回空（调用方 fail-closed）。"""
    try:
        data = json.loads(_SYMBOL_REGISTRY.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


_REGISTRY = _load_registry()
_SYMBOL_CLASS: dict[str, str] = {
    str(v.get("inst_id")).upper(): str(v.get("asset_class") or "")
    for v in (_REGISTRY.get("symbols") or {}).values()
    if v.get("inst_id")
}
ALLOWED_SYMBOLS = set(_SYMBOL_CLASS) or {"BTC-USDT-SWAP"}
MAX_NOTIONAL_USDT = float(_REGISTRY.get("max_notional_default") or 100)
NOTIONAL_FLOOR_DEFAULT = float(_REGISTRY.get("notional_floor_default") or 0)
MAX_NOTIONAL_BY_CLASS: dict[str, float] = {
    str(k): float(v) for k, v in (_REGISTRY.get("max_notional_by_class") or {}).items()
}
NOTIONAL_FLOOR_BY_CLASS: dict[str, float] = {
    str(k): float(v) for k, v in (_REGISTRY.get("notional_floor_by_class") or {}).items()
}


def _resolve_max_leverage(default: int = 3) -> int:
    """杠杆硬上限：env `EXEC_MAX_LEVERAGE` 可覆盖（1~7），非法值回默认 3。"""
    raw = os.environ.get("EXEC_MAX_LEVERAGE", "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(1, min(7, value))


MAX_LEVERAGE = _resolve_max_leverage()
# 单笔最低保证金（USDT）：名义 = 保证金 × 杠杆。0 表示不启用。
MIN_MARGIN_USDT = float(_REGISTRY.get("min_margin_usdt") or 0)
# SL/TP 最终兜底：仅当注册表 sl_tp 配置缺失时生效。
DEFAULT_SL_PCT = 1.5
DEFAULT_TP_PCT = 3.0
COOLDOWN_HOURS = float(os.environ.get("22_LIVE_COOLDOWN_HOURS", "8"))
# 平仓冷静期：同标的距 22 账本最近一次全平不足该秒数则禁止再开（与 23 域同口径）
CLOSE_COOLDOWN_SEC = float(os.environ.get("22_LIVE_CLOSE_COOLDOWN_SEC", "1800"))
# 连亏禁开：同标的连续 N 次全平都亏损则禁开 H 小时（与 22 网关同口径，共用 env）
LOSS_STREAK_MAX = int(os.environ.get("22_LOSS_STREAK_MAX", "2"))
LOSS_STREAK_BAN_HOURS = float(os.environ.get("22_LOSS_STREAK_BAN_HOURS", "24"))

# SL/TP 间距按标的类别/标的配置（live_symbols.json sl_tp），避免固定 1.5% 被日内噪音扫损
_SL_TP_CFG = _REGISTRY.get("sl_tp") or {}


def _sl_tp_pair(raw: Any) -> tuple[float, float] | None:
    """解析 {sl_pct, tp_pct} 配置片段；缺项或非法返回 None。"""
    if not isinstance(raw, dict):
        return None
    try:
        sl = float(raw.get("sl_pct") or 0)
        tp = float(raw.get("tp_pct") or 0)
    except (TypeError, ValueError):
        return None
    if sl <= 0 or tp <= 0:
        return None
    return sl, tp


_SL_TP_DEFAULT = _sl_tp_pair(_SL_TP_CFG.get("default")) or (DEFAULT_SL_PCT, DEFAULT_TP_PCT)
_SL_TP_BY_CLASS: dict[str, Any] = {
    str(k): v for k, v in (_SL_TP_CFG.get("asset_class") or {}).items() if _sl_tp_pair(v)
}
_SL_TP_BY_SYMBOL: dict[str, Any] = {
    str(k).upper(): v for k, v in (_SL_TP_CFG.get("symbols") or {}).items() if _sl_tp_pair(v)
}


def _resolve_sl_tp(decision: dict[str, Any], inst_id: str) -> tuple[float, float]:
    """SL/TP 间距（百分比）：决策声明 > 标的覆盖 > 类别 > 注册表默认 > 兜底。"""
    own = _sl_tp_pair({"sl_pct": decision.get("sl_pct"), "tp_pct": decision.get("tp_pct")})
    if own:
        return own
    symbol = str(inst_id or "").upper()
    for candidate in (
        _SL_TP_BY_SYMBOL.get(symbol),
        _SL_TP_BY_CLASS.get(_class_of(symbol)),
    ):
        pair = _sl_tp_pair(candidate)
        if pair:
            return pair
    return _SL_TP_DEFAULT


# 容量类拒单：并发持仓已达上限属正常业务拒绝，不能把整轮任务打成失败
CAPACITY_REJECT_CODES = frozenset({"max_positions"})


def _is_capacity_reject(outcome: dict[str, Any]) -> bool:
    """下单被容量风控拒绝（如注册表并发 12/12）时返回 True。"""
    return str(outcome.get("error_code") or "") in CAPACITY_REJECT_CODES


def _class_of(inst_id: str) -> str:
    return _SYMBOL_CLASS.get(str(inst_id).upper(), "")


# 50 域独立配额：弹性 room 只统计本域持仓，避免与 23 域互相挤占（用户确认 2026-12-10）
_EXEC_DOMAIN = "50"


def _domain_owned_keys(domain: str = _EXEC_DOMAIN) -> set[tuple[str, str]] | None:
    """返回该域当前持仓的 (inst_id, pos_side) 集合。

    读取失败返回 None，调用方 FAIL-OPEN 回退全局快照，避免误放开限额。
    """
    try:
        from position_ledger import PositionLedger
    except Exception:  # noqa: BLE001 — 账本不可用回退全局
        return None
    try:
        rows = PositionLedger().list_domain_positions(domain=domain)
    except Exception:  # noqa: BLE001 — 账本读取异常回退全局
        return None
    return {
        (str(r.get("inst_id") or "").upper(), str(r.get("pos_side") or "").lower()) for r in rows
    }


def _filter_positions_by_domain(
    positions: list[dict[str, Any]], domain: str = _EXEC_DOMAIN
) -> list[dict[str, Any]]:
    """只保留归属该域的持仓（独立配额）；归属不可读时回退全局。"""
    owned = _domain_owned_keys(domain)
    if owned is None:
        return list(positions)
    out: list[dict[str, Any]] = []
    for pos in positions:
        key = (
            str(pos.get("inst_id") or "").upper(),
            str(pos.get("pos_side") or "").lower(),
        )
        if key in owned:
            out.append(pos)
    return out


def _portfolio_snapshot(positions: list[dict[str, Any]]) -> dict[str, Any]:
    """交易所实仓 → 40 弹性约束快照（by_symbol/by_class/by_direction/gross）。

    名义取 OKX positions.notionalUsd；缺失/为 0 的仓位不计入（按 0 已用处理）。
    """
    by_symbol: dict[str, float] = {}
    by_class: dict[str, float] = {}
    by_direction = {"long": 0.0, "short": 0.0}
    gross = 0.0
    for pos in positions:
        inst = str(pos.get("inst_id") or "").upper()
        if not inst:
            continue
        try:
            notional = abs(float(pos.get("notional_usd") or 0))
        except (TypeError, ValueError):
            continue
        if notional <= 0:
            continue
        symbol = inst.split("-")[0]
        by_symbol[symbol] = by_symbol.get(symbol, 0.0) + notional
        cls = to_40_asset_class(_class_of(inst)) or ""
        by_class[cls] = by_class.get(cls, 0.0) + notional
        side = str(pos.get("pos_side") or "").lower()
        try:
            signed = float(pos.get("pos") or 0)
        except (TypeError, ValueError):
            signed = 0.0
        if side in ("long", "buy") or (side in ("", "net") and signed > 0):
            by_direction["long"] += notional
        else:
            by_direction["short"] += notional
        gross += notional
    return {
        "by_symbol": by_symbol,
        "by_class": by_class,
        "by_direction": by_direction,
        "gross": round(gross, 6),
    }


def _notional_cap(inst_id: str) -> float:
    """类别名义上限：注册表 max_notional_by_class，缺失回落全局上限。"""
    return MAX_NOTIONAL_BY_CLASS.get(_class_of(inst_id), MAX_NOTIONAL_USDT)


def _notional_floor(inst_id: str) -> float:
    """类别名义下限：指数/高价 ETF 150U，其余类别按注册表默认 100U（低于 13 定容时抬回）。"""
    return NOTIONAL_FLOOR_BY_CLASS.get(_class_of(inst_id), NOTIONAL_FLOOR_DEFAULT)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _emit(
    stage: str,
    decision: dict[str, Any],
    status: str,
    *,
    reason_category: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    """22 执行链 stage event（15 TD §14 M13/M14，FAIL-OPEN）。"""
    payload = decision.get("payload") if isinstance(decision.get("payload"), dict) else {}
    emit_stage(
        stage,
        "x1_live_executor",
        str(decision.get("symbol") or "?"),
        status,
        trace_id=str(payload.get("trace_id") or ""),
        decision_id=str(decision.get("decision_id") or decision.get("signal_id") or ""),
        mode="live",
        reason_category=reason_category,
        data=data,
        runtime=_RUNTIME,
    )


def _kill_switch_on() -> bool:
    return (
        os.environ.get("22_LIVE_KILL_SWITCH", "0") == "1"
        or os.environ.get("50_KILL_SWITCH", "0") == "1"
    )


# 金额兜底开关（用户确认 2026-12-06）：
#   22_min（默认）= 40 弹性 room 不足 22 门槛时，按 max(类别下限, min_margin×杠杆) 下单；
#   40_strict    = 严格按 40 钳位金额执行，22 最低模式不生效（取整为 0 张由下单桥拒绝）。
_40_STRICT_VALUES = frozenset({"40_strict", "40", "strict", "off", "0", "false", "no"})


def _min_floor_enabled() -> bool:
    raw = str(os.environ.get("EXEC_MIN_ORDER_MODE", "22_min")).strip().lower()
    return raw not in _40_STRICT_VALUES


def _load_state() -> dict[str, Any]:
    if not _STATE.exists():
        return {"processed": {}}
    try:
        return json.loads(_STATE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"processed": {}}


def _save_state(state: dict[str, Any]) -> None:
    _STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = _STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, _STATE)


def _append_ledger(record: dict[str, Any]) -> None:
    _LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    with open(_LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _read_outbox(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _check(decision: dict[str, Any]) -> str | None:
    if _kill_switch_on():
        return "kill_switch"
    if decision.get("source") != "50-nn":
        return "source_not_50"
    if decision.get("mode") != "live" or decision.get("shadow") is not False:
        return "not_live_decision"
    if decision.get("direction") not in ("long", "short"):
        return "no_direction"
    # 29 事件门禁：50-nn 反向开仓在真实下单链路口再次校验（FAIL-OPEN）
    veto_reason = event_veto.deny_reason(
        str(decision.get("symbol") or ""), str(decision.get("direction") or "")
    )
    if veto_reason:
        return f"EVENT_VETO_29:{veto_reason}"
    execution = decision.get("execution") or {}
    if execution.get("outcome") != "live:50-bypass" or not execution.get("allowed"):
        return "execution_rights_denied"
    if not decision.get("mandate_id"):
        return "mandate_missing"
    symbol = str(decision.get("symbol") or "").upper()
    if symbol not in ALLOWED_SYMBOLS:
        return "symbol_not_allowed"
    try:
        notional = float(
            decision.get("notional_usdt")
            or decision.get("payload", {}).get("notional_usdt")
            or MAX_NOTIONAL_USDT
        )
    except (TypeError, ValueError):
        return "invalid_notional"
    if not (0 < notional <= _notional_cap(symbol)):
        return "notional_limit"
    return None


def _bridge_call(payload: dict[str, Any], timeout: int = 90) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, str(_BRIDGE)],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode not in (0, 1):
        return {
            "ok": False,
            "error_code": "bridge_process_failed",
            "reason": (proc.stderr or proc.stdout)[-500:],
        }
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return {
            "ok": False,
            "error_code": "bridge_bad_output",
            "reason": (proc.stdout or proc.stderr)[-500:],
        }


def _cooldown_remaining(symbol: str, last_entry: dict[str, Any]) -> float:
    """返回该标的冷静期剩余秒数（0 表示可开仓）。"""
    try:
        last = float(last_entry.get(symbol) or 0)
    except (TypeError, ValueError):
        return 0.0
    if last <= 0:
        return 0.0
    remaining = last + COOLDOWN_HOURS * 3600 - time.time()
    return max(remaining, 0.0)


def _get_close_cooldown_ledger():
    """懒加载 22 账本，仅用于读平仓冷静期（FAIL-OPEN：不可用时返回 None）。"""
    if str(os.getenv("POSITION_LEDGER_ENABLED", "on")).lower() in ("0", "off", "false", "no"):
        return None
    try:
        from position_ledger import PositionLedger

        return PositionLedger()
    except Exception as exc:  # noqa: BLE001 — 账本不可用不阻断交易
        print(f"[x1] 22 账本不可用(平仓冷静期降级): {exc}", file=sys.stderr)
        return None


def _close_cooldown_remaining(symbol: str) -> float:
    """返回该标的平仓冷静期剩余秒数（0 表示可开仓）。

    数据源=22 PositionLedger.cooldowns（仅全平写入，与 23 域 LedgerGuards 同源），
    避免「平仓→快速同向重开→再止损」的反复割肉循环。
    """
    sec = CLOSE_COOLDOWN_SEC
    if sec <= 0:
        return 0.0
    ledger = _get_close_cooldown_ledger()
    if ledger is None:
        return 0.0
    try:
        row = ledger.get_cooldown(str(symbol))
        if not row:
            return 0.0
        _close_ts = datetime.fromisoformat(str(row["close_ts"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, TypeError, ValueError) as exc:
        print(f"[x1] 平仓冷静期查询失败(FAIL-OPEN): {exc}", file=sys.stderr)
        return 0.0
    return max(_close_ts + sec - time.time(), 0.0)


def _loss_streak_ban_remaining(symbol: str) -> float:
    """返回该标的连亏禁开剩余秒数（0 表示可开仓）。

    连续 LOSS_STREAK_MAX 次全平都亏损 → 从最近一次平仓起禁开
    LOSS_STREAK_BAN_HOURS。数据源同为 22 PositionLedger.fills，
    与平仓冷静期互补：后者只盯时间窗，前者盯「这只票最近一直在亏」。
    """
    if LOSS_STREAK_MAX <= 0 or LOSS_STREAK_BAN_HOURS <= 0:
        return 0.0
    ledger = _get_close_cooldown_ledger()
    fn = getattr(ledger, "loss_streak_ban_remaining", None) if ledger is not None else None
    if not callable(fn):
        return 0.0
    try:
        return float(fn(str(symbol), LOSS_STREAK_MAX, LOSS_STREAK_BAN_HOURS))
    except (TypeError, ValueError) as exc:
        print(f"[x1] 连亏禁开查询失败(FAIL-OPEN): {exc}", file=sys.stderr)
        return 0.0


def _position_guard(decision: dict[str, Any], status: dict[str, Any]) -> str | None:
    """同标的已有仓位则跳过，避免每轮重复开仓（status 复用本轮持仓快照）。

    两道来源取并集：① 交易所实仓快照；② 22 PositionLedger(domain=50) 账本。
    任一来源显示该标的在持即视为占用——交易所快照偶发漏项时由账本兜底，
    并在漏项时打 WARN，便于观测数据完整性问题（2026-12-21 BNB 多空并存的根因防线）。
    """
    if not status.get("ok"):
        return "position_query_failed"
    symbol = str(decision.get("symbol") or "").upper()
    exchange_holds = False
    for pos in status.get("positions") or []:
        if str(pos.get("inst_id") or "").upper() != symbol:
            continue
        try:
            size = abs(float(pos.get("pos") or 0))
        except (TypeError, ValueError):
            return "position_query_failed"
        if size > 0:
            exchange_holds = True
            break
    if exchange_holds:
        return "symbol_already_open"
    # 账本交叉校验（兜住交易所快照漏项）；账本不可读返回 None → FAIL-OPEN 放行
    owned = _domain_owned_keys(_EXEC_DOMAIN)
    if owned is not None and any(inst == symbol for inst, _side in owned):
        print(
            f"[x1] 持仓快照漏报: 交易所无 {symbol}，但 22 账本 domain={_EXEC_DOMAIN} 在持，"
            "按已占用拦截",
            file=sys.stderr,
        )
        return "symbol_already_open"
    return None


def _record_position_ledger(record: dict[str, Any]) -> None:
    """50 域成交写入 22 统一账本（domain=50），供归因/容量/跨域互斥使用。

    FAIL-OPEN：账本不可用不影响已成交订单；order_id 作 exchange_fill_id 保证幂等。
    """
    if not record.get("order_placed"):
        return
    res = record.get("result") or {}
    try:
        qty = abs(float(res.get("contracts") or 0))
        px = float(record.get("fill_px") or res.get("reference_px") or 0)
    except (TypeError, ValueError):
        return
    if qty <= 0 or px <= 0:
        return
    try:
        from position_ledger import PositionLedger

        PositionLedger().record_fill(
            inst_id=str(record.get("symbol") or "").upper(),
            pos_side=str(record.get("direction") or "").lower(),
            action="open",
            qty=qty,
            px=px,
            source="50-nn",
            domain="50",
            decision_id=str(record.get("decision_id") or ""),
            exchange_fill_id=str(record.get("order_id") or ""),
        )
    except Exception as exc:  # noqa: BLE001 — 落账失败不影响交易
        print(f"[x1] 22 账本落账失败(FAIL-OPEN): {exc}", file=sys.stderr)


def run(outbox: Path, dry_run: bool, limit: int) -> dict[str, Any]:
    decisions = _read_outbox(outbox)
    state = _load_state()
    processed: dict[str, Any] = state.setdefault("processed", {})
    last_entry: dict[str, Any] = state.setdefault("last_entry", {})
    result: dict[str, Any] = {
        "run_ts": _now(),
        "status": "ok",
        "outbox_count": len(decisions),
        "executed": 0,
        "skipped": 0,
        "results": [],
    }

    for decision in decisions[-limit:]:
        decision_id = str(decision.get("decision_id") or decision.get("signal_id") or "")
        if not decision_id:
            continue
        if decision_id in processed:
            result["skipped"] += 1
            _emit(
                "M13",
                decision,
                "skip",
                reason_category="wait_trigger_not_fired",
                data={"reason": "duplicate_decision"},
            )
            continue
        reason = _check(decision)
        if reason:
            processed[decision_id] = {"status": "skipped", "reason": reason, "ts": _now()}
            result["skipped"] += 1
            _emit(
                "M13",
                decision,
                "skip",
                reason_category="wait_evidence_missing",
                data={"reason": reason},
            )
            continue

        # 冷静期：同标的距上次成功开仓不足 COOLDOWN_HOURS 则不再建仓
        symbol = str(decision.get("symbol") or "").upper()
        remain = _cooldown_remaining(symbol, last_entry)
        if remain > 0:
            processed[decision_id] = {
                "status": "cooldown",
                "ts": _now(),
                "remaining_sec": int(remain),
            }
            result["skipped"] += 1
            result.setdefault("cooldown_rejected", []).append(
                {"decision_id": decision_id, "symbol": symbol, "remaining_sec": int(remain)}
            )
            _emit(
                "M13",
                decision,
                "skip",
                reason_category="wait_trigger_not_fired",
                data={"reason": "cooldown", "remaining_sec": int(remain)},
            )
            continue

        # 平仓冷静期：同标的距上次全平不足 CLOSE_COOLDOWN_SEC 则禁止再开
        close_remain = _close_cooldown_remaining(symbol)
        if close_remain > 0:
            processed[decision_id] = {
                "status": "close_cooldown",
                "ts": _now(),
                "remaining_sec": int(close_remain),
            }
            result["skipped"] += 1
            result.setdefault("close_cooldown_rejected", []).append(
                {"decision_id": decision_id, "symbol": symbol, "remaining_sec": int(close_remain)}
            )
            _emit(
                "M13",
                decision,
                "skip",
                reason_category="wait_trigger_not_fired",
                data={"reason": "close_cooldown", "remaining_sec": int(close_remain)},
            )
            continue

        # 连亏禁开：同标的连续 N 次全平都亏损 → 禁开 H 小时（阻断反复割肉）
        ban_remain = _loss_streak_ban_remaining(symbol)
        if ban_remain > 0:
            processed[decision_id] = {
                "status": "loss_streak_ban",
                "ts": _now(),
                "remaining_sec": int(ban_remain),
            }
            result["skipped"] += 1
            result.setdefault("loss_streak_ban_rejected", []).append(
                {"decision_id": decision_id, "symbol": symbol, "remaining_sec": int(ban_remain)}
            )
            _emit(
                "M13",
                decision,
                "skip",
                reason_category="wait_trigger_not_fired",
                data={"reason": "loss_streak_ban", "remaining_sec": int(ban_remain)},
            )
            continue

        # 实仓快照先行：同标的防重 + 40 弹性约束（per_class/gross/concentration）输入
        positions_snapshot: dict[str, Any] | None = None
        account_equity: float | None = None
        status: dict[str, Any] | None = None
        if not dry_run:
            status = _bridge_call({"action": "status"}, timeout=30)
            guard = (
                "position_query_failed"
                if not status.get("ok")
                else _position_guard(decision, status)
            )
            if guard:
                # 查询持仓失败属临时故障：不落幂等，下一轮重试
                if guard != "position_query_failed":
                    processed[decision_id] = {
                        "status": "position_guard",
                        "reason": guard,
                        "ts": _now(),
                    }
                result["skipped"] += 1
                result.setdefault("position_guard_rejected", []).append(
                    {"decision_id": decision_id, "reason": guard}
                )
                _emit(
                    "M13",
                    decision,
                    "skip",
                    reason_category="wait_constraint_freeze",
                    data={"reason": guard},
                )
                continue
            # 50 域独立配额：弹性 40 room 只统计 50 域自身持仓（23 域不再挤占）
            positions_snapshot = _portfolio_snapshot(
                _filter_positions_by_domain(status.get("positions") or [])
            )
            # 40 caps 口径 A：权益基数取交易所 total_eq（13 risk_capital_snapshot 会抖动）
            try:
                _eq = float(status.get("total_equity") or 0.0)
            except (TypeError, ValueError):
                _eq = 0.0
            account_equity = _eq if _eq > 0 else None

        # P0-1/2/3：13 事前风控 + 真实权益 + 定容（fail-closed）；实仓快照供 40 弹性 room
        risk = precheck(
            decision,
            equity_override=account_equity,
            notional_cap=_notional_cap(symbol),
            notional_floor=_notional_floor(symbol),
            asset_class=_SYMBOL_CLASS.get(symbol.upper()),
            positions=positions_snapshot,
        )
        if not risk.get("passed"):
            code = str(risk.get("reason_code") or "RISK_BLOCKED")
            processed[decision_id] = {"status": "risk_blocked", "reason": code, "ts": _now()}
            result["skipped"] += 1
            result.setdefault("risk_rejected", []).append(
                {"decision_id": decision_id, "reason_code": code, "reason": risk.get("reason")}
            )
            _emit(
                "M13",
                decision,
                "skip",
                reason_category="wait_constraint_freeze",
                data={"reason": code},
            )
            continue

        # M4-4：50 侧可声明更小的单笔名义上限（只降不升；仍受 22 的类别/全局硬上限约束）
        notional = float(risk.get("notional_usdt") or 0.0)
        declared = decision.get("notional_usdt")
        if declared is None and isinstance(decision.get("payload"), dict):
            declared = decision["payload"].get("notional_usdt")
        try:
            if declared is not None:
                notional = min(notional, float(declared))
        except (TypeError, ValueError):
            pass
        notional = min(notional, _notional_cap(symbol))

        # 金额口径（用户确认）：
        #  - 40 弹性 room 低于 22 门槛 → 统一按 22 最低设置（max(类别下限, min_margin×杠杆)）下单；
        #  - room 高于 22 门槛 → 采用 40 弹性钳位后的名义（precheck 已给出，不放大）；
        #  - room<=0（40 天花板已被实仓占满）→ 禁止新增敞口，fail-closed。
        leverage = int(risk.get("leverage") or MAX_LEVERAGE)
        req_notional = MIN_MARGIN_USDT * leverage if MIN_MARGIN_USDT > 0 else 0.0
        min_notional_22 = max(_notional_floor(symbol), req_notional)
        room_min = risk.get("exposure_room_min")
        min_floor_enabled = _min_floor_enabled()
        risk["min_order_mode"] = "22_min" if min_floor_enabled else "40_strict"

        skip_code = ""
        skip_reason = ""
        if room_min is not None and float(room_min) <= 1e-9:
            skip_code = "SIZING_BELOW_MIN"
            skip_reason = "40 弹性 room 已被实仓占满，禁止新增敞口"
        elif notional <= 0:
            skip_code = "SIZING_BELOW_MIN"
            skip_reason = "名义 <= 0"
        elif not min_floor_enabled:
            # 40_strict：不做 22 最低兜底，直接按 40 钳位金额下发；
            # 若低于交易所最小张数，由 live_order_bridge 返回 size_zero 拒绝。
            risk["notional_policy"] = "40_strict"
        elif min_notional_22 > 0 and notional + 1e-9 < min_notional_22:
            floor_notional = min(min_notional_22, _notional_cap(symbol))
            if floor_notional + 1e-9 < min_notional_22:
                skip_code = "SIZING_BELOW_MIN_MARGIN"
                skip_reason = (
                    f"22 最低金额 {min_notional_22:.0f} 超过类别上限 "
                    f"{_notional_cap(symbol):.0f}，无法下单"
                )
            else:
                risk["notional_policy"] = "22_min_floor"
                risk["notional_22_min"] = round(min_notional_22, 2)
                risk["elastic_room_min"] = room_min
                risk["notional_from_40"] = round(notional, 2)
                notional = floor_notional
        if skip_code:
            processed[decision_id] = {
                "status": "risk_blocked",
                "reason": skip_code,
                "ts": _now(),
            }
            result["skipped"] += 1
            result.setdefault("risk_rejected", []).append(
                {
                    "decision_id": decision_id,
                    "reason_code": skip_code,
                    "reason": skip_reason,
                }
            )
            _emit(
                "M13",
                decision,
                "skip",
                reason_category="wait_constraint_freeze",
                data={"reason": skip_code},
            )
            continue

        # SL/TP 按标的类别/标的配置（不再全局固定 1.5%/3.0%）
        sl_pct, tp_pct = _resolve_sl_tp(decision, symbol)

        payload = {
            "action": "order",
            "symbol": decision.get("symbol"),
            "direction": decision.get("direction"),
            "notional_usdt": notional,
            "margin_usdt": round(notional / leverage, 2) if leverage else None,
            "leverage": leverage,
            "sl_pct": sl_pct,
            "tp_pct": tp_pct,
            "decision_id": decision_id,
            "reason": f"50 live {decision.get('signal_id')}",
            # 50 域仓位额度只统计注册表内标的，避免被其他域的持仓挤占
            "position_scope": "registry",
        }
        if dry_run:
            outcome = {"ok": True, "dry_run": True, "payload": payload}
        else:
            outcome = _bridge_call(payload)

        record = {
            "ts": _now(),
            "decision_id": decision_id,
            "symbol": decision.get("symbol"),
            "direction": decision.get("direction"),
            "confidence": decision.get("confidence"),
            "position_pct": decision.get("position_pct"),
            "venue": "okx_live",
            "order_placed": bool(outcome.get("ok") and not outcome.get("dry_run")),
            "order_id": outcome.get("order_id"),
            "fill_px": outcome.get("reference_px"),
            "request": payload,
            "risk": risk,
            "result": outcome,
        }
        if status is not None:
            _snap = status.get("positions") or []
            _sym = str(decision.get("symbol") or "").upper()
            record["position_guard_diag"] = {
                "snapshot_count": len(_snap),
                "symbol_in_snapshot": any(
                    str(p.get("inst_id") or "").upper() == _sym for p in _snap
                ),
            }
        _append_ledger(record)
        _record_position_ledger(record)
        capacity_reject = _is_capacity_reject(outcome)
        _emit(
            "M13",
            decision,
            "skip" if capacity_reject else ("pass" if outcome.get("ok") else "failed"),
            reason_category="wait_constraint_freeze" if capacity_reject else None,
            data={
                "order_placed": bool(outcome.get("ok") and not outcome.get("dry_run")),
                "dry_run": bool(dry_run),
                "reason": None if outcome.get("ok") else str(outcome.get("error_code") or ""),
            },
        )
        if outcome.get("ok"):
            _emit(
                "M14",
                decision,
                "pass",
                data={
                    "order_id": outcome.get("order_id"),
                    "fill_px": outcome.get("reference_px"),
                    "order_placed": bool(not outcome.get("dry_run")),
                },
            )
        if not dry_run:
            if capacity_reject:
                processed[decision_id] = {
                    "status": "capacity",
                    "reason": str(outcome.get("error_code") or ""),
                    "ts": _now(),
                    "result": outcome,
                }
            else:
                processed[decision_id] = {
                    "status": "executed" if outcome.get("ok") else "failed",
                    "ts": _now(),
                    "result": outcome,
                }
            if outcome.get("ok"):
                last_entry[symbol] = time.time()
        result["results"].append(record)
        if outcome.get("ok"):
            result["executed"] += 1
        elif capacity_reject:
            # 容量满跳过：保持 status=ok，避免 JobFailed 告警抖动；拒单明细仍落账与事件
            result["skipped"] += 1
            result.setdefault("capacity_rejected", []).append(
                {
                    "decision_id": decision_id,
                    "symbol": symbol,
                    "reason": str(outcome.get("error_code") or ""),
                }
            )
        else:
            result["status"] = "degraded"

    _save_state(state)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="22 live 执行器（触发 11 bypass）")
    parser.add_argument("--outbox", default=str(_DEFAULT_OUTBOX))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    result = run(Path(args.outbox), args.dry_run, args.limit)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
