"""23 域离场循环（M1-b：exit loop 下沉）。

职责边界：
- 23 负责：持仓巡检编排 → 上下文组装 → EvolutionExitEngine.decide → RL 覆盖 →
  经 22 TradeExecutionGateway 执行平仓/减仓；SL/TP 调整走注入的 okx_client；
- 11 只负责：提供持仓数据、补充 11 本地上下文（RAG/换仓/BCRM/BDSM）、
  平仓落账与反思回调（hooks）；
- 本模块不 import 任何 11 模块，也不直接持有交易所客户端（构造器注入）。

FAIL-OPEN：单仓异常只跳过该仓；顶层异常由调用方兜底。
"""

from __future__ import annotations

import math
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from .chain_events import emit_stage, new_trace_id
from .decision_signal import build_exit_decision

_HERE = Path(__file__).resolve().parents[2]
_DEFAULT_RL_MODEL = _HERE / "dreambuddy_evolution" / "data" / "exit_policy_v1.pt"
_DEFAULT_SHADOW_PATH = _HERE / "dreambuddy_evolution" / "gene_data" / "shadow_rl_samples.jsonl"

# 与 11 旧逻辑一致：exit_engine 统一处理的子池
EXIT_ENGINE_TAGS = {"evolution", "bcrm", "strategy", "event_arbitrage"}


def _env_on(name: str, default: str = "on") -> bool:
    return str(os.getenv(name, default)).strip().lower() in ("1", "true", "on", "yes")


def _to_epoch(value: Any) -> float:
    """entry_time（ISO 字符串 / epoch）→ 秒。无法解析返回 0。"""
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    try:
        _ts = str(value)
        _ts = _ts.replace("Z", "+00:00") if _ts.endswith("Z") else _ts
        return datetime.fromisoformat(_ts).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


