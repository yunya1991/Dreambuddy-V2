"""决策级平仓归因与学习结算应用服务。

22 负责 lot/exit fill 真相；本服务只消费 additive attributions，不按 symbol
猜快照。财务 finalize 唯一，学习调用可补偿重试；ESS 以 upstream ID 幂等。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any, Callable

from dreambuddy_evolution.execution.exploration_decision_store import (
    ExplorationDecisionStore,
)

logger = logging.getLogger(__name__)

_EPSILON_QTY = 1e-12


class ExplorationSettlementService:
    def __init__(
        self,
        store: ExplorationDecisionStore,
        *,
        bridge: Any,
        quantity_fn: Callable[[str], tuple[float | None, float | None]] | None = None,
        notional_fn: Callable[[str], float | None] | None = None,
        strict_ess_update_fn: Callable[..., bool] | None = None,
        ftc_feedback: Any = None,
        ftc_epsilon_fn: Callable[..., Any] | None = None,
        ftc_state_store: Any = None,
    ):
        self._store = store
        self._bridge = bridge
        self._quantity_fn = quantity_fn
        self._notional_fn = notional_fn
        self._strict_ess_update_fn = strict_ess_update_fn
        self._ftc_feedback = ftc_feedback
        self._ftc_epsilon_fn = ftc_epsilon_fn
        self._ftc_state_store = ftc_state_store

    def consume_close_result(
        self,
        result: dict[str, Any] | None,
        *,
        exit_decision_id: str = "",
    ) -> dict[str, Any]:
        result = result if isinstance(result, dict) else {}
        attributions = result.get("attributions")
        report: dict[str, Any] = {
            "exit_decision_id": str(exit_decision_id or ""),
            "accepted_allocations": 0,
            "duplicates": 0,
            "finalized": [],
            "learned": [],
            "failed": 0,
            "skipped": [],
            "reason_codes": [],
        }
        if not isinstance(attributions, list) or not attributions:
            self._reason(report, "attribution_unavailable")
            self._persist_attribution_issue(
                result,
                attributions if isinstance(attributions, list) else [],
                report,
            )
            return report

        touched: set[str] = set()
        fill_issues: dict[str, set[str]] = {}

        def _mark_fill_issue(raw: dict[str, Any], code: str) -> None:
            fill_key = raw.get("exit_fill_pk")
            if fill_key in (None, ""):
                fill_key = raw.get("exit_fill_id")
            if fill_key not in (None, ""):
                fill_issues.setdefault(str(fill_key), set()).add(code)

        for raw in attributions:
            if not isinstance(raw, dict):
                self._reason(report, "invalid_attribution")
                continue
            upstream = str(raw.get("upstream_decision_id") or "").strip()
            if not upstream:
                self._reason(report, "unattributed")
                _mark_fill_issue(raw, "unattributed")
                continue
            if raw.get("attribution_status") not in (None, "", "attributed"):
                code = str(raw.get("attribution_status"))
                self._reason(report, code)
                _mark_fill_issue(raw, code)
                continue
            try:
                if self._store.get(upstream) is None:
                    self._reason(report, "unknown_upstream_decision_id")
                    _mark_fill_issue(raw, "unknown_upstream_decision_id")
                    continue
            except Exception as exc:
                self._reason(report, "state_unavailable")
                _mark_fill_issue(raw, "state_unavailable")
                logger.warning("[EXPLORATION_SETTLE] state unavailable: %s", exc)
                continue

            try:
                # 22 的学习事件键是本地 fill PK；exchange_fill_id 可能为空或
                # 在重复回调中变化，不能用作 allocation 幂等主键。
                exit_fill_key = raw.get("exit_fill_pk")
                if exit_fill_key in (None, ""):
                    exit_fill_key = raw.get("exit_fill_id")
                accepted = self._store.record_allocation(
                    upstream,
                    exit_fill_id=str(exit_fill_key or ""),
                    lot_id=str(raw.get("lot_id") or ""),
                    execution_decision_id=str(raw.get("execution_decision_id") or ""),
                    qty=float(raw.get("qty") or 0.0),
                    realized_pnl=float(raw.get("realized_pnl") or 0.0),
                    allocated_fee=float(raw.get("allocated_fee") or 0.0),
                    entry_px=raw.get("entry_px"),
                    exit_px=raw.get("exit_px"),
                    remaining_decision_qty=raw.get("remaining_decision_qty"),
                )
            except Exception as exc:
                code = (
                    "decision_already_finalized"
                    if "decision_already_finalized" in str(exc)
                    else "allocation_rejected"
                )
                self._reason(report, code)
                _mark_fill_issue(raw, code)
                logger.warning(
                    "[EXPLORATION_SETTLE] allocation rejected upstream=%s: %s",
                    upstream,
                    exc,
                )
                continue
            if accepted:
                report["accepted_allocations"] += 1
            else:
                report["duplicates"] += 1
            touched.add(upstream)

        for upstream in sorted(touched):
            quantity_ready = self._refresh_quantities(upstream)
            if quantity_ready is False:
                self._reason(report, "quantity_lookup_unavailable")
                continue
            decision = self._store.get(upstream)
            if decision and decision.get("finalized_at"):
                continue
            reason = self._store.finalize_block_reason(upstream)
            if reason and reason != "already_finalized":
                self._reason(report, reason)
                continue
            try:
                event = self._store.try_finalize(upstream)
            except Exception as exc:
                self._reason(report, "finalize_state_unavailable")
                logger.warning("[EXPLORATION_SETTLE] finalize failed: %s", exc)
                continue
            if event is None:
                reason = self._store.finalize_block_reason(upstream)
                if reason:
                    self._reason(report, reason)
                continue
            report["finalized"].append(event)
            self._learn_one(upstream, event, report)

        self._persist_attribution_issue(result, attributions, report, fill_issues)
        return report

    def _persist_attribution_issue(
        self,
        result: dict[str, Any],
        attributions: list[Any],
        report: dict[str, Any],
        fill_issues: dict[str, set[str]] | None = None,
    ) -> None:
        """Keep unresolved fills auditable across restarts; never guess a parent."""
        fill_id = result.get("fill_id")
        if fill_id in (None, "") and attributions:
            first = attributions[0] if isinstance(attributions[0], dict) else {}
            fill_id = first.get("exit_fill_pk") or first.get("exit_fill_id")
        if fill_id in (None, ""):
            if any(
                code in report["reason_codes"]
                for code in ("attribution_unavailable", "unattributed")
            ):
                self._reason(report, "unresolved_fill_id_unavailable")
            return

        issue_codes = {
            code
            for code in report["reason_codes"]
            if code in {"attribution_unavailable", "unattributed", "invalid_attribution"}
            or code == "unknown_upstream_decision_id"
            or code.endswith("_unattributed")
        }
        unresolved_state = {
            "allocation_rejected",
            "decision_already_finalized",
            "state_unavailable",
            "finalize_state_unavailable",
        }
        try:
            if issue_codes:
                reason = sorted(issue_codes)[0]
                self._store.record_close_attribution_issue(
                    fill_id,
                    reason_code=reason,
                    details={
                        "exit_decision_id": str(
                            result.get("exit_decision_id") or report.get("exit_decision_id") or ""
                        ),
                        "attribution_status": str(result.get("attribution_status") or ""),
                        "reason_codes": sorted(issue_codes),
                        "realized_pnl": result.get("realized_pnl"),
                    },
                )
            elif attributions and not unresolved_state.intersection(report["reason_codes"]):
                self._store.resolve_close_attribution_issue(fill_id)
            for issue_fill_id, codes in (fill_issues or {}).items():
                self._store.record_close_attribution_issue(
                    issue_fill_id,
                    reason_code=sorted(codes)[0],
                    details={
                        "exit_decision_id": str(
                            result.get("exit_decision_id") or report.get("exit_decision_id") or ""
                        ),
                        "reason_codes": sorted(codes),
                        "upstream_decision_id": next(
                            (
                                str(item.get("upstream_decision_id"))
                                for item in attributions
                                if isinstance(item, dict)
                                and str(item.get("exit_fill_pk") or item.get("exit_fill_id") or "")
                                == issue_fill_id
                            ),
                            "",
                        ),
                    },
                )
        except Exception as exc:
            self._reason(report, "unresolved_attribution_persistence_failed")
            logger.warning(
                "[EXPLORATION_SETTLE] attribution issue persistence failed fill=%s: %s",
                fill_id,
                exc,
            )

    def replay_close_events(
        self,
        events: list[dict[str, Any]],
        *,
        exit_decision_id: str = "",
    ) -> dict[str, Any]:
        """Replay immutable 22 close-fill events through idempotent allocation keys.

        Each event must be the additive close result previously returned by 22
        (or reconstructed by its public query API). No close order is sent.
        """
        aggregate: dict[str, Any] = {
            "events": 0,
            "accepted_allocations": 0,
            "duplicates": 0,
            "finalized": [],
            "learned": [],
            "failed": 0,
            "skipped": [],
            "reason_codes": [],
        }
        for event in events or []:
            if not isinstance(event, dict):
                self._reason(aggregate, "invalid_close_event")
                continue
            aggregate["events"] += 1
            report = self.consume_close_result(
                event,
                exit_decision_id=str(event.get("exit_decision_id") or exit_decision_id),
            )
            for key in (
                "accepted_allocations",
                "duplicates",
                "failed",
            ):
                aggregate[key] += int(report.get(key) or 0)
            for key in ("finalized", "learned", "skipped"):
                aggregate[key].extend(report.get(key) or [])
            for code in report.get("reason_codes") or []:
                self._reason(aggregate, code)
        return aggregate

    def recover_close_fills(
        self,
        loader: Callable[..., list[dict[str, Any]]],
        *,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Replay 22 close fills after callback loss using a durable fill cursor.

        A fill whose allocations could not be persisted blocks the cursor at
        that fill. Learning failure after finalize does not block it because
        the unique finalize event is retried by ``recover_pending``.
        """
        report: dict[str, Any] = {
            "events": 0,
            "accepted_allocations": 0,
            "duplicates": 0,
            "finalized": [],
            "learned": [],
            "failed": 0,
            "skipped": [],
            "reason_codes": [],
            "cursor": 0,
            "blocked_fill_id": None,
        }
        try:
            cursor = int(self._store.get_close_fill_cursor())
        except Exception as exc:
            self._reason(report, "state_unavailable")
            logger.warning("[EXPLORATION_SETTLE] close cursor read failed: %s", exc)
            return report
        report["cursor"] = cursor
        revisit_fill_ids: set[str] = set()
        try:
            revisit_fill_ids = {
                str(item["fill_id"]) for item in self._store.unresolved_close_fills(limit=limit)
            }
        except Exception as exc:
            self._reason(report, "unresolved_attribution_scan_failed")
            logger.warning("[EXPLORATION_SETTLE] unresolved queue read failed: %s", exc)
        try:
            events = loader(after_id=cursor, limit=limit) or []
        except Exception as exc:
            self._reason(report, "close_fill_scan_failed")
            logger.warning("[EXPLORATION_SETTLE] close fill scan failed: %s", exc)
            return report

        blocking = {
            "allocation_rejected",
            "decision_already_finalized",
            "state_unavailable",
            "finalize_state_unavailable",
        }
        for event in events:
            if not isinstance(event, dict):
                self._reason(report, "invalid_close_event")
                report["blocked_fill_id"] = cursor
                return report
            fill_id = event.get("fill_id")
            if fill_id in (None, ""):
                attributions = event.get("attributions") or []
                if isinstance(attributions, list) and attributions:
                    fill_id = attributions[0].get("exit_fill_pk")
            try:
                fill_id = int(fill_id)
            except (TypeError, ValueError):
                self._reason(report, "close_fill_id_unavailable")
                report["blocked_fill_id"] = cursor
                return report

            report["events"] += 1
            result = self.consume_close_result(
                event,
                exit_decision_id=str(event.get("exit_decision_id") or ""),
            )
            for key in ("accepted_allocations", "duplicates", "failed"):
                report[key] += int(result.get(key) or 0)
            for key in ("finalized", "learned", "skipped"):
                report[key].extend(result.get(key) or [])
            codes = result.get("reason_codes") or []
            for code in codes:
                self._reason(report, code)
            if any(code in blocking for code in codes):
                report["blocked_fill_id"] = fill_id
                return report
            try:
                self._store.set_close_fill_cursor(fill_id)
            except Exception as exc:
                self._reason(report, "close_cursor_update_failed")
                report["blocked_fill_id"] = fill_id
                logger.warning(
                    "[EXPLORATION_SETTLE] close cursor update failed fill=%s: %s",
                    fill_id,
                    exc,
                )
                return report
            cursor = fill_id
            report["cursor"] = cursor

        for fill_key in sorted(revisit_fill_ids):
            try:
                fill_pk = int(fill_key)
                revisit_events = loader(after_id=max(0, fill_pk - 1), limit=1) or []
            except (TypeError, ValueError):
                continue
            except Exception as exc:
                self._reason(report, "unresolved_attribution_revisit_failed")
                logger.warning(
                    "[EXPLORATION_SETTLE] unresolved attribution revisit failed fill=%s: %s",
                    fill_key,
                    exc,
                )
                continue
            revisit = next(
                (
                    event
                    for event in revisit_events
                    if isinstance(event, dict) and str(event.get("fill_id")) == fill_key
                ),
                None,
            )
            if revisit is None:
                continue
            report["events"] += 1
            result = self.consume_close_result(
                revisit,
                exit_decision_id=str(revisit.get("exit_decision_id") or ""),
            )
            for key in ("accepted_allocations", "duplicates", "failed"):
                report[key] += int(result.get(key) or 0)
            for key in ("finalized", "learned", "skipped"):
                report[key].extend(result.get(key) or [])
            for code in result.get("reason_codes") or []:
                self._reason(report, code)
        return report

    def recover_pending(self, *, limit: int = 100) -> dict[str, Any]:
        report = {
            "processed": 0,
            "finalized": [],
            "learned": [],
            "failed": 0,
            "skipped": [],
            "reason_codes": [],
        }
        try:
            candidates = self._store.open_settlement_candidates(limit=limit)
        except Exception as exc:
            self._reason(report, "state_unavailable")
            logger.warning("[EXPLORATION_SETTLE] open settlement list failed: %s", exc)
            candidates = []
        for decision in candidates:
            upstream = decision["upstream_decision_id"]
            try:
                quantity_ready = self._refresh_quantities(upstream)
                if quantity_ready is False:
                    self._reason(report, "quantity_lookup_unavailable")
                    continue
                reason = self._store.finalize_block_reason(upstream)
                if reason:
                    if reason not in {"remaining_qty_open", "settled_qty_mismatch"}:
                        self._reason(report, reason)
                    continue
                event = self._store.try_finalize(upstream)
                if event is not None:
                    report["finalized"].append(event["upstream_decision_id"])
            except Exception as exc:
                self._reason(report, "finalize_state_unavailable")
                logger.warning(
                    "[EXPLORATION_SETTLE] quantity recovery failed %s: %s",
                    upstream,
                    exc,
                )
        try:
            pending = self._store.pending_finalizations(limit=limit)
        except Exception as exc:
            self._reason(report, "state_unavailable")
            logger.warning("[EXPLORATION_SETTLE] recovery list failed: %s", exc)
            return report
        for decision in pending:
            upstream = decision["upstream_decision_id"]
            event = self._store.finalize_event(upstream)
            if event is None:
                self._reason(report, "finalize_event_missing")
                continue
            report["processed"] += 1
            self._learn_one(upstream, event, report)
        # 主 ESS 已完成不代表 FTC ε 已完成；独立重试，且不再次调用主学习。
        try:
            epsilon_pending = self._store.pending_ftc_epsilon(limit=limit)
        except Exception as exc:
            self._reason(report, "state_unavailable")
            logger.warning("[EXPLORATION_SETTLE] epsilon recovery list failed: %s", exc)
            return report
        for decision in epsilon_pending:
            upstream = decision["upstream_decision_id"]
            event = self._store.finalize_event(upstream)
            if event is not None:
                self._update_ftc_epsilon(upstream, event, report)
        return report

    def _refresh_quantities(self, upstream: str) -> bool | None:
        """Refresh 22 truth; False means a required lookup failed this round."""
        if self._quantity_fn is None:
            return None
        try:
            total, remaining = self._quantity_fn(upstream)
            if total is None and remaining is None:
                return False
            self._store.update_quantity_state(
                upstream,
                total_decision_qty=total,
                remaining_decision_qty=remaining,
            )
            return True
        except KeyError:
            return False
        except Exception as exc:
            logger.warning(
                "[EXPLORATION_SETTLE] quantity lookup failed upstream=%s: %s",
                upstream,
                exc,
            )
            return False

    def _record_ftc_execution(
        self, upstream: str, event: dict[str, Any], report: dict[str, Any]
    ) -> None:
        if self._ftc_feedback is None or not event.get("ftc_id"):
            return
        try:
            decision = self._store.get(upstream) or {}
            execution_ids = self._store.execution_ids(upstream)
            track = str(event.get("ftc_track") or "")
            sizing_applied = bool(decision.get("track_sizing_applied")) and track in {
                "explore",
                "mixed",
                "exploit",
                "discard",
            }
            self._ftc_feedback.record_execution_final(
                upstream,
                ftc_id=str(event["ftc_id"]),
                realized_pnl=float(event.get("realized_pnl") or 0.0),
                fees=float(event.get("fees") or 0.0),
                settled_qty=float(event.get("settled_qty") or 0.0),
                track=track,
                multiplier=float(decision.get("track_multiplier") or 1.0),
                execution_decision_ids=execution_ids,
                sizing_applied=sizing_applied,
                actual_notional=decision.get("execution_notional"),
                shadow_multiplier=decision.get("track_multiplier_shadow"),
            )
            if self._ftc_state_store is not None and sizing_applied:
                self._ftc_state_store.apply_online_evidence(
                    str(event["ftc_id"]),
                    event_key=f"execution:{upstream}",
                    evidence_type="execution",
                    realized_pnl=float(event.get("realized_pnl") or 0.0),
                    fees=float(event.get("fees") or 0.0),
                )
                self._ftc_feedback.mark_execution_synced(upstream)
        except Exception as exc:  # noqa: BLE001 — FTC 分账失败不阻断主学习
            self._reason(report, "ftc_execution_feedback_unavailable")
            logger.warning(
                "[EXPLORATION_SETTLE] FTC execution feedback failed %s: %s",
                upstream,
                exc,
            )

    def _update_ftc_epsilon(
        self, upstream: str, event: dict[str, Any], report: dict[str, Any]
    ) -> None:
        if self._ftc_epsilon_fn is None:
            return
        decision = self._store.get(upstream) or {}
        if decision.get("ftc_epsilon_status") == "done":
            return
        notional = decision.get("execution_notional")
        if notional in (None, 0) and self._notional_fn is not None:
            try:
                recovered = self._notional_fn(upstream)
                if recovered is not None and float(recovered) > 0:
                    self._store.record_execution_notional(upstream, float(recovered))
                    notional = float(recovered)
            except Exception as exc:
                logger.warning(
                    "[EXPLORATION_SETTLE] notional recovery failed %s: %s",
                    upstream,
                    exc,
                )
        if notional in (None, 0):
            self._reason(report, "ftc_epsilon_notional_unavailable")
            return
        snapshot = decision.get("learning_snapshot") or {}
        confidence = float(snapshot.get("confidence") or decision.get("signal_ri") or 0.0)
        # 22 fill_lot_allocations.realized_pnl is already net of allocated_fee.
        # ``fees`` remains an audit aggregate; subtracting it again biases ε.
        net_pnl = float(event.get("realized_pnl") or 0.0)
        pnl_pct = net_pnl / float(notional)
        try:
            self._ftc_epsilon_fn(
                confidence,
                pnl_pct,
                event_key=upstream,
            )
            self._store.mark_ftc_epsilon_done(upstream)
        except Exception as exc:  # noqa: BLE001
            # event_key 使补偿重试安全；失败不能阻断主 ESS 学习。
            self._reason(report, "ftc_epsilon_update_failed")
            try:
                self._store.fail_ftc_epsilon(upstream, f"{type(exc).__name__}: {exc}")
            except Exception as store_exc:
                logger.warning("[EXPLORATION_SETTLE] epsilon failure state error: %s", store_exc)
            logger.warning(
                "[EXPLORATION_SETTLE] FTC epsilon update failed %s: %s",
                upstream,
                exc,
            )

    def _learn_one(self, upstream: str, event: dict[str, Any], report: dict[str, Any]) -> None:
        try:
            self._record_ftc_execution(upstream, event, report)
            # FTC 整体 ε 与主 ESS 是两条独立反馈；先尝试一次，失败由恢复队列重试。
            self._update_ftc_epsilon(upstream, event, report)
            if not self._store.claim_learning(upstream):
                return
            decision = self._store.get(upstream) or {}
            snapshot = dict(decision.get("learning_snapshot") or {})
            if not snapshot:
                self._store.skip_learning(upstream, "missing_learning_snapshot")
                report["skipped"].append(
                    {"upstream_decision_id": upstream, "reason": "missing_learning_snapshot"}
                )
                self._reason(report, "missing_learning_snapshot")
                return
            if not str(snapshot.get("symbol") or decision.get("symbol") or ""):
                self._store.skip_learning(upstream, "missing_learning_symbol")
                report["skipped"].append(
                    {"upstream_decision_id": upstream, "reason": "missing_learning_symbol"}
                )
                return

            entry_price, exit_price, price_status = self._store.settlement_price_vwap(upstream)
            if entry_price is not None and exit_price is not None:
                if exit_price > entry_price:
                    real_direction = "long"
                elif exit_price < entry_price:
                    real_direction = "short"
                else:
                    real_direction = "wait"
            else:
                # Do not substitute intended position direction for an unknown
                # realized direction; ReflectionEngine treats wait as neutral.
                real_direction = "wait"
            trade_rec = SimpleNamespace(
                decision_id=upstream,
                trade_id=upstream,
                inst_id=str(snapshot.get("inst_id") or decision.get("symbol") or ""),
                symbol=str(snapshot.get("symbol") or decision.get("symbol") or ""),
                direction=str(snapshot.get("action") or decision.get("direction") or ""),
                real_direction=real_direction,
                entry_price=entry_price,
                exit_price=exit_price,
                price_status=price_status,
                pnl=float(event.get("realized_pnl") or 0.0),
                fee=float(event.get("fees") or 0.0),
                qty=float(event.get("settled_qty") or 0.0),
                exit_reason="full_decision_close",
                upstream_decision_id=upstream,
            )
            if self._strict_ess_update_fn is not None:
                result = self._learn_with_strict_ess(trade_rec, snapshot, upstream)
            else:
                result = self._bridge.on_decision_settled(
                    trade_rec, snapshot=snapshot, trade_id=upstream
                )
            result = result if isinstance(result, dict) else {}
            ess_id = str(snapshot.get("ess_id") or "")
            if ess_id and result.get("ess_write_confirmed") is False:
                raise RuntimeError("ESS write unconfirmed")
            counts_as_case = True
            reason = "learned"
            if not ess_id:
                reason = "ess_id_empty_skip_ess"
            self._store.complete_learning(
                upstream,
                result,
                counts_as_case=counts_as_case,
                reason=reason,
            )
            report["learned"].append(upstream)
        except Exception as exc:
            report["failed"] = int(report.get("failed", 0)) + 1
            self._reason(report, "learning_unconfirmed")
            try:
                self._store.fail_learning(upstream, f"{type(exc).__name__}: {exc}")
            except Exception as store_exc:
                logger.warning("[EXPLORATION_SETTLE] fail-learning state error: %s", store_exc)
            logger.warning("[EXPLORATION_SETTLE] learning pending upstream=%s: %s", upstream, exc)

    def _learn_with_strict_ess(
        self, trade_rec: SimpleNamespace, snapshot: dict[str, Any], upstream: str
    ) -> dict[str, Any]:
        """Run reflection and make ESS failure explicit when adapter supports it."""
        from dreambuddy_evolution.engines.reflection_engine import ReflectionEngine

        outcome_direction = str(getattr(trade_rec, "real_direction", "") or "wait")
        outcome = {
            "real_direction": outcome_direction,
            "real_outcome": "TP" if float(trade_rec.pnl) >= 0 else "SL",
        }
        engine = ReflectionEngine()
        cs = engine.calculate_cs(snapshot, outcome)
        reward = engine.apply_reward(
            cs=cs,
            outcome=outcome["real_outcome"],
            cluster_id=str(snapshot.get("cluster_id") or ""),
            ess_id=str(snapshot.get("ess_id") or ""),
            gmax=1.0,
        )
        ess_id = str(snapshot.get("ess_id") or "")
        confirmed = True
        if ess_id:
            confirmed = bool(
                self._strict_ess_update_fn(
                    ess_delta=float(reward.get("ess_delta", 0.0) or 0.0),
                    symbol=str(snapshot.get("symbol") or ""),
                    combo_id=ess_id,
                    ess_type="entry",
                    trade_id=upstream,
                )
            )
        return {
            "cs": cs,
            "ess_delta": reward.get("ess_delta", 0.0),
            "entry_ess_updated": confirmed,
            "ess_write_confirmed": confirmed,
        }

    @staticmethod
    def _reason(report: dict[str, Any], code: str) -> None:
        codes = report.setdefault("reason_codes", [])
        if code and code not in codes:
            codes.append(code)
