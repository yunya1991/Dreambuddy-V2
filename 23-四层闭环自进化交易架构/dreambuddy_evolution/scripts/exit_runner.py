"""23 独立离场 runner（P3）。

目标：23 的持仓巡检不再依赖 11 主循环。
- 持仓真相：22 PositionLedger（source 归属 23）；显式 --symbols 可补老仓
- 上下文：交易所行情/挂单 + 22 只读接口，不 import 任何 11 模块
- 执行：22 TradeExecutionGateway（13 校验 + 审计 + 自动落账）
- 部署：deploy/dreambuddy-exit23.service，切换前 11 的 23 巡检需先关闭
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

_HERE = Path(__file__).resolve().parents[2]  # 23-四层闭环自进化交易架构
_REPO = _HERE.parent
for _p in (
    _REPO / "22-执行引擎中心",
    _REPO / "22-执行引擎中心" / "executors",
    _HERE,
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from dreambuddy_evolution.execution.chain_events import emit_stage  # noqa: E402
from dreambuddy_evolution.execution.exit_loop import EvolutionExitLoop  # noqa: E402

logger = logging.getLogger("exit23")

DEFAULT_TAGS = (
    "evolution",
    "23-evolution",
    "23",
    "bcrm",
    "strategy",
    "event_arbitrage",
    "22-reconciled",
)
_STOP = False


def _on_signal(signum, _frame) -> None:
    global _STOP
    _STOP = True
    logger.info("收到信号 %s，准备退出", signum)


# ── 持仓归属 ──────────────────────────────────────────────────────────
def tag_matches(source: str, tags: Iterable[str]) -> bool:
    _s = str(source or "").lower()
    if not _s:
        return False
    return any(_s == t.lower() or _s.startswith(t.lower()) for t in tags)


def collect_positions(
    gateway: Any, okx: Any, symbols: List[str], tags: Iterable[str]
) -> List[Dict[str, Any]]:
    """账本归属优先；--symbols 仅补录账本从未出现的老仓。

    P1-5：容量/离场口径读 effective 持仓（stale 不进入决策），
    网关无该 API 时回退 list_positions（兼容测试替身与旧版网关）。
    归属隔离：只管理 source 命中 --tags 的仓位；--symbols 中的标的若已由
    其他域（如 50-nn）持有，绝不由本 runner 接管，避免跨域双重离场。
    """
    _want = {s.strip().upper() for s in symbols if s and s.strip()}
    out: List[Dict[str, Any]] = []
    _seen = set()

    _list_effective = getattr(gateway, "list_effective_positions", None)
    _rows = _list_effective() if callable(_list_effective) else (gateway.list_positions() or [])
    for row in _rows or []:
        _inst = str(row.get("inst_id") or "")
        if not _inst:
            continue
        if tag_matches(row.get("source"), tags):
            _seen.add(_inst)
            out.append(
                {
                    "inst_id": _inst,
                    "coin": _inst.split("-")[0].upper(),
                    "pos_side": row.get("pos_side"),
                    "entry_price": float(row.get("avg_entry") or 0.0),
                    "position_qty": float(row.get("qty") or 0.0),
                    "entry_time": row.get("opened_at"),
                    "source_tag": row.get("source") or "ledger",
                }
            )

    # 仅对「账本从未出现过」的标的从交易所兜底补录（P2 之前开的老仓）；
    # 账本已知但当前平仓的标的由 reconcile 负责重开，不在此重复补录告警——
    # 否则 XAU 等已平仓标的会每轮从交易所补录并刷告警。
    _known_fn = getattr(gateway, "list_known_symbols", None)
    _known = {s.upper() for s in (_known_fn() if callable(_known_fn) else [])}
    for _inst in _want - _seen:
        if _inst in _known:
            continue
        _pos = _position_from_exchange(okx, _inst)
        if _pos:
            out.append(_pos)
            logger.warning("%s 不在 22 账本中，按 --symbols 从交易所补录（均价可能不准）", _inst)

    return out


def _position_from_exchange(okx: Any, inst_id: str) -> Optional[Dict[str, Any]]:
    fn = getattr(okx, "get_positions", None)
    if not callable(fn):
        return None
    try:
        data = fn(inst_id) or {}
        for p in data.get("positions") or []:
            _qty = float(p.get("pos") or 0.0)
            if _qty <= 0:
                continue
            return {
                "inst_id": inst_id,
                "coin": inst_id.split("-")[0].upper(),
                "pos_side": str(p.get("pos_side") or "long").lower(),
                "entry_price": float(p.get("avg_px") or p.get("avgPx") or 0.0),
                "position_qty": _qty,
                "source_tag": "exchange",
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s 持仓查询失败: %s", inst_id, exc)
    return None


# ── 上下文组装 ────────────────────────────────────────────────────────
def _atr_pct(okx: Any, inst_id: str, period: int = 14) -> float:
    """Wilder ATR / 最新收盘，返回小数（0.025 = 2.5%）。失败返 0。"""
    fn = getattr(okx, "get_kline", None)
    if not callable(fn):
        return 0.0
    try:
        data = fn(inst_id, bar="1H", limit=period * 4) or {}
        rows = data.get("candles") or []
        if len(rows) < period + 2:
            return 0.0
        # OKX K 线倒序（最新在前），转正序后按 Wilder 平滑
        rows = list(reversed(rows))
        _highs = [float(r["h"]) for r in rows]
        _lows = [float(r["l"]) for r in rows]
        _closes = [float(r["c"]) for r in rows]
        _trs = []
        for i in range(1, len(rows)):
            _trs.append(
                max(
                    _highs[i] - _lows[i],
                    abs(_highs[i] - _closes[i - 1]),
                    abs(_lows[i] - _closes[i - 1]),
                )
            )
        _atr = sum(_trs[:period]) / period
        for tr in _trs[period:]:
            _atr = (_atr * (period - 1) + tr) / period
        _last = _closes[-1]
        return _atr / _last if _last > 0 else 0.0
    except Exception as exc:  # noqa: BLE001
        logger.debug("%s ATR 计算失败: %s", inst_id, exc)
        return 0.0


def _pending_sl_tp(okx: Any, inst_id: str) -> tuple:
    fn = getattr(okx, "get_algo_orders", None)
    if not callable(fn):
        return 0.0, 0.0
    try:
        data = fn(inst_id) or {}
        _sl = _tp = 0.0
        for o in data.get("orders") or []:
            if str(o.get("state") or "").lower() in ("canceled", "filled", "failed"):
                continue
            _sl_px = float(o.get("sl_trigger_px") or 0.0)
            _tp_px = float(o.get("tp_trigger_px") or 0.0)
            if _sl_px > 0:
                _sl = _sl_px if _sl <= 0 else min(_sl, _sl_px)
            if _tp_px > 0:
                _tp = _tp_px if _tp <= 0 else max(_tp, _tp_px)
            if _sl_px <= 0 and _tp_px <= 0:
                # 单腿条件单：用 trigger_px 兜底，按 ordType/side 归类
                _trigger = float(o.get("trigger_px") or 0.0)
                if _trigger > 0 and "tp" in str(o.get("ord_type") or "").lower():
                    _tp = _trigger
                elif _trigger > 0 and _sl <= 0:
                    _sl = _trigger
        return _sl, _tp
    except Exception as exc:  # noqa: BLE001
        logger.debug("%s 挂单查询失败: %s", inst_id, exc)
        return 0.0, 0.0


_SNAPSHOT_FILE = _HERE / "dreambuddy_evolution" / "gene_data" / "evolution_snapshots.json"
_GENE_DIR = _HERE / "dreambuddy_evolution" / "gene_data"


def load_snapshot_combo_id(symbol: str, snapshot_path: Path | None = None) -> str:
    """从开仓 snapshot 读取实际交易的 combo_id（ess_id）."""
    path = Path(snapshot_path) if snapshot_path else _SNAPSHOT_FILE
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in (symbol, str(symbol).split("-")[0]):
            snap = data.get(key) or {}
            combo_id = str(snap.get("ess_id") or "")
            if combo_id:
                return combo_id
    except Exception as e:  # noqa: BLE001 — 读侧 FAIL-OPEN
        logger.debug("[FO] snapshot combo_id read fail: %s", e)
    return ""


def resolve_exit_ess(
    inst_id: str,
    snapshot_path: Path | None = None,
    gene_root: Path | None = None,
) -> dict[str, Any]:
    """读取持仓对应 combo 的 entry/exit 双轨 ESS；缺失返回 {}."""
    combo_id = load_snapshot_combo_id(inst_id, snapshot_path=snapshot_path)
    if not combo_id:
        return {}
    try:
        from dreambuddy_evolution.adapters.ess_provider import ESSDirectionProvider

        provider = ESSDirectionProvider(str(gene_root or _GENE_DIR), min_sample=0)
        scores = provider.get_combo_ess(combo_id)
        if not scores:
            return {}
        return {"combo_id": combo_id, **scores}
    except Exception as e:  # noqa: BLE001
        logger.debug("[FO] resolve_exit_ess fail: %s", e)
        return {}


def build_ctx(pos: Dict[str, Any], okx: Any, ess: float = 0.5) -> Dict[str, Any]:
    inst_id = str(pos["inst_id"])
    entry = float(pos.get("entry_price") or 0.0)
    pos_side = str(pos.get("pos_side") or "long").lower()
    price = 0.0
    fn = getattr(okx, "get_ticker", None)
    if callable(fn):
        try:
            _t = fn(inst_id) or {}
            price = float(_t.get("last") or _t.get("last_px") or 0.0)
        except Exception:  # noqa: BLE001
            price = 0.0
    if price <= 0:
        price = entry
    upl = (price - entry) / entry if pos_side == "long" else (entry - price) / entry
    _sl, _tp = _pending_sl_tp(okx, inst_id)
    _qty = float(pos.get("position_qty") or 0.0)
    return {
        "symbol": inst_id,
        "pos_side": pos_side,
        "tier": str(pos.get("tier") or "standard"),
        "position_age_sec": _age_sec(pos.get("entry_time")),
        "upl_ratio": upl if entry > 0 else 0.0,
        "current_price": price,
        "entry_price": entry,
        "position_qty": _qty,
        "position_usdt": _qty * price,
        "ess": ess,
        "r_vector": {},
        "current_sl_px": _sl,
        "current_tp_px": _tp,
        "atr_pct": _atr_pct(okx, inst_id),
        "source_tag": pos.get("source_tag") or "23-evolution",
    }


def _age_sec(entry_time: Any) -> float:
    if not entry_time:
        return 0.0
    try:
        from datetime import datetime, timezone

        _s = str(entry_time).replace("Z", "+00:00")
        _dt = datetime.fromisoformat(_s)
        if _dt.tzinfo is None:
            _dt = _dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - _dt).total_seconds())
    except Exception:  # noqa: BLE001
        return 0.0


def settle_closed_decision(
    pos: Dict[str, Any],
    decision: Any,
    execution_result: Any,
    ctx: Dict[str, Any],
    *,
    settlement: Any = None,
    legacy_bridge: Any = None,
    allow_legacy_migration: bool = False,
) -> Dict[str, Any]:
    """Route close learning only through immutable 22 lot attributions.

    ``legacy_bridge`` remains injectable for an explicitly invoked offline
    migration/test caller; production must not infer a historical decision
    from the current symbol snapshot.
    """
    result = execution_result if isinstance(execution_result, dict) else {}
    attributions = result.get("attributions")
    inst_id = str(pos.get("inst_id") or "")
    exit_decision_id = str(result.get("decision_id") or "")
    report: Dict[str, Any] = {
        "route": "unavailable",
        "exit_decision_id": exit_decision_id,
        "reason_codes": [],
    }

    if isinstance(attributions, list):
        report["route"] = "decision_attribution"
        if settlement is None:
            report["reason_codes"].append("settlement_unavailable")
            return report
        try:
            learned = settlement.consume_close_result(result, exit_decision_id=exit_decision_id)
            report["settlement"] = learned
            for code in learned.get("reason_codes") or []:
                if code not in report["reason_codes"]:
                    report["reason_codes"].append(code)
        except Exception as exc:  # noqa: BLE001 — 学习失败不影响平仓
            report["reason_codes"].append("settlement_failed")
            logger.warning("[settle] decision attribution failed %s: %s", inst_id, exc)
        return report

    legacy_migration = bool(allow_legacy_migration and legacy_bridge is not None)
    report["route"] = (
        "explicit_legacy_migration" if legacy_migration else "unattributed_no_learning"
    )
    report["reason_codes"].append("attribution_unavailable")
    if not legacy_migration:
        logger.warning(
            "[settle-unattributed] %s exit=%s: no lot attribution; "
            "legacy symbol-snapshot learning disabled",
            inst_id,
            exit_decision_id,
        )
        return report
    try:
        from types import SimpleNamespace

        pnl_pct = float(ctx.get("upl_ratio") or 0.0)
        notional = float(ctx.get("position_usdt") or 0.0)
        rec = SimpleNamespace(
            inst_id=inst_id,
            symbol=ctx.get("symbol") or inst_id,
            direction=str(ctx.get("pos_side") or ""),
            pnl=pnl_pct * notional,
            pnl_pct=pnl_pct,
            entry_price=float(ctx.get("entry_price") or 0.0),
            exit_price=float(ctx.get("current_price") or 0.0),
            qty=float(ctx.get("position_qty") or 0.0),
            exit_reason=str(
                (decision.get("reason") if isinstance(decision, dict) else None)
                or getattr(decision, "reason", "")
                or ""
            ),
            source_tag=ctx.get("source_tag") or "23-evolution",
            decision_id=str(ctx.get("decision_id") or ctx.get("chain_id") or ""),
        )
        learned = legacy_bridge.on_trade_settled(rec)
        report["legacy"] = learned
        logger.info(
            "[settle-legacy] %s cs=%s ess_delta=%s reason=attribution_unavailable",
            inst_id,
            learned.get("cs"),
            learned.get("ess_delta"),
        )
    except Exception as exc:  # noqa: BLE001
        report["reason_codes"].append("legacy_settlement_failed")
        logger.debug("[settle] 旧路径反思失败(FAIL-OPEN): %s", exc)
    return report


# ── 主流程 ────────────────────────────────────────────────────────────
def run_once(
    loop: EvolutionExitLoop,
    gateway: Any,
    okx: Any,
    args,
    *,
    settlement: Any = None,
) -> Dict[str, Any]:
    # 公共执行：SL/TP 补挂巡检统一走 22（11 交易循环下线后仍有人兜底）
    try:
        from sltp_reconcile import reconcile_sltp

        reconcile_sltp(okx, log_fn=logger.info)
    except Exception as exc:  # noqa: BLE001 — 补挂失败不阻塞离场
        logger.debug("SLTP 补挂巡检失败(FAIL-OPEN): %s", exc)

    # 每轮用交易所持仓校正 22 账本（对账源仓位/均价漂移、幽灵仓清零）
    try:
        _rec = gateway.reconcile_ledger()
        if _rec.get("inserted") or _rec.get("updated") or _rec.get("closed"):
            logger.info(
                "[reconcile] inserted=%s updated=%s closed=%s",
                _rec.get("inserted"),
                _rec.get("updated"),
                _rec.get("closed"),
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("账本对账失败(FAIL-OPEN): %s", exc)

    try:
        _evaluate_due_ftc_directions(
            okx,
            getattr(loop, "ftc_feedback", None),
            getattr(
                getattr(loop, "exploration_settlement", None),
                "_ftc_state_store",
                None,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("FTC 方向 horizon 评价失败(FAIL-OPEN): %s", exc)

    try:
        _settlement = getattr(loop, "exploration_settlement", None)
        _exploration_store = getattr(loop, "exploration_store", None) or getattr(
            _settlement, "_store", None
        )
        _evaluate_due_admission_shadows(okx, _exploration_store)
    except Exception as exc:  # noqa: BLE001
        logger.warning("admission shadow horizon 评价失败(FAIL-OPEN): %s", exc)

    if settlement is not None:
        try:
            scanned = settlement.recover_close_fills(_close_fill_loader(gateway), limit=100)
            if scanned.get("events") or scanned.get("blocked_fill_id") is not None:
                logger.info("[settle-close-recovery] %s", scanned)
        except Exception as exc:  # noqa: BLE001
            logger.warning("平仓 fill 补偿扫描失败(FAIL-OPEN): %s", exc)
        feedback = getattr(loop, "ftc_feedback", None)
        state_store = getattr(settlement, "_ftc_state_store", None)
        if feedback is not None and state_store is not None:
            for event in feedback.unsynced_executions(limit=100):
                try:
                    state_store.apply_online_evidence(
                        str(event["ftc_id"]),
                        event_key=f"execution:{event['upstream_decision_id']}",
                        evidence_type="execution",
                        realized_pnl=float(event.get("realized_pnl") or 0.0),
                        fees=float(event.get("fees") or 0.0),
                    )
                    feedback.mark_execution_synced(event["upstream_decision_id"])
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "[ftc-execution] evidence recovery pending %s: %s",
                        event.get("upstream_decision_id"),
                        exc,
                    )
        try:
            recovered = settlement.recover_pending(limit=100)
            if recovered.get("processed"):
                logger.info(
                    "[settle-recovery] processed=%s learned=%s failed=%s",
                    recovered.get("processed"),
                    len(recovered.get("learned") or []),
                    recovered.get("failed"),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("待恢复学习事件扫描失败(FAIL-OPEN): %s", exc)

    positions = collect_positions(gateway, okx, args.symbols, args.tags)
    if not positions:
        logger.info("无归属 23 的持仓，本轮跳过")
        return {"checked": 0, "hold": 0, "executed": [], "failed": [], "skipped": 0}

    def _enrich(pos: Dict[str, Any], _ctx: Dict[str, Any]) -> Dict[str, Any]:
        _base = build_ctx(pos, okx)
        # exit 读取侧：按开仓 snapshot 的 combo_id 注入双轨 ESS
        _scores = resolve_exit_ess(str(pos.get("inst_id") or ""))
        if _scores:
            _base["combo_id"] = _scores["combo_id"]
            _base["ess"] = _scores["ess"]
            _base["ess_exit"] = _scores["ess_exit"]
        _base.update({k: v for k, v in _ctx.items() if v not in (None, 0, 0.0)})
        return _base

    def _on_closed(pos, decision, execution_result, ctx) -> None:
        inst_id = str(pos.get("inst_id") or "")
        _action = (
            decision.get("action")
            if isinstance(decision, dict)
            else getattr(decision, "action", "")
        )
        _reason = (
            decision.get("reason")
            if isinstance(decision, dict)
            else getattr(decision, "reason", "")
        )
        logger.info("平仓完成 %s %s %s", inst_id, _action, _reason)
        report = settle_closed_decision(
            pos,
            decision,
            execution_result,
            ctx,
            settlement=settlement,
        )
        emit_stage(
            "N15",
            "exit_runner.settlement",
            inst_id,
            "pass" if not report["reason_codes"] else "failed",
            chain_id=str(ctx.get("chain_id") or ""),
            decision_id=report.get("exit_decision_id") or str(ctx.get("decision_id") or ""),
            trace_id=str(ctx.get("trace_id") or ""),
            data={
                "route": report["route"],
                "reason_codes": report["reason_codes"],
                "exit_reason": str(_reason or ""),
                "finalized": len((report.get("settlement") or {}).get("finalized") or []),
            },
        )

    def _on_ghost(pos, px, exit_reason: str = "ghost_exchange_flat") -> None:
        inst_id = str(pos.get("inst_id") or "")
        pos_side = str(pos.get("pos_side") or "")
        # 最终归因由 22 网关按证据裁定：系统单 tag / 条件单触达 / 人工市价 / 无成交残留
        try:
            _attr = gateway.attribute_external_close(inst_id, pos_side, fill_px=float(px or 0))
        except Exception as exc:  # noqa: BLE001 — 归因失败保留粗判，不阻断平仓落账
            logger.debug("[ghost] 归因失败(FAIL-OPEN): %s", exc)
            _attr = ""
        # ghost_stale 是 22 对账口径的「无成交残留」，与 23 的 ghost_exchange_flat 同义，
        # 不覆盖，避免两套指标口径互串。
        if _attr and _attr != "ghost_stale":
            exit_reason = _attr
        logger.warning(
            "幽灵仓 %s %s 落账价 %.6f（交易所已无持仓，关闭账本残留）",
            inst_id,
            exit_reason,
            px,
        )
        try:
            _r = gateway.close_ghost_position(
                inst_id, pos_side, float(px or 0), exit_reason=exit_reason
            )
            logger.info(
                "[ghost] %s 账本清零 ok=%s reason=%s exit_reason=%s",
                inst_id,
                _r.get("ok"),
                _r.get("reason"),
                exit_reason,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ghost] 账本清零失败(FAIL-OPEN): %s", exc)

    report = loop.run(
        positions,
        enricher=_enrich,
        on_closed=_on_closed,
        on_ghost=_on_ghost,
    )
    logger.info(
        "巡检完成 checked=%s hold=%s executed=%s failed=%s",
        report.get("checked"),
        report.get("hold"),
        len(report.get("executed") or []),
        len(report.get("failed") or []),
    )
    for _f in report.get("failed") or []:
        logger.warning(
            "巡检失败 %s: %s%s",
            _f.get("symbol") or "?",
            _f.get("reason"),
            f"({_f.get('reason_code')})" if _f.get("reason_code") else "",
        )
    return report


def _evaluate_due_ftc_directions(
    okx: Any, feedback: Any, state_store: Any = None, *, now: float | None = None
) -> None:
    if feedback is None:
        return
    current = float(now if now is not None else time.time())

    def _sync_evidence(event: dict) -> None:
        if state_store is None:
            return
        state_store.apply_online_evidence(
            str(event["ftc_id"]),
            event_key=(f"direction:{event['upstream_decision_id']}:{event['horizon_min']}"),
            evidence_type="direction",
            correct=bool(event.get("correct")),
            return_pct=float(event.get("return_pct") or 0.0),
        )
        feedback.mark_direction_synced(event)

    def _price(symbol: str, observed_at: float, horizon_min: int):
        from dreambuddy_evolution.execution.ftc_feedback import (
            select_candle_close_evidence,
        )

        target = float(observed_at) + int(horizon_min) * 60.0
        inst_id = str(symbol or "").strip().upper()
        if inst_id and "-" not in inst_id:
            inst_id = f"{inst_id}-USDT-SWAP"
        response = okx.get_kline(inst_id=inst_id, bar="1H", limit=300)
        if not isinstance(response, dict) or not response.get("ok"):
            return None
        return select_candle_close_evidence(
            response.get("candles") or [],
            target,
            now=current,
            observed_at=observed_at,
        )

    report = feedback.evaluate_due(
        _price,
        now=current,
        limit=100,
        result_fn=_sync_evidence if state_store is not None else None,
    )
    if state_store is not None:
        for event in feedback.unsynced_evaluated_directions(limit=100):
            try:
                _sync_evidence(event)
            except Exception as exc:  # noqa: BLE001 - retry next exit cycle
                logger.warning(
                    "[ftc-direction] evidence recovery pending %s/%s/%s: %s",
                    event.get("upstream_decision_id"),
                    event.get("ftc_id"),
                    event.get("horizon_min"),
                    exc,
                )
    if report.get("evaluated") or report.get("failed") or report.get("sync_failed"):
        logger.info("[ftc-direction] %s", report)


def _evaluate_due_admission_shadows(
    okx: Any, store: Any, *, now: float | None = None
) -> dict[str, int]:
    """Evaluate below-threshold hypotheses only; never feed live learning."""
    if store is None:
        return {"due": 0, "evaluated": 0, "pending": 0, "failed": 0}
    current = float(now if now is not None else time.time())

    def _price(symbol: str, observed_at: float, horizon_min: int):
        from dreambuddy_evolution.execution.ftc_feedback import (
            select_candle_close_evidence,
        )

        target = float(observed_at) + int(horizon_min) * 60.0
        inst_id = str(symbol or "").strip().upper()
        if inst_id and "-" not in inst_id:
            inst_id = f"{inst_id}-USDT-SWAP"
        response = okx.get_kline(inst_id=inst_id, bar="1H", limit=300)
        if not isinstance(response, dict) or not response.get("ok"):
            return None
        return select_candle_close_evidence(
            response.get("candles") or [],
            target,
            now=current,
            observed_at=observed_at,
        )

    report = store.evaluate_admission_shadows(_price, now=current, limit=100)
    if report.get("evaluated") or report.get("failed"):
        logger.info("[admission-shadow] %s", report)
    return report


def _close_fill_loader(gateway: Any, *, domain: str = "23"):
    """通过 22 公共账本查询重建平仓事件；禁止 23 直接读 22 SQLite。"""

    def _load(*, after_id: int, limit: int):
        ledger = getattr(gateway, "_ledger", None)
        if ledger is None:
            get_ledger = getattr(gateway, "_get_ledger", None)
            ledger = get_ledger() if callable(get_ledger) else None
        list_close_fills = getattr(ledger, "list_close_fills", None)
        if not callable(list_close_fills):
            raise AttributeError(
                "22 PositionLedger.list_close_fills unavailable; "
                "deploy the T4 attribution query before enabling recovery"
            )
        return list_close_fills(after_id=after_id, limit=limit, domain=domain)

    return _load


def _upstream_quantity_fn(gateway: Any):
    def _quantities(upstream_id: str):
        ledger = getattr(gateway, "_ledger", None)
        if ledger is None:
            get_ledger = getattr(gateway, "_get_ledger", None)
            ledger = get_ledger() if callable(get_ledger) else None
        list_lots = getattr(ledger, "list_lots", None)
        if not callable(list_lots):
            return None, None
        lots = list_lots(only_open=False) or []
        matched = [
            lot for lot in lots if str(lot.get("upstream_decision_id") or "") == str(upstream_id)
        ]
        if not matched:
            return None, None
        total = sum(float(lot.get("qty") or 0.0) for lot in matched)
        remaining = sum(float(lot.get("remaining_qty") or 0.0) for lot in matched)
        return total, remaining

    return _quantities


def _upstream_notional_fn(gateway: Any, *, ct_val_fn=None):
    """Recover actual entry notional from immutable open-lot facts only."""

    def _notional(upstream_id: str):
        ledger = getattr(gateway, "_ledger", None)
        if ledger is None:
            get_ledger = getattr(gateway, "_get_ledger", None)
            ledger = get_ledger() if callable(get_ledger) else None
        list_lots = getattr(ledger, "list_lots", None)
        if not callable(list_lots):
            return None
        if ct_val_fn is None:
            from position_ledger import ct_val as contract_value
        else:
            contract_value = ct_val_fn
        lots = list_lots(only_open=False) or []
        matched = [
            lot for lot in lots if str(lot.get("upstream_decision_id") or "") == str(upstream_id)
        ]
        if not matched:
            return None
        total = 0.0
        for lot in matched:
            qty = float(lot.get("qty") or 0.0)
            px = float(lot.get("px") or lot.get("entry_px") or 0.0)
            if qty <= 0 or px <= 0:
                return None
            total += qty * px * float(contract_value(str(lot.get("inst_id") or "")))
        return total if total > 0 else None

    return _notional


def _build_settlement(gateway: Any, *, ftc_orchestrator: Any = None):
    try:
        from dreambuddy_evolution.adapters.ess_provider import ESSDirectionProvider
        from dreambuddy_evolution.engines.trade_settlement_bridge import (
            TradeSettlementBridge,
        )
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )
        from dreambuddy_evolution.execution.ftc_feedback import FTCFeedbackStore
        from dreambuddy_evolution.execution.settlement_service import (
            ExplorationSettlementService,
        )

        default_path = _HERE / "runtime" / "exploration_decisions.sqlite3"
        path = os.getenv("EVOLUTION_EXPLORATION_DB", str(default_path))
        store = ExplorationDecisionStore(path)
        gene_root = Path(
            os.getenv(
                "EVOLUTION_ESS_GENE_ROOT",
                str(_HERE / "dreambuddy_evolution" / "gene_data"),
            )
        )
        provider = ESSDirectionProvider(str(gene_root), min_sample=0)
        bridge = TradeSettlementBridge(ess_provider=provider)
        feedback_path = Path(path).with_name("ftc_feedback.sqlite3")
        feedback = FTCFeedbackStore(os.getenv("EVOLUTION_FTC_FEEDBACK_DB", str(feedback_path)))
        orchestrator = ftc_orchestrator
        if orchestrator is None:
            from dreambuddy_evolution.adapters.ftc_orchestrator import FTCOrchestrator

            state_path = os.getenv(
                "EVOLUTION_FTC_STATE_DB",
                str(Path(path).with_name("ftc_state.sqlite3")),
            )
            orchestrator = FTCOrchestrator(state_path=state_path)

        def _update_epsilon(confidence: float, pnl_pct: float, *, event_key: str):
            return orchestrator.update_epsilon_on_trade(confidence, pnl_pct, event_key=event_key)

        return (
            ExplorationSettlementService(
                store,
                bridge=bridge,
                quantity_fn=_upstream_quantity_fn(gateway),
                notional_fn=_upstream_notional_fn(gateway),
                ftc_feedback=feedback,
                ftc_epsilon_fn=_update_epsilon,
                ftc_state_store=getattr(orchestrator, "state_store", None),
            ),
            store,
            feedback,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("决策级 settlement 不可用，旧平仓学习路径保留: %s", exc)
        return None, None, None


def build_runtime(dry_run: bool):
    """构造 22 执行栈。生产必须拿到凭证；dry-run 仅影子校验不落单。"""
    from credentials import load_okx_config  # 22/executors/credentials.py
    from executors.domain_clients import DomainTaggedOkxClient
    from executors.okx_client import OKXSimulatedClient
    from trade_execution_gateway import TradeExecutionGateway

    cfg = load_okx_config()
    if not cfg or not cfg.get("api_key"):
        raise RuntimeError("缺少 OKX 凭证（22 credentials.load_okx_config 为空）")
    raw = OKXSimulatedClient(cfg)
    # 网关持 raw（避免 tagged 与 gateway 互相回调成环），23 写操作由 tagged 提交网关
    gateway = TradeExecutionGateway(okx_client=raw, shadow_only=bool(dry_run))
    tagged = DomainTaggedOkxClient(raw, None, gateway=gateway)
    loop = EvolutionExitLoop(gateway=gateway, okx_client=tagged)
    settlement = None
    feedback = None
    if not dry_run:
        settlement, _store, feedback = _build_settlement(gateway)
    loop.exploration_settlement = settlement
    loop.exploration_store = getattr(settlement, "_store", None)
    loop.ftc_feedback = feedback
    return loop, gateway, tagged


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="23 独立离场 runner")
    parser.add_argument("--symbols", default="", help="逗号分隔，补录不在 22 账本中的老仓")
    parser.add_argument(
        "--tags",
        default=",".join(DEFAULT_TAGS),
        help="账本 source 归属前缀（逗号分隔）",
    )
    parser.add_argument("--interval", type=int, default=60, help="巡检间隔秒")
    parser.add_argument("--once", action="store_true", help="只跑一轮")
    parser.add_argument("--dry-run", action="store_true", help="只读影子校验，不执行")
    parser.add_argument(
        "--reconcile-ledger",
        action="store_true",
        help="一次性存量仓对账回填到 22 账本（幂等，不下单）",
    )
    parser.add_argument("--reconcile-source", default="22-reconciled", help="回填来源标签")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    args.symbols = [s for s in str(args.symbols).split(",") if s.strip()]
    args.tags = [t for t in str(args.tags).split(",") if t.strip()]

    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    if args.reconcile_ledger:
        try:
            _loop, gateway, _okx = build_runtime(dry_run=True)
            out = gateway.reconcile_ledger(source=args.reconcile_source)
        except Exception as exc:  # noqa: BLE001
            logger.error("账本对账失败: %s", exc)
            return 2
        logger.info(
            "对账回填完成 inserted=%s skipped=%s",
            out.get("inserted"),
            out.get("skipped"),
        )
        return 0 if out.get("ok") else 1

    try:
        loop, gateway, okx = build_runtime(args.dry_run)
        settlement = getattr(loop, "exploration_settlement", None)
    except Exception as exc:  # noqa: BLE001
        logger.error("运行时构造失败: %s", exc)
        return 2

    while not _STOP:
        try:
            run_once(loop, gateway, okx, args, settlement=settlement)
        except Exception as exc:  # noqa: BLE001 — 单轮失败不影响下一轮
            logger.exception("巡检异常(FAIL-OPEN): %s", exc)
        if args.once:
            break
        for _ in range(max(1, args.interval)):
            if _STOP:
                break
            time.sleep(1)
    logger.info("exit runner 退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