class EvolutionExitLoop:
    """23 域持仓离场巡检器。

    用法::

        loop = EvolutionExitLoop(gateway=gateway, okx_client=okx_client)
        report = loop.run(positions, enricher=fn, on_closed=fn, on_ghost=fn)

    positions 为 dict 列表，必需字段：
      inst_id / coin / pos_side / entry_price
    可选字段：current_price / position_usdt / position_qty / entry_time /
      source_tag / confidence / tier
    """

    def __init__(
        self,
        gateway: Any = None,
        okx_client: Any = None,
        dispatcher: Any = None,
        exit_engine: Any = None,
        ess_provider: Any = None,
        log_fn: Optional[Callable[[str, str], None]] = None,
        runtime_dir: str | Path | None = None,
        enable_rl: bool | None = None,
        enable_shadow_rl: bool | None = None,
        rl_model_path: str | Path | None = None,
        shadow_persist_path: str | Path | None = None,
    ) -> None:
        self._gateway = gateway
        self._okx = okx_client
        self._log_fn = log_fn or (lambda msg, level="INFO": None)
        self._runtime_dir = Path(runtime_dir) if runtime_dir else None
        self._ess_provider = ess_provider

        self._dispatcher = dispatcher
        if self._dispatcher is None and gateway is not None:
            from .decision_signal import EvolutionSignalDispatcher
            from .outbox import default_outbox

            self._dispatcher = EvolutionSignalDispatcher(
                gateway=gateway, runtime_dir=runtime_dir, outbox=default_outbox()
            )

        self._engine = exit_engine
        # 修复 P1-5：RL 覆盖默认关闭（Q 网络训练指标发散、仅 2000 样本）。
        # 需显式 EVOLUTION_EXIT_RL=on 才启用；规则链始终兜底。
        self._rl_enabled = (
            _env_on("EVOLUTION_EXIT_RL", default="off") if enable_rl is None else bool(enable_rl)
        )
        self._shadow_enabled = (
            _env_on("EVOLUTION_EXIT_SHADOW_RL")
            if enable_shadow_rl is None
            else bool(enable_shadow_rl)
        )
        self._rl_model_path = Path(rl_model_path) if rl_model_path else _DEFAULT_RL_MODEL
        self._shadow_path = (
            Path(shadow_persist_path) if shadow_persist_path else _DEFAULT_SHADOW_PATH
        )
        self._policy = None
        self._policy_ready = False
        self._shadow_tracker = None
        self._reward_calc = None

    # ── 懒初始化 ──────────────────────────────────────────────────
    def _log(self, msg: str, level: str = "INFO") -> None:
        try:
            self._log_fn(msg, level)
        except Exception:  # noqa: BLE001
            pass

    def _get_engine(self):
        if self._engine is None:
            from dreambuddy_evolution.engines.exit_engine import EvolutionExitEngine

            self._engine = EvolutionExitEngine(
                okx_client=self._okx,
                ess_provider=self._ess_provider,
                ftc_bridge=None,
                shadow_rl_tracker=None,
                log_fn=self._log,
            )
        return self._engine

    def _get_policy(self):
        if self._policy_ready:
            return self._policy
        self._policy_ready = True
        if not self._rl_enabled:
            return None
        try:
            from dreambuddy_evolution.core.exit_rl_policy import CQLTrainer, ShieldedPolicy

            _cql = CQLTrainer(state_dim=8, n_actions=5, lr=1e-4, cql_alpha=0.1)
            if self._rl_model_path.exists():
                _cql.load(str(self._rl_model_path))
                self._log(f"[ExitLoop] ShieldedPolicy 加载 CQL 模型: {self._rl_model_path}", "INFO")
            else:
                self._log(
                    f"[ExitLoop] CQL 模型不存在，ShieldedPolicy FAIL-OPEN(规则兜底): {self._rl_model_path}",
                    "WARN",
                )
                _cql = None
            self._policy = ShieldedPolicy(
                cql_trainer=_cql,
                exit_engine=self._get_engine(),
                log_fn=self._log,
                min_confidence=0.3,
            )
        except Exception as e:  # noqa: BLE001
            self._log(f"[ExitLoop] ShieldedPolicy 初始化异常(FAIL-OPEN): {e}", "WARN")
            self._policy = None
        return self._policy

    def _get_shadow_tracker(self):
        if self._shadow_tracker is not None or not self._shadow_enabled:
            return self._shadow_tracker
        try:
            from dreambuddy_evolution.core.shadow_rl import ShadowRLTracker

            self._shadow_tracker = ShadowRLTracker(
                max_samples=10000, persist_path=self._shadow_path
            )
            self._shadow_tracker.load_from_disk()
            self._log(
                f"[ExitLoop] ShadowRLTracker 初始化 (loaded={self._shadow_tracker.sample_count()})",
                "INFO",
            )
        except Exception as e:  # noqa: BLE001
            self._log(f"[ExitLoop] ShadowRLTracker 初始化异常(FAIL-OPEN): {e}", "WARN")
            self._shadow_tracker = None
        return self._shadow_tracker

    def _get_reward_calc(self):
        if self._reward_calc is None:
            try:
                from dreambuddy_evolution.core.exit_reward_calculator import ExitRewardCalculator

                self._reward_calc = ExitRewardCalculator()
            except Exception as e:  # noqa: BLE001
                self._log(f"[ExitLoop] ExitRewardCalculator 初始化异常(FAIL-OPEN): {e}", "WARN")
        return self._reward_calc

    # ── 主循环 ────────────────────────────────────────────────────
    def run(
        self,
        positions: list[dict[str, Any]],
        enricher: Optional[
            Callable[[dict[str, Any], dict[str, Any]], Optional[dict[str, Any]]]
        ] = None,
        on_closed: Optional[
            Callable[[dict[str, Any], Any, dict[str, Any], dict[str, Any]], None]
        ] = None,
        on_ghost: Optional[Callable[[dict[str, Any], float], None]] = None,
        on_decision: Optional[Callable[[dict[str, Any], Any, dict[str, Any]], None]] = None,
    ) -> dict[str, Any]:
        """巡检一批持仓并执行离场动作，返回汇总报告。"""
        report: dict[str, Any] = {
            "checked": 0,
            "hold": 0,
            "executed": [],
            "failed": [],
            "skipped": 0,
        }
        if not positions:
            return report

        _engine = self._get_engine()
        _policy = self._get_policy()
        _shadow = self._get_shadow_tracker()

        for pos in positions:
            try:
                _res = self._run_one(
                    pos, _engine, _policy, _shadow, enricher, on_closed, on_ghost, on_decision
                )
            except Exception as e:  # noqa: BLE001 — 单仓 FAIL-OPEN
                self._log(f"[ExitLoop] {pos.get('coin', '?')} 巡检异常(FAIL-OPEN): {e}", "WARN")
                _res = {"status": "failed", "reason": f"exception:{e}"}

            report["checked"] += 1
            _status = _res.get("status")
            if _status == "hold":
                report["hold"] += 1
            elif _status == "skipped":
                report["skipped"] += 1
            elif _status == "executed":
                report["executed"].append(_res)
            else:
                _res.setdefault("symbol", pos.get("inst_id") or pos.get("coin") or "?")
                report["failed"].append(_res)

        return report

    def _run_one(self, pos, engine, policy, shadow, enricher, on_closed, on_ghost, on_decision):
        inst_id = str(pos.get("inst_id") or "")
        coin = str(pos.get("coin") or inst_id.split("-")[0]).upper()
        pos_side = str(pos.get("pos_side") or pos.get("direction") or "long").lower()
        entry_price = float(pos.get("entry_price") or 0.0)
        if not inst_id or entry_price <= 0:
            return {"status": "skipped", "reason": "invalid_position"}

        _trace_id = new_trace_id(inst_id)
        emit_stage(
            "E0",
            "exit_loop.sync_position",
            inst_id,
            "enter",
            trace_id=_trace_id,
            data={"pos_side": pos_side, "position_usdt": pos.get("position_usdt")},
        )

        current_price = float(pos.get("current_price") or 0.0)
        position_usdt = float(pos.get("position_usdt") or 0.0)

        # OKX 持仓消失检测（幽灵仓）
        if current_price <= 0 or position_usdt <= 0:
            _gone = self._sync_from_exchange(pos, current_price, position_usdt)
            if _gone is not None:
                current_price, position_usdt = _gone
                if current_price <= 0:
                    if on_ghost is not None:
                        _ghost_px, _ghost_reason = self._resolve_ghost_exit(inst_id, entry_price)
                        on_ghost(pos, _ghost_px, _ghost_reason)
                    self._cleanup_engine_state(pos)
                    return {"status": "skipped", "reason": "ghost_position"}
        if current_price <= 0:
            current_price = entry_price

        upl_ratio = (
            (current_price - entry_price) / entry_price
            if pos_side == "long"
            else (entry_price - current_price) / entry_price
        )
        upl = position_usdt * upl_ratio
        _entry_epoch = _to_epoch(pos.get("entry_time"))
        age_sec = max(0.0, time.time() - _entry_epoch) if _entry_epoch > 0 else 0.0

        _known_epoch = str(
            (self._engine_state(engine, coin, pos_side) or {}).get("position_epoch") or ""
        )
        _position_epoch = self._resolve_position_epoch(
            pos, inst_id, pos_side, allow_query=bool(_known_epoch)
        )
        self._sync_position_epoch(engine, coin, pos_side, _position_epoch)

        ctx: dict[str, Any] = {
            "symbol": coin,
            "inst_id": inst_id,
            "pos_side": pos_side,
            "source_tag": str(pos.get("source_tag") or "").lower(),
            "entry_price": entry_price,
            "current_price": current_price,
            "position_usdt": position_usdt,
            "upl": upl,
            "upl_ratio": upl_ratio,
            "position_age_sec": age_sec,
            "confidence": float(pos.get("confidence") or 0.0),
            "tier": str(pos.get("tier") or "standard").lower(),
            "r_vector": {},
            "ess": 0.5,
            "ftc_track": "exploit",
            "regime": str(pos.get("regime") or ""),
            "d_star": str(pos.get("d_star") or ""),
            "trace_id": _trace_id,
            "position_epoch": _position_epoch,
            "atr_pct": 0.02,
            "current_sl_px": 0.0,
            "current_tp_px": 0.0,
            "okx_algo_triggered": False,
            "has_stronger_signal": False,
            "stronger_signal_info": None,
            "bcrm_reverse_dir": "",
            "bcrm_reverse_conf": 0.0,
            "bcrm_reverse_ts": 0.0,
            "bdsm_direction_constraint": "",
            "rag_context": [],
        }

        if enricher is not None:
            _extra = enricher(pos, ctx)
            if _extra is None:
                return {"status": "skipped", "reason": "enricher_skip"}
            if isinstance(_extra, dict):
                ctx.update(_extra)

        decision = engine.decide(ctx)
        decision = self._apply_rl_override(decision, ctx, policy)
        self._log(
            f"[ExitLoop] {coin} decide: action={decision.action} reason={decision.reason} "
            f"conf={decision.confidence:.2f} upl={upl:.2f}({upl_ratio:.2%}) "
            f"age={int(age_sec / 60)}min",
            "INFO",
        )
        emit_stage(
            "E1",
            "exit_loop.decide",
            inst_id,
            "pass",
            trace_id=_trace_id,
            data={
                "action": decision.action,
                "reason": decision.reason,
                "confidence": round(float(decision.confidence or 0.0), 6),
                "upl_ratio": round(float(upl_ratio), 6),
            },
        )

        if on_decision is not None:
            try:
                on_decision(pos, decision, ctx)
            except Exception as e:  # noqa: BLE001
                self._log(f"[ExitLoop] {coin} on_decision 异常(FAIL-OPEN): {e}", "DEBUG")

        self._record_shadow(shadow, coin, ctx, decision, upl_ratio)

        if decision.action == "hold":
            return {"status": "hold", "action": "hold"}

        if decision.action == "force_close":
            return self._execute_close(pos, inst_id, coin, pos_side, 1.0, decision, ctx, on_closed)

        if decision.action == "partial_close":
            _pct = float((decision.params or {}).get("partial_pct", 0.5) or 0.5)
            _pct = max(0.1, min(0.9, _pct))
            _batch = (decision.params or {}).get("batch")
            if _batch is not None:
                _batch = int(_batch)
                _epoch = str(ctx.get("position_epoch") or "").strip()
                if not _epoch:
                    _epoch = self._resolve_position_epoch(pos, inst_id, pos_side, allow_query=True)
                    ctx["position_epoch"] = _epoch
                    self._sync_position_epoch(engine, coin, pos_side, _epoch)
                if not _epoch:
                    self._rollback_partial_batch(engine, coin, pos_side, _batch)
                    self._log(
                        f"[ExitLoop] {coin} 规则4 batch{_batch} 缺少交易所持仓 cTime，"
                        "fail-closed 跳过；其他风控离场不受影响",
                        "WARN",
                    )
                    return {"status": "skipped", "reason": "position_epoch_required"}
                if not self._batch_idempotency_available():
                    self._rollback_partial_batch(engine, coin, pos_side, _batch)
                    self._log(
                        f"[ExitLoop] {coin} batch{_batch} 无持久化 outbox 可核验，"
                        "fail-closed 跳过",
                        "WARN",
                    )
                    return {"status": "skipped", "reason": "batch_idempotency_unavailable"}
                try:
                    _completed = self._highest_successful_exit_batch(inst_id, pos_side, _epoch)
                except Exception as exc:  # noqa: BLE001 — 无法核验则禁止本批下单
                    self._rollback_partial_batch(engine, coin, pos_side, _batch)
                    self._log(
                        f"[ExitLoop] {coin} batch{_batch} 幂等记录查询失败，"
                        f"fail-closed 跳过: {exc}",
                        "WARN",
                    )
                    return {"status": "skipped", "reason": "batch_idempotency_unavailable"}
                _completed_batch = int(_completed[0]) if _completed else 0
                _duplicate = _completed[1] if _completed else {}
                if _completed_batch >= _batch:
                    self._advance_partial_batch(engine, coin, pos_side, _epoch, _completed_batch)
                    self._log(
                        f"[ExitLoop] {coin} 同持仓周期 {_epoch} 已成功至 "
                        f"batch{_completed_batch}，当前 batch{_batch} 跳过 "
                        f"({_duplicate.get('decision_id')})",
                        "WARN",
                    )
                    return {
                        "status": "skipped",
                        "reason": "exit_batch_already_executed",
                        "batch": _batch,
                        "completed_batch": _completed_batch,
                        "position_epoch": _epoch,
                        "decision_id": _duplicate.get("decision_id"),
                    }
            _close_res = self._execute_close(
                pos, inst_id, coin, pos_side, _pct, decision, ctx, on_closed
            )
            if _batch is not None and _close_res.get("status") != "executed":
                self._rollback_partial_batch(engine, coin, pos_side, _batch)
            elif _batch is not None:
                self._advance_partial_batch(engine, coin, pos_side, _epoch, _batch)
            return _close_res

        if decision.action in ("adjust_sl_tp", "trailing"):
            return self._apply_sl_tp(pos, inst_id, coin, decision, ctx)

        return {"status": "skipped", "reason": f"unsupported_action:{decision.action}"}

    # ── 子步骤 ────────────────────────────────────────────────────
    def _resolve_ghost_exit(self, inst_id: str, entry_price: float) -> tuple[float, str]:
        """幽灵仓落账价与归因。

        返回 ``(px, exit_reason)``：

        - 取到交易所真实成交价 → ``exchange_sltp``：交易所侧 SL/TP/外部平仓的
          正常成交回填，属预期行为，只做账本对齐，不应当作异常告警；
        - 无成交或成交价失真 → ``ghost_exchange_flat``：无法解释的账本残留，
          需要人工核对成交回填。

        原实现直接用 entry_price，导致所有被交易所 SL/TP 成交的仓位
        在账本上记为"平进平出"，已实现盈亏与反思样本失真。
        """
        if not inst_id or self._okx is None or entry_price <= 0:
            return entry_price, "ghost_exchange_flat"
        fn = getattr(self._okx, "get_recent_fills", None)
        if not callable(fn):
            return entry_price, "ghost_exchange_flat"
        try:
            _r = fn(inst_id, limit=10)
            _fills = (_r or {}).get("fills") or []
            if not _fills:
                return entry_price, "ghost_exchange_flat"
            _px = float(_fills[0].get("fill_px") or 0)
            # 安全网：偏离入场价 >30% 视为脏数据，回退
            if _px <= 0 or abs(_px - entry_price) / entry_price > 0.30:
                return entry_price, "ghost_exchange_flat"
            self._log(f"[ExitLoop] {inst_id} 幽灵仓使用真实成交价 {_px} 落账", "INFO")
            return _px, "exchange_sltp"
        except Exception as e:  # noqa: BLE001
            self._log(f"[ExitLoop] 成交价查询失败(FAIL-OPEN): {e}", "DEBUG")
            return entry_price, "ghost_exchange_flat"

    def _sync_from_exchange(self, pos, current_price: float, position_usdt: float):
        """用 OKX 持仓补齐价格/名义；确认无仓返回 (0, 0) 表示幽灵仓。"""
        if self._okx is None:
            return None
        try:
            _q = self._okx.get_positions(pos.get("inst_id"))
            if not _q.get("ok"):
                return None
            _hits = [p for p in (_q.get("positions") or []) if float(p.get("pos", 0) or 0) > 0]
            if not _hits:
                if _q.get("query_failed"):
                    return None
                self._log(
                    f"[ExitLoop] {pos.get('coin')} OKX 无持仓但本地有记录，标记幽灵仓", "WARN"
                )
                return (0.0, 0.0)
            _p = _hits[0]
            _px = float(_p.get("mark_px") or _p.get("last_px") or current_price or 0)
            _qty = abs(float(_p.get("pos", 0) or 0))
            _usdt = position_usdt if position_usdt > 0 else _qty * _px
            # 修复 P1-7：原 max(current_price, _px) 对多头系统性高估浮盈、空头低估。
            # 统一用交易所价（mark→last），缺失才回退本地价。
            return (_px if _px > 0 else current_price, _usdt)
        except Exception as e:  # noqa: BLE001
            self._log(f"[ExitLoop] 持仓同步失败(FAIL-OPEN): {e}", "DEBUG")
            return None

    def _apply_rl_override(self, decision, ctx: dict[str, Any], policy):
        _trace = str(ctx.get("trace_id") or "")
        _node_sym = str(ctx.get("inst_id") or ctx.get("symbol") or "?")
        if policy is None:
            emit_stage(
                "E2",
                "exit_loop.rl_override",
                _node_sym,
                "skip",
                trace_id=_trace,
                data={"reason": "no_policy"},
            )
            return decision
        try:
            import numpy as np

            _tier_idx = {"probe": 0, "standard": 1, "trend": 2}.get(ctx.get("tier", "standard"), 1)
            _state = np.array(
                [
                    ctx["upl_ratio"],
                    ctx["position_age_sec"] / 60.0,
                    ctx["atr_pct"],
                    float(ctx.get("rsi", 50.0) or 50.0),
                    float(ctx.get("ess", 0.5) or 0.5),
                    float(ctx.get("cs", 0.5) or 0.5),
                    float(ctx.get("vol_ratio", 1.0) or 1.0),
                    _tier_idx,
                ],
                dtype=np.float32,
            )
            _action, _params = policy.act_with_shield(_state, ctx)
            _conf = float(_params.get("confidence", 0.0) or 0.0)
            self._log(
                f"[ExitLoop] {ctx['symbol']} RL: action={_action} conf={_conf:.3f} "
                f"shielded={_params.get('shielded', False)}",
                "DEBUG",
            )
            _applied = not (_conf <= 0.7 or _action == "hold" or _action == decision.action)
            emit_stage(
                "E2",
                "exit_loop.rl_override",
                _node_sym,
                "pass" if _applied else "skip",
                trace_id=_trace,
                data={
                    "rule_action": decision.action,
                    "rl_action": _action,
                    "confidence": round(_conf, 6),
                    "shielded": bool(_params.get("shielded", False)),
                    "applied": _applied,
                },
            )
            if not _applied:
                return decision
            from dreambuddy_evolution.engines.exit_engine.exit_decision import ExitDecision

            return ExitDecision(
                action=_action,
                params={"rl_confidence": _conf, "q_values": _params.get("q_values", [])},
                reason=f"evolution_rl:override:{_action}",
                sl_px=decision.sl_px,
                tp_px=decision.tp_px,
                confidence=max(decision.confidence, _conf),
            )
        except Exception as e:  # noqa: BLE001 — RL 失败保留规则决策
            emit_stage(
                "E2",
                "exit_loop.rl_override",
                _node_sym,
                "failed",
                trace_id=_trace,
                data={"error": str(e)},
            )
            self._log(f"[ExitLoop] {ctx.get('symbol')} RL 推理异常(FAIL-OPEN): {e}", "WARN")
            return decision

    def _record_shadow(self, shadow, coin: str, ctx: dict[str, Any], decision, upl_ratio: float):
        _trace = str(ctx.get("trace_id") or "")
        _node_sym = str(ctx.get("inst_id") or coin)
        if shadow is None:
            emit_stage(
                "E3",
                "exit_loop.shadow_record",
                _node_sym,
                "skip",
                trace_id=_trace,
                data={"reason": "no_shadow"},
            )
            return
        try:
            if decision.action == "hold":
                _reward = 0.0
            else:
                _calc = self._get_reward_calc()
                _reward = upl_ratio * 5.0
                if _calc is not None:
                    try:
                        _r = _calc.calculate(
                            {
                                "cs": ctx.get("cs", 0.0),
                                "sl_in_range": True,
                                "pnl_pct": upl_ratio,
                                "tp_pct_target": ctx.get("tp_pct", 0.06),
                                "sl_pct_target": ctx.get("sl_pct", 0.03),
                            }
                        )
                        _reward = _r.get("R_total", _reward)
                    except Exception:  # noqa: BLE001
                        pass
            shadow.record(
                symbol=coin,
                state={
                    "upl_ratio": upl_ratio,
                    "position_age_min": ctx["position_age_sec"] / 60.0,
                    "atr_pct": ctx["atr_pct"],
                    "ess": ctx.get("ess", 0.5),
                    "tier": ctx.get("tier", "standard"),
                    "action": decision.action,
                },
                action=decision.action,
                reward=_reward,
                next_state=None,
            )
            emit_stage(
                "E3",
                "exit_loop.shadow_record",
                _node_sym,
                "pass",
                trace_id=_trace,
                data={"action": decision.action, "reward": round(float(_reward or 0.0), 6)},
            )
        except Exception as e:  # noqa: BLE001
            emit_stage(
                "E3",
                "exit_loop.shadow_record",
                _node_sym,
                "failed",
                trace_id=_trace,
                data={"error": str(e)},
            )
            self._log(f"[ExitLoop] {coin} ShadowRL 记录异常(FAIL-OPEN): {e}", "DEBUG")

    def _resolve_position_epoch(
        self, pos, inst_id: str, pos_side: str, *, allow_query: bool = True
    ) -> str:
        """返回 OKX 当前持仓周期 cTime（毫秒字符串）。

        cTime 在分批减仓期间保持不变，同标的重新开仓后变化。优先使用 runner
        已附带的交易所快照；规则4缺少快照时允许强制查询，绝不使用账本陈旧
        opened_at 或本地推断代替。
        """
        _pos_epoch = pos.get("position_epoch") or pos.get("cTime") or pos.get("ctime")
        if _pos_epoch not in (None, "", 0, "0"):
            try:
                return str(int(float(_pos_epoch)))
            except (TypeError, ValueError):
                return ""
        if not allow_query or self._okx is None:
            return ""
        try:
            _q = self._okx.get_positions(inst_id) or {}
            if not _q.get("ok") or _q.get("query_failed"):
                return ""
            _cands = [
                p for p in (_q.get("positions") or []) if abs(float(p.get("pos", 0) or 0)) > 0
            ]
            _match = next((p for p in _cands if p.get("pos_side") == pos_side), None)
            if _match is None:
                _match = next((p for p in _cands if p.get("pos_side") in (None, "", "net")), None)
            if _match is None and len(_cands) == 1:
                _match = _cands[0]
            if _match is None:
                return ""
            _raw = _match.get("cTime") or _match.get("ctime") or _match.get("position_epoch")
            if _raw in (None, "", 0, "0"):
                return ""
            return str(int(float(_raw)))
        except Exception as exc:  # noqa: BLE001 — 规则4对此 fail-closed
            self._log(f"[ExitLoop] {inst_id} 读取持仓 cTime 失败: {exc}", "WARN")
            return ""

    @staticmethod
    def _engine_state(engine, coin: str, pos_side: str) -> dict[str, Any] | None:
        _fn = getattr(engine, "_state_for", None)
        if not callable(_fn):
            return None
        try:
            return _fn(coin, pos_side)
        except Exception:  # noqa: BLE001 — 测试替身/非标准 engine 不影响下单
            return None

    def _sync_position_epoch(self, engine, coin: str, pos_side: str, position_epoch: str) -> None:
        if not position_epoch:
            return
        _st = self._engine_state(engine, coin, pos_side)
        if _st is None:
            return
        _old_epoch = str(_st.get("position_epoch") or "")
        if _old_epoch and _old_epoch != position_epoch:
            _cleanup = getattr(engine, "cleanup_position", None)
            if callable(_cleanup):
                try:
                    _cleanup(coin, pos_side)
                except Exception:  # noqa: BLE001
                    _st.clear()
            else:
                _st["partial_batch"] = 0.0
                _st["peak_price"] = 0.0
                _st["peak_upl_ratio"] = 0.0
                _st["initial_risk_px"] = 0.0
                _st["trailing_armed"] = 0.0
                _st["be_armed"] = 0.0
            _st = self._engine_state(engine, coin, pos_side)
            self._log(
                f"[ExitLoop] {coin} 检测到新持仓周期 {position_epoch}，"
                f"清理旧周期 {_old_epoch} 的分批/峰值状态",
                "INFO",
            )
        if _st is not None:
            _st["position_epoch"] = position_epoch

    def _advance_partial_batch(
        self, engine, coin: str, pos_side: str, position_epoch: str, batch: int
    ) -> None:
        _st = self._engine_state(engine, coin, pos_side)
        if _st is None:
            return
        if str(_st.get("position_epoch") or "") != position_epoch:
            self._sync_position_epoch(engine, coin, pos_side, position_epoch)
            _st = self._engine_state(engine, coin, pos_side)
        if _st is not None:
            _st["partial_batch"] = max(int(_st.get("partial_batch") or 0), batch)

    def _rollback_partial_batch(self, engine, coin: str, pos_side: str, batch: int) -> None:
        _st = self._engine_state(engine, coin, pos_side)
        if _st is None:
            return
        if int(_st.get("partial_batch") or 0) <= batch:
            _st["partial_batch"] = float(max(0, batch - 1))

    def _batch_idempotency_available(self) -> bool:
        _box = getattr(self._dispatcher, "_outbox", None)
        return _box is not None and callable(getattr(_box, "has_successful_exit_batch", None))

    def _highest_successful_exit_batch(
        self, inst_id: str, pos_side: str, position_epoch: str
    ) -> tuple[int, dict[str, Any]] | None:
        _box = getattr(self._dispatcher, "_outbox", None)
        _epoch_value = float(position_epoch)
        _since = _epoch_value / 1000.0 if _epoch_value > 10_000_000_000 else _epoch_value
        _fn = getattr(_box, "highest_successful_exit_batch", None)
        if callable(_fn):
            return _fn(
                symbol=inst_id,
                direction=pos_side,
                position_epoch=position_epoch,
                since=_since,
            )
        # 兼容只实现精确查询的测试/自定义 outbox。
        _matches = []
        for _batch in (1, 2, 3):
            _row = _box.has_successful_exit_batch(
                symbol=inst_id,
                direction=pos_side,
                position_epoch=position_epoch,
                batch=_batch,
                since=_since,
            )
            if _row is not None:
                _matches.append((_batch, _row))
        return max(_matches, key=lambda item: item[0]) if _matches else None

    def _resolve_close_sz(self, pos, inst_id: str, pos_side: str, ratio: float) -> float:
        """解析平仓数量（支持小数合约，禁止 int 截断）。

        交易所持仓优先；兼容 net 模式与单仓无 side 标记；最后回退账本数量/名义价值。
        """
        _full = 0.0
        if self._okx is not None:
            try:
                _q = self._okx.get_positions(inst_id) or {}
                if _q.get("ok"):
                    _cands = [
                        p for p in (_q.get("positions") or []) if float(p.get("pos", 0) or 0) > 0
                    ]
                    for _p in _cands:
                        if _p.get("pos_side") == pos_side:
                            _full = abs(float(_p.get("pos") or 0))
                            break
                    if _full <= 0:
                        for _p in _cands:
                            if _p.get("pos_side") in (None, "", "net"):
                                _full = abs(float(_p.get("pos") or 0))
                                break
                    if _full <= 0 and len(_cands) == 1:
                        _full = abs(float(_cands[0].get("pos") or 0))
            except Exception as e:  # noqa: BLE001
                self._log(f"[ExitLoop] {inst_id} 查询持仓失败: {e}", "DEBUG")
        if _full <= 0:
            _full = abs(float(pos.get("position_qty") or pos.get("qty") or pos.get("sz") or 0))
        if _full <= 0:
            _px = float(
                pos.get("current_price") or pos.get("last_px") or pos.get("entry_price") or 0
            )
            _notional = float(pos.get("position_usdt") or 0)
            if _px > 0 and _notional > 0:
                _full = _notional / _px
        if _full <= 0:
            return 0.0
        if ratio >= 0.999:
            _sz = round(_full, 8)
        else:
            _sz = _full * max(0.01, min(float(ratio), 1.0))
            if _sz <= 0:
                _sz = _full
        # 按交易所 lotSz 向下对齐，避免 "quantity must be a multiple of lot size"
        _lot = self._lot_sz(inst_id)
        if _lot > 0:
            _aligned = round(math.floor(_sz / _lot + 1e-9) * _lot, 8)
            if _aligned <= 0 and ratio < 0.999:
                # 减仓不足 1 手 → 全平，避免留下无法管理的碎仓
                _aligned = round(math.floor(_full / _lot + 1e-9) * _lot, 8)
            if _aligned > 0:
                _sz = _aligned
        return round(_sz, 8)

    def _lot_sz(self, inst_id: str) -> float:
        """取合约最小下单单位（带进程内缓存），失败返回 0（不做对齐）。"""
        _cache = getattr(self, "_lot_sz_cache", None)
        if _cache is None:
            _cache = {}
            self._lot_sz_cache = _cache
        if inst_id in _cache:
            return _cache[inst_id]
        _lot = 0.0
        try:
            _fn = getattr(self._okx, "get_instrument", None) if self._okx is not None else None
            if callable(_fn):
                _inst = _fn(inst_id) or {}
                if _inst.get("ok"):
                    _lot = float(_inst.get("lot_sz") or 0)
        except Exception as e:  # noqa: BLE001
            self._log(f"[ExitLoop] {inst_id} 查询 lot size 失败: {e}", "DEBUG")
        _cache[inst_id] = _lot
        return _lot

    def _execute_close(self, pos, inst_id, coin, pos_side, ratio, decision, ctx, on_closed):
        _trace = str(ctx.get("trace_id") or "")
        if self._dispatcher is None:
            emit_stage(
                "E4",
                "exit_loop.build_exit_signal",
                inst_id,
                "failed",
                trace_id=_trace,
                data={"reason_code": "NO_GATEWAY", "pos_side": pos_side},
            )
            return {"status": "failed", "reason": "no_gateway"}
        _sz = self._resolve_close_sz(pos, inst_id, pos_side, ratio)
        if _sz <= 0:
            self._log(f"[ExitLoop] {coin} 无法确定平仓数量，跳过", "WARN")
            emit_stage(
                "E4",
                "exit_loop.build_exit_signal",
                inst_id,
                "failed",
                trace_id=_trace,
                data={"reason_code": "SIZE_UNKNOWN", "pos_side": pos_side, "ratio": ratio},
            )
            return {"status": "failed", "reason": "size_unknown"}

        _params = getattr(decision, "params", None) or {}
        _batch = _params.get("batch")
        _sig = build_exit_decision(
            symbol=inst_id,
            direction=pos_side,
            sz=_sz,
            notional_usdt=float(ctx.get("position_usdt") or 0.0),
            reduce_ratio=ratio,
            reason=str(decision.reason or f"23 exit {inst_id}"),
            d_star=str(ctx.get("d_star") or ""),
            regime=str(ctx.get("regime") or ""),
            position_epoch=_batch and ctx.get("position_epoch"),
            batch=_batch,
        )
        if _batch is not None:
            _sig["payload"]["position_epoch"] = str(ctx.get("position_epoch") or "")
        _chain = str(_sig.get("decision_id") or "")
        emit_stage(
            "E4",
            "exit_loop.build_exit_signal",
            inst_id,
            "pass",
            chain_id=_chain,
            decision_id=_chain,
            trace_id=_trace,
            data={
                "action": _sig.get("action"),
                "sz": _sz,
                "pos_side": pos_side,
                "d_star": ctx.get("d_star") or "",
                "regime": ctx.get("regime") or "",
            },
        )
        _res = self._dispatcher.dispatch(_sig)
        if not _res.get("executed"):
            self._log(
                f"[ExitLoop] {coin} {_sig['action']} 失败: "
                f"{_res.get('reason')}({_res.get('reason_code')})",
                "WARN",
            )
            emit_stage(
                "E5",
                "exit_loop.close",
                inst_id,
                "failed",
                chain_id=_chain,
                decision_id=_chain,
                trace_id=_trace,
                data={
                    "reason_code": _res.get("reason_code"),
                    "reason": _res.get("reason"),
                },
            )
            return {
                "status": "failed",
                "reason": _res.get("reason"),
                "reason_code": _res.get("reason_code"),
                "action": _sig["action"],
            }

        self._log(
            f"[ExitLoop] {coin} {_sig['action']} 成功 sz={_sz} decision_id={_sig['decision_id']}",
            "INFO",
        )
        emit_stage(
            "E5",
            "exit_loop.close",
            inst_id,
            "pass",
            chain_id=_chain,
            decision_id=_chain,
            trace_id=_trace,
            data={"action": _sig["action"], "sz": _sz, "ratio": ratio},
        )
        if ratio < 0.999:
            # P2：部分减仓后刷新剩余数量，避免下一轮用旧仓位重复减仓
            self._refresh_partial_size(pos, inst_id, pos_side, ratio, ctx)
        if on_closed is not None:
            try:
                on_closed(pos, decision, _res, ctx)
            except Exception as e:  # noqa: BLE001
                self._log(f"[ExitLoop] {coin} on_closed 异常(FAIL-OPEN): {e}", "WARN")
        if ratio >= 0.999:
            # P1-1：全平后清理持仓级状态，避免同币二次开仓继承 peak/partial/风险基准
            self._cleanup_engine_state(pos)
        emit_stage(
            "E6",
            "exit_loop.settle",
            inst_id,
            "pass",
            chain_id=_chain,
            decision_id=_chain,
            trace_id=_trace,
            data={"ratio": ratio, "full_close": ratio >= 0.999},
        )
        return {
            "status": "executed",
            "action": _sig["action"],
            "sz": _sz,
            "decision_id": _sig["decision_id"],
        }

    def _refresh_partial_size(self, pos, inst_id, pos_side, ratio, ctx) -> None:
        """部分减仓后同步剩余仓位（优先 22 账本，其次按比例折算）。FAIL-OPEN。"""
        try:
            _remaining = None
            _gw = getattr(self._dispatcher, "_gateway", None)
            if _gw is not None and hasattr(_gw, "get_position"):
                _row = _gw.get_position(inst_id, pos_side)
                if _row:
                    _remaining = float(_row.get("qty") or 0.0)
            if _remaining is None:
                _q0 = float(pos.get("position_qty") or pos.get("sz") or 0.0)
                if _q0 > 0:
                    _remaining = max(0.0, _q0 * (1.0 - float(ratio)))
            if _remaining is None:
                return
            pos["position_qty"] = _remaining
            if float(ctx.get("position_qty") or 0.0) > 0:
                ctx["position_qty"] = _remaining
            _usdt = float(ctx.get("position_usdt") or 0.0)
            if _usdt > 0:
                ctx["position_usdt"] = _usdt * (1.0 - float(ratio))
                pos["position_usdt"] = ctx["position_usdt"]
            self._log(f"[ExitLoop] {inst_id} 部分减仓后剩余 qty={_remaining}", "INFO")
        except Exception as e:  # noqa: BLE001
            self._log(f"[ExitLoop] 剩余仓位刷新失败(FAIL-OPEN): {e}", "DEBUG")

    def _cleanup_engine_state(self, pos) -> None:
        """平仓/幽灵仓后清理引擎持仓级状态（P1-1），FAIL-OPEN。"""
        try:
            _engine = self._engine
            if _engine is None or not hasattr(_engine, "cleanup_position"):
                return
            _coin = str(pos.get("coin") or str(pos.get("inst_id") or "").split("-")[0]).upper()
            _side = str(pos.get("pos_side") or pos.get("direction") or "").lower() or None
            if _coin:
                _engine.cleanup_position(_coin, _side)
        except Exception as e:  # noqa: BLE001
            self._log(f"[ExitLoop] 持仓状态清理失败(FAIL-OPEN): {e}", "DEBUG")

    def _apply_sl_tp(self, pos, inst_id, coin, decision, ctx):
        if self._okx is None:
            return {"status": "failed", "reason": "no_okx_client"}
        _new_sl = float(decision.sl_px or 0.0) or float(ctx.get("current_sl_px") or 0.0)
        _new_tp = float(decision.tp_px or 0.0) or float(ctx.get("current_tp_px") or 0.0)
        if _new_sl <= 0 and _new_tp <= 0:
            return {"status": "skipped", "reason": "no_sl_tp"}

        # 硬门禁：止损单调（P0-1）。任何决策来源（规则/RL 覆盖）都不得把 SL 往不利方向改。
        _cur_sl = float(ctx.get("current_sl_px") or 0.0)
        _side = str(ctx.get("pos_side") or "long").lower()
        if _new_sl > 0 and _cur_sl > 0:
            if _side == "long":
                _new_sl = max(_new_sl, _cur_sl)
            else:
                _new_sl = min(_new_sl, _cur_sl)
        # 无实质变化不下单：避免每轮 cancel + 重挂（5bp 内视为相同）
        _sl_same = _cur_sl <= 0 or abs(_new_sl - _cur_sl) < _cur_sl * 0.0005
        _cur_tp = float(ctx.get("current_tp_px") or 0.0)
        _tp_same = _new_tp <= 0 or (_cur_tp > 0 and abs(_new_tp - _cur_tp) < 1e-9)
        if _sl_same and _tp_same:
            return {"status": "skipped", "reason": "sl_tp_unchanged"}
        try:
            if hasattr(self._okx, "cancel_algo_orders"):
                self._okx.cancel_algo_orders(inst_id=inst_id)
            if not hasattr(self._okx, "place_stop_loss_take_profit"):
                return {"status": "failed", "reason": "sltp_unsupported"}
            self._okx.place_stop_loss_take_profit(
                inst_id=inst_id,
                pos_side=str(ctx.get("pos_side") or "long"),
                stop_loss_px=_new_sl,
                take_profit_px=_new_tp,
                reason=decision.reason,
            )
        except Exception as e:  # noqa: BLE001
            self._log(f"[ExitLoop] {coin} {decision.action} 失败: {e}", "WARN")
            return {"status": "failed", "reason": f"sltp_error:{e}", "action": decision.action}
        self._log(f"[ExitLoop] {coin} {decision.action} SL→{_new_sl:.4f} TP→{_new_tp:.4f}", "INFO")
        return {"status": "executed", "action": decision.action}
