"""23 域开仓循环（M1-e：entry loop 下沉）。

职责边界：
- 23 负责：闸门编排（执行权/黑名单/耦合/熔断/去重/冷静期/方向状态/子池/集中度/
  probe 上限/禁空）、定容（base × FTC 轨道 × u_open × 分层倍数 × cap）、
  probe 交易所最小量地板、SL/TP 定价、产出 FinalDecisionSignal 并提交 22 网关；
- 11 负责：提供闸门判定/持仓快照/权益/轨道乘数/宏观约束/已用名义/交易所最小量
  等 callable（构造注入），以及成交后的持仓落账与影子审计回调；
- 本模块不 import 任何 11 模块，也不直接持有交易所客户端。

所有闸门 FAIL-OPEN：单闸异常只跳过该闸并按放行处理；顶层异常返回 failed。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Optional

from .chain_events import emit_stage, new_trace_id
from .decision_signal import (
    EvolutionSignalDispatcher,
    build_entry_decision,
    compute_sl_tp_pct,
)

_DEFAULT_CONFIG: dict[str, Any] = {
    "budget_per_coin": 2000.0,
    # 名义地板 200U（杠杆 3x 时约 67U 保证金）；本地 10U 级测试可显式传 config 覆盖
    "min_notional": 200.0,
    "min_notional_probe": 200.0,
    # 名义上限 750U（杠杆 3x 时约 250U 保证金）；阶段 2 可按类覆盖
    "max_notional": 750.0,
    # 杠杆与 40 leverage_cap / 22 MAX_LEVERAGE 对齐（2026-12-12 方案A：2→3）
    "leverage": 3,
    # 探索币种（Quantum 档小币）单币保证金上限，避免小币名义过大放大风险
    "explore_margin_cap": 300.0,
    "subpool_max": 5,
    "probe_max": 2,
    "max_direction_ratio": 0.85,
    "direction_ratio_min_positions": 3,
    "probe_min_sz_buffer": 1.2,
    "sl_floor_pct": 0.04,
    "tp_floor_pct": 0.12,
}

# 按类名义上限 env（阶段 1/2 用；未设置时回落 config["max_notional"]）
_MAX_NOTIONAL_ENV_BY_CLASS: dict[str, str] = {
    "crypto_usdt": "EVOLUTION_MAX_NOTIONAL_CRYPTO_USDT",
    "us_stock": "EVOLUTION_MAX_NOTIONAL_US_STOCK",
    "precious_metal": "EVOLUTION_MAX_NOTIONAL_PRECIOUS_METAL",
}


def _env_positive_float(name: str, default: float) -> float:
    """env 金额读数；非数字或非正数回默认（阶段 0 默认等于现值）。"""
    raw = str(os.getenv(name, "")).strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _env_config_overrides() -> dict[str, Any]:
    """定容与并发参数 env 覆盖（未设置时逐项等于现值）。"""
    return {
        "budget_per_coin": _env_positive_float(
            "EVOLUTION_BUDGET_PER_COIN", _DEFAULT_CONFIG["budget_per_coin"]
        ),
        "min_notional": _env_positive_float(
            "EVOLUTION_MIN_NOTIONAL", _DEFAULT_CONFIG["min_notional"]
        ),
        "min_notional_probe": _env_positive_float(
            "EVOLUTION_MIN_NOTIONAL_PROBE", _DEFAULT_CONFIG["min_notional_probe"]
        ),
        "max_notional": _env_positive_float(
            "EVOLUTION_MAX_NOTIONAL", _DEFAULT_CONFIG["max_notional"]
        ),
        "explore_margin_cap": _env_positive_float(
            "EVOLUTION_EXPLORE_MARGIN_CAP", _DEFAULT_CONFIG["explore_margin_cap"]
        ),
        "max_direction_ratio": _env_positive_float(
            "EVOLUTION_MAX_DIRECTION_RATIO", _DEFAULT_CONFIG["max_direction_ratio"]
        ),
        "sl_floor_pct": _env_positive_float(
            "EVOLUTION_SL_FLOOR_PCT", _DEFAULT_CONFIG["sl_floor_pct"]
        ),
        "tp_floor_pct": _env_positive_float(
            "EVOLUTION_TP_FLOOR_PCT", _DEFAULT_CONFIG["tp_floor_pct"]
        ),
        "subpool_max": int(
            _env_positive_float("EVOLUTION_SUBPOOL_MAX", _DEFAULT_CONFIG["subpool_max"])
        ),
    }


_LONG_ALIASES = {"long", "buy", "up", "open_long", "light_long"}
_SHORT_ALIASES = {"short", "sell", "down", "open_short", "light_short"}
_SHORT_ONLY = "SHORT_ONLY"
_LONG_ONLY = "LONG_ONLY"
_FREEZE = "FREEZE"

# 美股常规开盘（美东时间）；股票代币在开盘缺口前后禁止开仓
_US_OPEN_HOUR, _US_OPEN_MINUTE = 9, 30


def in_us_open_blackout(now=None, window_min: int = 30) -> bool:
    """是否处于美股开盘 ±window_min 分钟窗口（按美东时间，自动处理夏令时）。

    HOOD 2026-12-24：系统在美股开盘前 10 分钟按日内突破追多，开盘 10 分钟内
    -3.7% 缺口。股票代币 24/7 报价，但真实定价发生在美股开盘，必须留禁区。
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    try:
        if now is None:
            now = datetime.now(timezone.utc)
        elif now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        local = now.astimezone(ZoneInfo("America/New_York"))
        minutes = local.hour * 60 + local.minute
        center = _US_OPEN_HOUR * 60 + _US_OPEN_MINUTE
        return center - int(window_min) <= minutes < center + int(window_min)
    except Exception:  # noqa: BLE001 — FAIL-OPEN：时区库异常不阻断交易
        return False


def _env_on(name: str, default: str = "on") -> bool:
    return str(os.getenv(name, default)).strip().lower() in ("1", "true", "on", "yes")


class EvolutionEntryLoop:
    """23 域开仓闸门 + 定容 + 22 下单编排器。

    用法::

        loop = EvolutionEntryLoop(gateway=gateway, blacklist_fn=fn, ...)
        report = loop.run("BTC", "long", u_open=0.8, confidence=0.62, tier="standard")

    run 返回 dict：
      status: opened / blocked / failed
      gate:   被拦截的闸门名（blocked 时）
      reason: 归因说明
      notional_usdt: 最终名义仓位（通过定容后）
      result: 22 网关回执
    """

    def __init__(
        self,
        gateway: Any = None,
        dispatcher: Any = None,
        runtime_dir: str | Path | None = None,
        log_fn: Optional[Callable[[str, str], None]] = None,
        config: dict[str, Any] | None = None,
        # ── 闸门（构造注入，23 不 import 11） ──
        authority_fn: Optional[Callable[[str], bool]] = None,
        blacklist_fn: Optional[Callable[[str], Any]] = None,
        fuse_fn: Optional[Callable[[], Any]] = None,
        has_position_fn: Optional[Callable[[str], bool]] = None,
        cooldown_fn: Optional[Callable[[str, str], Any]] = None,
        direction_state_fn: Optional[Callable[[str, str], Any]] = None,
        subpool_fn: Optional[Callable[[], dict[str, Any]]] = None,
        short_ban_fn: Optional[Callable[[str, str], dict[str, Any]]] = None,
        # ── 定容输入 ──
        equity_fn: Optional[Callable[[], float]] = None,
        track_mult_fn: Optional[Callable[[dict[str, Any] | None], float]] = None,
        asset_class_fn: Optional[Callable[[str], str]] = None,
        macro_constraint_fn: Optional[Callable[[str], dict[str, Any]]] = None,
        used_notional_fn: Optional[Callable[[], dict[str, float]]] = None,
        min_sz_fn: Optional[Callable[[str], float]] = None,
        price_fn: Optional[Callable[[str], float]] = None,
        sltp_fn: Optional[Callable[..., Any]] = None,
        # ── 杠杆口径（22 域 resolve_leverage 注入，23 不 import 22） ──
        leverage_fn: Optional[Callable[[str, float], int]] = None,
        # ── 回调 ──
        on_shadow: Optional[Callable[[dict[str, Any]], None]] = None,
        on_opened: Optional[Callable[[dict[str, Any], dict[str, Any]], None]] = None,
        on_blocked: Optional[Callable[[dict[str, Any], str, str], None]] = None,
    ) -> None:
        self._gateway = gateway
        self._log_fn = log_fn or (lambda msg, level="INFO": None)

        self._dispatcher = dispatcher
        if self._dispatcher is None and gateway is not None:
            from .outbox import default_outbox

            self._dispatcher = EvolutionSignalDispatcher(
                gateway=gateway, runtime_dir=runtime_dir, outbox=default_outbox()
            )

        self._cfg = dict(_DEFAULT_CONFIG)
        self._cfg.update(_env_config_overrides())
        if config:
            self._cfg.update(config)

        self.authority_fn = authority_fn
        self.blacklist_fn = blacklist_fn
        self.fuse_fn = fuse_fn
        self.has_position_fn = has_position_fn
        self.cooldown_fn = cooldown_fn
        self.direction_state_fn = direction_state_fn
        self.subpool_fn = subpool_fn
        self.short_ban_fn = short_ban_fn

        self.equity_fn = equity_fn
        self.track_mult_fn = track_mult_fn
        self.asset_class_fn = asset_class_fn
        self.macro_constraint_fn = macro_constraint_fn
        self.used_notional_fn = used_notional_fn
        self.min_sz_fn = min_sz_fn
        self.price_fn = price_fn
        self.sltp_fn = sltp_fn
        self.leverage_fn = leverage_fn

        self.on_shadow = on_shadow
        self.on_opened = on_opened
        self.on_blocked = on_blocked
        # 配额死锁告警去重（同一 cls+配额只报一次，避免刷屏）
        self._deadlock_warned: set[str] = set()

    # ── 基础设施 ──────────────────────────────────────────────────
    def _log(self, msg: str, level: str = "INFO") -> None:
        try:
            self._log_fn(msg, level)
        except Exception:  # noqa: BLE001
            pass

    def _call(self, fn, default, label: str, args: tuple = ()) -> Any:
        if fn is None:
            return default
        try:
            return fn(*args)
        except Exception as e:  # noqa: BLE001 — 单闸 FAIL-OPEN
            self._log(f"[P2-S4b] {label} 异常(FAIL-OPEN放行): {type(e).__name__}: {e}", "WARN")
            return default

    @staticmethod
    def _inst_id(symbol: str) -> str:
        _s = str(symbol or "").upper()
        return _s if _s.endswith("-USDT-SWAP") else f"{_s}-USDT-SWAP"

    @staticmethod
    def _coin(symbol: str) -> str:
        return str(symbol or "").upper().replace("-USDT-SWAP", "")

    @staticmethod
    def _direction(action: str) -> str:
        # D-2: light_long/light_short 必须归到正确方向，否则方向配额闸门判错边
        _a = str(action or "").strip().lower()
        if _a in _LONG_ALIASES:
            return "long"
        if _a in _SHORT_ALIASES:
            return "short"
        return "short"

    @staticmethod
    def _kline_last_price(kline: dict[str, Any] | None) -> float:
        """kline 可能是标量或 11 的收盘价列表，取最新一根。"""
        if not kline:
            return 0.0
        _close = kline.get("close")
        if isinstance(_close, (list, tuple)):
            _close = _close[-1] if _close else 0.0
        try:
            return float(_close or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _blocked(
        self, ctx: dict[str, Any], gate: str, reason: str, level: str = "WARN"
    ) -> dict[str, Any]:
        self._log(f"[P2-S4b] {ctx['symbol']} 开仓拦截 gate={gate} | {reason}", level)
        # 可观测性：拦截归因固定落 INFO，便于统计"为何无新开仓"
        self._log(f"[BLOCK] {ctx['symbol']} gate={gate} tier={ctx.get('tier')} | {reason}", "INFO")
        _sig = ctx.get("signal") or {}
        _payload = _sig.get("payload") or {}
        emit_stage(
            "N11",
            f"entry_loop.gate.{gate}",
            ctx.get("symbol", "?"),
            "blocked",
            chain_id=str(_payload.get("chain_id") or _sig.get("decision_id") or ""),
            decision_id=str(_sig.get("decision_id") or ""),
            trace_id=str(_payload.get("trace_id") or ""),
            data={"gate": gate, "reason": reason, "tier": ctx.get("tier")},
        )
        if self.on_blocked is not None:
            try:
                self.on_blocked(ctx, gate, reason)
            except Exception:  # noqa: BLE001
                pass
        return {
            "status": "blocked",
            "gate": gate,
            "reason": reason,
            "symbol": ctx["symbol"],
            "direction": ctx["direction"],
            "tier": ctx["tier"],
            "notional_usdt": 0.0,
        }

    # ── 主入口 ────────────────────────────────────────────────────
    def run(
        self,
        symbol: str,
        action: str,
        u_open: float = 1.0,
        d_star: str = "",
        confidence: float = 0.5,
        tier: str = "standard",
        source_tag: str | None = None,
        cbr_sim: float = 0.5,
        signal: dict[str, Any] | None = None,
        kline: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ctx: dict[str, Any] = {
            "symbol": self._coin(symbol),
            "inst_id": self._inst_id(symbol),
            "direction": self._direction(action),
            "u_open": float(u_open or 0.0),
            "d_star": d_star,
            "confidence": float(confidence or 0.0),
            "tier": str(tier or "standard").lower(),
            "source_tag": str(source_tag or "evolution").strip().lower(),
            "cbr_sim": float(cbr_sim if cbr_sim is not None else 0.5),
            "signal": signal or {},
            "kline": dict(kline or {}),
        }
        _sig_meta = ctx["signal"] or {}
        _sig_payload = _sig_meta.get("payload") or {}
        # Outbox/回调重试只携带执行信号；从 payload 恢复首次决策的探索元数据，
        # 不重新读取当前行情的 FTC 选择，也不覆盖主方向/RI/价格。
        _exploration_payload = _sig_payload.get("exploration")
        if not isinstance(_exploration_payload, dict):
            _exploration_payload = {}
        for _field in (
            "ftc_id",
            "ftc_direction",
            "ftc_shadow_direction",
            "ftc_confidence",
            "ftc_rule_version",
            "ftc_selection_mode",
            "ftc_selection_reason",
            "epsilon_ftc",
            "track_multiplier",
            "track_multiplier_shadow",
            "track_sizing_applied",
            "admission_mode",
            "epsilon_admission",
            "admission_reason",
        ):
            if _field in _sig_payload:
                ctx["kline"][_field] = _sig_payload[_field]
            elif _field in _exploration_payload:
                ctx["kline"][_field] = _exploration_payload[_field]
        for _source, _target in (
            ("top_ftc", "ftc_id"),
            ("top_ftc_direction", "ftc_direction"),
            ("top_ftc_selection_mode", "ftc_selection_mode"),
            ("top_ftc_epsilon", "epsilon_ftc"),
        ):
            if _target in ctx["kline"] and _source not in ctx["kline"]:
                ctx["kline"][_source] = ctx["kline"][_target]
        if "top_ftc_track" in _sig_payload and "top_ftc_track" not in ctx["kline"]:
            ctx["kline"]["top_ftc_track"] = _sig_payload["top_ftc_track"]
        elif "ftc_track" in _sig_payload and "top_ftc_track" not in ctx["kline"]:
            ctx["kline"]["top_ftc_track"] = _sig_payload["ftc_track"]
        elif "ftc_track" in _exploration_payload and "top_ftc_track" not in ctx["kline"]:
            ctx["kline"]["top_ftc_track"] = _exploration_payload["ftc_track"]
        ctx["trace_id"] = str(
            _sig_payload.get("trace_id") or _sig_meta.get("trace_id") or new_trace_id(symbol)
        )
        ctx["chain_id"] = str(
            _sig_payload.get("chain_id")
            or _sig_meta.get("decision_id")
            or _sig_payload.get("decision_id")
            or ""
        )
        _check = self._check_gates(ctx)
        if _check is not None:
            return _check

        try:
            _sized = self._size(ctx)
        except Exception as e:  # noqa: BLE001 — 定容异常不阻断主循环
            self._log(f"[P2-S4b] {ctx['symbol']} 定容异常(FAIL-OPEN): {e}", "WARN")
            return {"status": "failed", "reason": f"sizing_exception:{e}", **ctx}
        if _sized.get("status") == "blocked":
            return _sized
        ctx.update(_sized)
        emit_stage(
            "N11",
            "entry_loop.gates",
            ctx["symbol"],
            "pass",
            chain_id=str(ctx.get("chain_id") or ""),
            trace_id=str(ctx.get("trace_id") or ""),
            data={
                "tier": ctx["tier"],
                "u_open": round(float(ctx.get("u_open") or 0.0), 6),
                "notional_usdt": ctx.get("notional_usdt"),
                "quota_attr": ctx.get("quota_attr"),
            },
        )

        return self._dispatch(ctx)

    # ── 闸门链 ────────────────────────────────────────────────────
    def _check_gates(self, ctx: dict[str, Any]) -> Optional[dict[str, Any]]:
        _sym = ctx["symbol"]
        _inst = ctx["inst_id"]
        _dir = ctx["direction"]
        _tag = ctx["source_tag"]
        _tier = ctx["tier"]

        # 0.0 执行权限闸门（影子模式拦截非白名单标签）
        _permit = self._call(self.authority_fn, True, "authority_fn", (_tag,))
        if not _permit:
            if self.on_shadow is not None:
                try:
                    self.on_shadow(ctx)
                except Exception:  # noqa: BLE001
                    pass
            return self._blocked(ctx, "execution_authority", f"tag={_tag} → 影子模式", "WARN")

        # 0.1 统一黑名单
        _bl = self._call(self.blacklist_fn, (False, ""), "blacklist_fn", (_sym,))
        if isinstance(_bl, tuple) and len(_bl) == 2:
            _bl_blocked, _bl_reason = bool(_bl[0]), str(_bl[1])
        else:
            _bl_blocked, _bl_reason = bool(_bl), ""
        if _bl_blocked:
            return self._blocked(ctx, "blacklist", _bl_reason or "dynamic_blacklist")

        # 0.2 股票代币美股开盘缺口禁区（HOOD 2026-12-24 事故直接诱因之一）
        if _env_on("EVOLUTION_US_STOCK_OPEN_BLACKOUT", "on"):
            _blk_cls = str(
                self._call(self.asset_class_fn, "crypto_usdt", "asset_class_fn", (_sym,)) or ""
            )
            if _blk_cls == "us_stock":
                _blk_win = int(_env_positive_float("EVOLUTION_US_OPEN_BLACKOUT_MIN", 30.0))
                if in_us_open_blackout(window_min=_blk_win):
                    return self._blocked(
                        ctx,
                        "us_stock_open_blackout",
                        f"美股开盘 ±{_blk_win} 分钟内禁止开仓（cls={_blk_cls}），"
                        f"股票代币 24/7 报价但定价在开盘缺口",
                        "INFO",
                    )

        # 0.5 u_open/cbr_sim 耦合拦截：强信号 + 弱历史相似度
        if ctx["u_open"] >= 1.0 and ctx["cbr_sim"] < 0.4:
            return self._blocked(
                ctx,
                "u_open_cbr_coupling",
                f"u_open={ctx['u_open']} cbr_sim={ctx['cbr_sim']} < 0.4",
            )

        # 1. 组合熔断
        _fuse = self._call(self.fuse_fn, None, "fuse_fn")
        if _fuse is not None and bool(getattr(_fuse, "block_new_open", False)):
            return self._blocked(ctx, "portfolio_fuse", str(_fuse))

        # 1.5 防重复建仓
        if self._call(self.has_position_fn, False, "has_position_fn", (_inst,)):
            return self._blocked(ctx, "duplicate_position", f"已有持仓 inst_id={_inst}", "DEBUG")

        # 1.6 冷静期
        _cd = self._call(self.cooldown_fn, (False, ""), "cooldown_fn", (_inst, _dir))
        if isinstance(_cd, tuple) and _cd[0]:
            return self._blocked(ctx, "cooldown", str(_cd[1] or "in_cooldown"), "INFO")

        # 1.7 方向状态闸门（FREEZE / SHORT_ONLY / LONG_ONLY）
        #   信号源：11 五域 / 43 战略层 direction_state（非 40 域宏观调控）。
        #   ⚠️ 设计决策（2026-12-06 用户确认）：43 域在 23 入场链路仅允许 A+B 角色
        #   （A=路径源输入 / B=阻力调制），禁止作为入场硬闸门。因此 23 entry23
        #   永不注入 direction_state_fn → 此闸门恒放行（FAIL-OPEN）。如需 43 影响
        #   开仓方向，只能经 B 阻力调制（f_bcrm）间接体现，不得在此硬禁止。
        #   入场的宏观弹性调控（仓位上限/多空比/资产类别）唯一权威是 40 域
        #   macro_constraint.json，经 macro_constraint_fn → asset_class_quota 生效，
        #   不在此处。
        _ds = self._call(self.direction_state_fn, "", "direction_state_fn", (_sym, _dir))
        _ds_blocked, _ds_reason = self._direction_state_blocked(_ds, _dir)
        if _ds_blocked:
            return self._blocked(ctx, "direction_state", _ds_reason)

        # 2. evolution 子池总上限
        _sub = self._call(self.subpool_fn, {}, "subpool_fn") or {}
        _count = int(_sub.get("count", 0) or 0)
        _sub_max = int(self._cfg["subpool_max"])
        if _count >= _sub_max:
            return self._blocked(
                ctx, "subpool_full", f"evolution 子池已满 {_count}/{_sub_max}", "DEBUG"
            )

        # 2b. 方向集中度（tier=trend 允许突破）
        _long = int(_sub.get("long", 0) or 0)
        _short = int(_sub.get("short", 0) or 0)
        _ratio_cap = float(self._cfg["max_direction_ratio"])
        _min_pos = int(self._cfg["direction_ratio_min_positions"])
        if _count >= _min_pos and _tier != "trend":
            _long_ratio = _long / max(_count, 1)
            _short_ratio = _short / max(_count, 1)
            if _dir == "long" and _long_ratio > _ratio_cap:
                return self._blocked(
                    ctx,
                    "direction_concentration",
                    f"多头占比 {_long_ratio*100:.0f}% > {_ratio_cap*100:.0f}% "
                    f"(long={_long}/{_count})",
                )
            if _dir == "short" and _short_ratio > _ratio_cap:
                return self._blocked(
                    ctx,
                    "direction_concentration",
                    f"空头占比 {_short_ratio*100:.0f}% > {_ratio_cap*100:.0f}% "
                    f"(short={_short}/{_count})",
                )

        # 2c. probe 独立上限
        if _tier == "probe":
            _probe_count = int(_sub.get("probe_count", 0) or 0)
            _probe_max = int(self._cfg["probe_max"])
            if _probe_count >= _probe_max:
                return self._blocked(
                    ctx,
                    "probe_full",
                    f"evolution 测试仓已满 {_probe_count}/{_probe_max}",
                    "INFO",
                )

        # 2d. 禁空铁律（分层豁免由注入函数返回 pos_mult/sl_mult）
        ctx["layered_pos_mult"] = 1.0
        ctx["layered_sl_mult"] = 1.0
        if _dir == "short":
            _sb = self._call(self.short_ban_fn, {}, "short_ban_fn", (_sym, _dir)) or {}
            if _sb.get("blocked"):
                return self._blocked(
                    ctx, "short_ban", str(_sb.get("reason") or "SHORT_ONLY_BLACKLIST")
                )
            ctx["layered_pos_mult"] = float(_sb.get("pos_mult", 1.0) or 1.0)
            ctx["layered_sl_mult"] = float(_sb.get("sl_mult", 1.0) or 1.0)
            if _sb.get("reason"):
                self._log(f"[P2-S4b] {_sym} SHORT_BAN 豁免 | {_sb.get('reason')}", "INFO")
        return None

    @staticmethod
    def _direction_state_blocked(_ds: Any, direction: str) -> tuple[bool, str]:
        if isinstance(_ds, tuple) and len(_ds) >= 2:
            return bool(_ds[0]), str(_ds[1])
        _state = str(_ds or "").upper()
        if _state == _FREEZE:
            return True, "direction_state=FREEZE 禁止开仓"
        if _state == _SHORT_ONLY and direction == "long":
            return True, "direction_state=SHORT_ONLY 禁止做多"
        if _state == _LONG_ONLY and direction == "short":
            return True, "direction_state=LONG_ONLY 禁止做空"
        return False, ""

    # ── 定容 ──────────────────────────────────────────────────────
    def _max_notional_for(self, coin_cls: str) -> float:
        """按类名义上限：该类 env > 配置 `max_notional`（默认 750）。"""
        env_name = _MAX_NOTIONAL_ENV_BY_CLASS.get(str(coin_cls))
        if env_name:
            override = _env_positive_float(env_name, 0.0)
            if override > 0:
                return override
        return float(self._cfg["max_notional"])

    def _size(self, ctx: dict[str, Any]) -> dict[str, Any]:
        _sym = ctx["symbol"]
        _inst = ctx["inst_id"]
        _tier = ctx["tier"]
        _dir = ctx["direction"]
        _kline = ctx["kline"] or {}

        _equity = float(self._call(self.equity_fn, 100.0, "equity_fn") or 100.0)
        _coin_cls = str(self._call(self.asset_class_fn, "crypto_usdt", "asset_class_fn", (_sym,)))
        # 40 宏观约束单一快照：供 leverage 钳位 / cap_mode / _apply_quota 复用，
        # 避免同一入场多次调用产生口径漂移（经验 100008238：同一组状态只算一次）。
        _mc = self._call(self.macro_constraint_fn, {}, "macro_constraint_fn", (_coin_cls,)) or {}
        ctx["_mc_snapshot"] = _mc

        _leverage = int(self._cfg["leverage"])
        # P1-2 杠杆口径统一：定容必须用执行层（22 resolve_leverage）最终采用的杠杆，
        # 否则定容按 3x 估算、执行按 7x 落地，单笔保证金风险被放大 2.3 倍
        # （HOOD 2026-12-24：定容日志按 3x 钳位，实际 7x，SL -5% = -35% 保证金）。
        _resolved_lev = self._call(
            self.leverage_fn, None, "leverage_fn", (_tier, float(ctx.get("confidence") or 0.0))
        )
        if _resolved_lev is not None:
            try:
                _rl = int(_resolved_lev)
            except (TypeError, ValueError):
                _rl = 0
            if _rl > 0 and _rl != _leverage:
                self._log(
                    f"[P2-S4b] {_sym} 杠杆口径统一: 配置 {_leverage}x → 执行层 {_rl}x "
                    f"(tier={_tier} conf={float(ctx.get('confidence') or 0.0):.3f})",
                    "INFO",
                )
                _leverage = _rl
        # 40 leverage_cap：只收紧（min）；shadow 不生效；缺字段 FAIL-OPEN。
        if (
            _env_on("EVOLUTION_CAP_LEVERAGE", "on")
            and str(_mc.get("mode") or "").lower() != "shadow"
        ):
            _lev_cap = _mc.get("leverage_cap")
            if _lev_cap is not None:
                try:
                    _capped_lev = int(float(_lev_cap))
                except (TypeError, ValueError):
                    _capped_lev = _leverage
                if 0 < _capped_lev < _leverage:
                    self._log(
                        f"[P2-S4b] {_sym} leverage_cap 钳位: {_leverage}x → {_capped_lev}x "
                        f"(40 leverage_cap={_lev_cap})",
                        "INFO",
                    )
                    _leverage = _capped_lev
        _notional_budget = _equity * _leverage
        _base_budget = min(_notional_budget, float(self._cfg["budget_per_coin"]))

        _track_sizing_enabled = bool(self._cfg.get("ftc_track_sizing_enabled", False))
        if "track_sizing_applied" in _kline:
            _track_sizing_enabled = _track_sizing_enabled and bool(_kline["track_sizing_applied"])
        if "track_multiplier" in _kline:
            if _track_sizing_enabled:
                try:
                    # 0.0 是 discard 的合法值，不能用 `or 1.0` 吞掉。
                    _track_mult = float(_kline["track_multiplier"])
                except (TypeError, ValueError):
                    _track_mult = 1.0
            else:
                # 新 FTC 选择默认 shadow：假设乘数只进审计，不改变真实定容。
                _track_mult = 1.0
        else:
            # 保留 HEAD 既有直接 top_ftc_track 调用方的行为。
            _track_mult = float(
                self._call(self.track_mult_fn, 1.0, "track_mult_fn", (_kline,)) or 0.0
            )
        if _track_mult <= 0:
            return self._blocked(
                ctx,
                "ftc_track_zero",
                f"FTC track={_kline.get('top_ftc_track', 'exploit')} 仓位为 0",
                "DEBUG",
            )

        _notional = _base_budget * _track_mult * float(ctx["u_open"])
        _notional *= float(ctx.get("layered_pos_mult", 1.0) or 1.0)

        _cap_mode = 1.0
        # 49 §3.1：mode=shadow 只观测，不得进入实盘定容；复用 _size 顶部单一快照 _mc。
        if (
            _env_on("EVOLUTION_MACRO_CAP_MODE", "off")
            and str(_mc.get("mode") or "").lower() != "shadow"
        ):
            _caps = _mc.get("aggregate_position_cap_pct", {}) or {}
            _cap_mode = float(_caps.get(_coin_cls, 1.0) or 1.0)
            if _cap_mode < 1.0:
                self._log(
                    f"[P2-S4b] {_sym} 战略层 cap_mode 压缩: cap={_cap_mode:.2f} "
                    f"(cls={_coin_cls}) → {_notional:.1f}U×{_cap_mode:.2f}",
                    "WARN",
                )
        _notional *= _cap_mode

        _max_notional = self._max_notional_for(_coin_cls)
        if _notional > _max_notional:
            self._log(
                f"[P2-S4b] {_sym} 仓位 {_notional:.1f}U > 最大 {_max_notional}U，钳位至上限",
                "DEBUG",
            )
            _notional = _max_notional

        # 探索币种（Quantum 档小币，如 CVX）保证金上限：名义 ≤ cap × 杠杆
        _explore_cap = float(self._cfg.get("explore_margin_cap") or 0.0)
        if _explore_cap > 0 and str(_kline.get("scale_class") or "") == "Quantum":
            _cap_notional = _explore_cap * _leverage
            if _notional > _cap_notional:
                self._log(
                    f"[P2-S4b] {_sym} 探索币保证金钳位: {_notional:.1f}U → {_cap_notional:.1f}U "
                    f"(保证金上限 {_explore_cap:.0f}U × {_leverage}x)",
                    "INFO",
                )
                _notional = _cap_notional

        _price = float((ctx.get("signal") or {}).get("px") or 0.0)
        if _price <= 0:
            _price = self._kline_last_price(_kline)
        if _price <= 0:
            _price = float(self._call(self.price_fn, 0.0, "price_fn", (_inst,)) or 0.0)
        _min_notional, _floor_src = self._resolve_min_notional(_tier, _inst, _price)

        _notional, _quota_attr, _blocked = self._apply_quota(
            ctx, _notional, _coin_cls, _equity, _leverage, _min_notional
        )
        if _blocked is not None:
            return _blocked

        if _notional < _min_notional:
            self._log(
                f"[P2-S4b][ATTR] {_sym} 仓位 {_notional:.1f}U < 最小 {_min_notional:.0f}U "
                f"(tier={_tier} mult={ctx['u_open']:.2f} floor={_floor_src})，跳过 | "
                f"signal_dir={_dir.upper()} mapped_side="
                f"{'buy' if _dir == 'long' else 'sell'} pos_side={_dir} "
                f"exec_path=23.entry_loop",
                "WARN",
            )
            emit_stage(
                "N11",
                "entry_loop.size.floor",
                _sym,
                "blocked",
                chain_id=str(ctx.get("chain_id") or ""),
                trace_id=str(ctx.get("trace_id") or ""),
                data={"gate": "floor_rejected", "notional_usdt": _notional, "tier": _tier},
            )
            return {
                "status": "blocked",
                "gate": "floor_rejected",
                "reason": f"notional={_notional:.1f}U < min={_min_notional:.0f}U",
                "symbol": _sym,
                "direction": _dir,
                "tier": _tier,
                "notional_usdt": _notional,
            }

        return {
            "status": "sized",
            "notional_usdt": _notional,
            "price": _price,
            "coin_cls": _coin_cls,
            "track_mult": _track_mult,
            "cap_mode": _cap_mode,
            "min_notional": _min_notional,
            "quota_attr": _quota_attr,
        }

    def _resolve_min_notional(self, tier: str, inst_id: str, price: float) -> tuple[float, str]:
        """probe 用 max(交易所 minSz×px×1.2, 配置地板)；standard/trend 守配置地板。"""
        if tier != "probe":
            return float(self._cfg["min_notional"]), "config"
        _floor = float(self._cfg["min_notional_probe"])
        if _env_on("EVOLUTION_PROBE_MIN_SZ_FLOOR", "on"):
            _min_sz = float(self._call(self.min_sz_fn, 0.0, "min_sz_fn", (inst_id,)) or 0.0)
            if _min_sz > 0 and price > 0:
                _buffer = float(self._cfg["probe_min_sz_buffer"])
                _ex_floor = _min_sz * price * _buffer
                if _ex_floor > _floor:
                    return _ex_floor, f"exchange({_min_sz}x{price:.6g}x{_buffer})"
        return _floor, "probe_config"

    def _apply_quota(
        self,
        ctx: dict[str, Any],
        notional: float,
        coin_cls: str,
        equity: float,
        leverage: int,
        min_notional: float,
    ) -> tuple[float, str, Optional[dict[str, Any]]]:
        """40/43 弹性约束配额（FAIL-OPEN；缺约束时原样放行）。"""
        if not _env_on("EVOLUTION_QUOTA_GATE", "on"):
            return notional, "quota=NA", None
        # 优先复用 _size 顶部的单一快照（同一次入场口径一致）；缺失则自取（FAIL-OPEN）。
        _mc = ctx.get("_mc_snapshot") or (
            self._call(self.macro_constraint_fn, {}, "macro_constraint_fn", (coin_cls,)) or {}
        )
        if not _mc:
            return notional, "quota=NA", None
        # 49 §3.1：mode=shadow 的宏观约束只观测、不裁决 → 不得影响实盘定容
        if str(_mc.get("mode") or "").lower() == "shadow":
            return notional, f"quota=SKIP(shadow) src={_mc.get('source')}", None

        from dreambuddy_evolution.adapters.asset_class_quota import (
            apply_elastic_constraints,
            build_quota_plan,
            direction_policy,
            evaluate_entry,
        )

        # 持仓富快照（by_class/by_symbol/by_direction/gross）；旧 plain dict 兼容取 by_class。
        _snapshot = self._call(self.used_notional_fn, {}, "used_notional_fn") or {}
        _used_by_cls = _snapshot.get("by_class", _snapshot) if isinstance(_snapshot, dict) else {}

        # 40 caps 口径 A（用户确认 2026-12-12，40 docs §6.1）：
        #   caps.pct = 占账户权益的「名义」比例 → quota[cls] = 权益 × per_class_pct，
        #   禁止再 × leverage、禁止再 × per_class_allocation 权重（避免双重折扣）。
        #   per_class_allocation 仅作 40 域建议配置展示，不参与实盘定容。
        _plan = build_quota_plan(
            total_equity=equity,
            leverage=1.0,
            band_upper_pct=_mc.get("band_upper_pct"),
            exposure_hint=_mc.get("exposure_hint"),
            allocation={coin_cls: 1.0},
            stale=bool(_mc.get("stale")),
        )
        _cls_quota = float((_plan.get("quota") or {}).get(coin_cls) or 0.0)
        if 0.0 < _cls_quota < min_notional:
            _dk = f"{coin_cls}:{_cls_quota:.0f}"
            if _dk not in self._deadlock_warned:
                self._deadlock_warned.add(_dk)
                self._log(
                    f"[P2-S4b][DEADLOCK] {ctx['symbol']} per_class {coin_cls} 配额 "
                    f"{_cls_quota:.0f}U < 最小名义 {min_notional:.0f}U "
                    f"(equity={equity:.0f}U band={_mc.get('band_upper_pct')}%)，"
                    f"权益回升前该类不可能开仓",
                    "WARN",
                )
        _bias_row = (_mc.get("direction_bias") or {}).get(coin_cls) or {}
        _dp = direction_policy(ctx["direction"], _bias_row)
        notional = notional * float(_dp["multiplier"])
        if _dp["probe_only"] and ctx["tier"] != "probe":
            return (
                notional,
                "quota=NA",
                self._blocked(
                    ctx,
                    "direction_bias_probe_only",
                    f"direction_bias 中性，仅允许 probe，当前 tier={ctx['tier']}",
                ),
            )

        # 40 统一弹性钳位（per_symbol / gross / concentration / direction_bias 方案A）。
        # 各约束独立 env 开关（默认 on）；关掉则不把字段传入 → apply_elastic 内部 FAIL-OPEN。
        _elastic_mc: dict[str, Any] = {"mode": _mc.get("mode")}
        if _env_on("EVOLUTION_CAP_PER_SYMBOL", "on"):
            _elastic_mc["per_symbol_pct"] = _mc.get("per_symbol_pct")
        if _env_on("EVOLUTION_CAP_GROSS", "on"):
            _elastic_mc["gross_exposure_pct"] = _mc.get("gross_exposure_pct")
        if _env_on("EVOLUTION_CAP_CONCENTRATION", "on"):
            _elastic_mc["concentration_cap"] = _mc.get("concentration_cap")
        if _env_on("EVOLUTION_CAP_DIRECTION_BIAS", "on"):
            _elastic_mc["direction_bias_range"] = (_mc.get("direction_bias_range") or {}).get(
                coin_cls
            )
        _sym_key = str(ctx["symbol"]).split("-")[0]
        _elastic = apply_elastic_constraints(
            notional=notional,
            equity=equity,
            symbol=_sym_key,
            direction=ctx["direction"],
            confidence=float(ctx.get("confidence") or 0.0),
            mc=_elastic_mc,
            positions=_snapshot,
            min_notional=min_notional,
        )
        notional = float(_elastic["notional"])
        if _elastic["blocked"]:
            self._log(
                f"[P2-S4b][CONSTRAINT] {ctx['symbol']} elastic_block {_elastic['block_reason']} "
                f"| {_elastic['attr']}",
                "WARN",
            )
            return (
                notional,
                _elastic["attr"],
                self._blocked(ctx, "elastic_constraint", _elastic["block_reason"]),
            )
        # 40 方向幅度钳位把仓位压到地板以下 → 地板优先（只回到最小可下单名义），
        # 前提是各天棚 room 仍容得下地板额度；否则保持原样，交由 evaluate_entry 判定。
        _bias_mult = float(_elastic.get("bias_multiplier") or 1.0)
        _room_min = _elastic.get("room_min")
        if 0.0 < notional < min_notional and _bias_mult < 1.0:
            if _room_min is None or float(_room_min) + 1e-9 >= min_notional:
                self._log(
                    f"[P2-S4b][CONSTRAINT] {ctx['symbol']} bias 钳位后 {notional:.1f}U < "
                    f"地板 {min_notional:.0f}U (bias×{_bias_mult:.2f})，按地板下单",
                    "INFO",
                )
                notional = min_notional
        _qv = evaluate_entry(
            asset_class=coin_cls,
            requested_notional=notional,
            used_notional_by_class=_used_by_cls,
            plan=_plan,
            min_notional=min_notional,
        )
        _q_attr = (
            f"quota={_qv.get('quota', 0):.0f}U used={_qv.get('used', 0):.0f}U "
            f"band={_mc.get('band_upper_pct')}% hint={_mc.get('exposure_hint')} "
            f"bias={_dp.get('reason')} stale={_mc.get('stale')} src={_mc.get('source')} "
            f"{_elastic['attr']}"
        )
        if _qv["decision"] == "block_over_quota":
            self._log(
                f"[P2-S4b][CONSTRAINT] {ctx['symbol']} block_over_quota cls={coin_cls} "
                f"used={_qv['used']:.0f}U ≥ quota={_qv['quota']:.0f}U | {_q_attr}",
                "WARN",
            )
            return notional, _q_attr, self._blocked(ctx, "block_over_quota", _q_attr)
        if _qv["decision"] == "constraint_suppressed":
            return (
                notional,
                _q_attr,
                self._blocked(
                    ctx,
                    "constraint_suppressed",
                    f"remaining={_qv['remaining']:.1f}U < min_notional={min_notional:.0f}U",
                ),
            )
        if _qv["decision"] == "allow_clamped":
            self._log(
                f"[P2-S4b][CONSTRAINT] {ctx['symbol']} 配额钳位 {notional:.1f}U → "
                f"{_qv['allowed_notional']:.1f}U | {_q_attr}",
                "INFO",
            )
        return float(_qv["allowed_notional"]), _q_attr, None

    # ── SL/TP + 下单 ──────────────────────────────────────────────
    def _compute_sltp(self, ctx: dict[str, Any], price: float) -> tuple[float, float, float, float]:
        """返回 (sl_px, tp_px, sl_pct, tp_pct)。优先注入的 11 三维参数中心实现。"""
        _raw = self._call(
            self.sltp_fn,
            None,
            "sltp_fn",
            (
                ctx["tier"],
                ctx["direction"],
                price,
                ctx["source_tag"],
                ctx["kline"],
                ctx["symbol"],
            ),
        )
        if isinstance(_raw, (tuple, list)) and len(_raw) == 4:
            try:
                return (
                    float(_raw[0]),
                    float(_raw[1]),
                    float(_raw[2]),
                    float(_raw[3]),
                )
            except (TypeError, ValueError):
                pass

        _atr = float((ctx["kline"] or {}).get("atr_pct", 0.0) or 0.0)
        _sl_pct, _tp_pct = compute_sl_tp_pct(
            ctx["tier"], _atr, float(self._cfg["sl_floor_pct"]), float(self._cfg["tp_floor_pct"])
        )
        if price <= 0:
            return 0.0, 0.0, _sl_pct, _tp_pct
        if ctx["direction"] == "long":
            return price * (1 - _sl_pct), price * (1 + _tp_pct), _sl_pct, _tp_pct
        return price * (1 + _sl_pct), price * (1 - _tp_pct), _sl_pct, _tp_pct

    def _dispatch(self, ctx: dict[str, Any]) -> dict[str, Any]:
        _sym = ctx["symbol"]
        _inst = ctx["inst_id"]
        _dir = ctx["direction"]
        _notional = float(ctx["notional_usdt"])
        _price = float(ctx.get("price") or 0.0)

        _sl_px, _tp_px, _sl_pct, _tp_pct = self._compute_sltp(ctx, _price)
        ctx.update({"sl_px": _sl_px, "tp_px": _tp_px, "sl_pct": _sl_pct, "tp_pct": _tp_pct})

        self._log(
            f"[P2-S4b][ATTR] {_sym} signal_dir={_dir.upper()} "
            f"mapped_side={'buy' if _dir == 'long' else 'sell'} pos_side={_dir} "
            f"exec_path=23.entry_loop→22.gateway | notional={_notional:.1f}U "
            f"tier={ctx['tier']} conf={ctx['confidence']:.3f} d*={ctx['d_star']} "
            f"u_open={ctx['u_open']:.3f} track={ctx.get('track_mult', 1.0):.2f} "
            f"cap={ctx.get('cap_mode', 1.0):.2f} cls={ctx.get('coin_cls', 'NA')} "
            f"{ctx.get('quota_attr', 'quota=NA')} "
            f"decision_id={(ctx.get('signal') or {}).get('decision_id', '-')}",
            "INFO",
        )

        _signal_meta = ctx.get("signal") or {}
        _sig_payload = _signal_meta.get("payload") or {}
        _decision = build_entry_decision(
            symbol=_inst,
            direction=_dir,
            confidence=ctx["confidence"],
            notional_usdt=_notional,
            tier=ctx["tier"],
            price=_price,
            sl_pct=_sl_pct,
            tp_pct=_tp_pct,
            reason=(
                f"evolution_auto_{_dir} conf={ctx['confidence']:.2f} "
                f"d*={ctx['d_star']} tier={ctx['tier']}"
            ),
            source_tag=ctx["source_tag"],
            strategy="evolution",
            d_star=str(ctx["d_star"] or ""),
            ri=float(_sig_payload.get("ri") or ctx.get("confidence") or 0.0),
            l4_v=float(_sig_payload.get("l4_v") or _signal_meta.get("l4_v") or 0.0),
            regime=str(
                _sig_payload.get("regime") or _signal_meta.get("regime") or ctx.get("regime") or ""
            ),
            primary_contradiction=_sig_payload.get("primary_contradiction")
            or _signal_meta.get("primary_contradiction"),
            contradiction_shift=_sig_payload.get("contradiction_shift")
            or _signal_meta.get("contradiction_shift"),
            elastic_result=_sig_payload.get("elastic_result") or _signal_meta.get("elastic_result"),
            cross_validation=_sig_payload.get("cross_validation")
            or _signal_meta.get("cross_validation"),
            path=_sig_payload.get("path") or _signal_meta.get("path"),
            position_mult=float(ctx.get("u_open") or 1.0),
            trace_id=str(ctx.get("trace_id") or ""),
        )
        _decision["payload"]["coin"] = _sym
        _decision["payload"]["position_mult"] = ctx["u_open"]
        _decision["payload"]["sl_pct"] = _sl_pct
        _decision["payload"]["tp_pct"] = _tp_pct

        # 23 产出的 signal 元数据（decision_id/expires_at）若存在，保持 23 主链一致
        _incoming = ctx.get("signal") or {}
        _incoming_payload = _incoming.get("payload") or {}
        _upstream_id = str(
            _incoming_payload.get("upstream_decision_id") or _incoming.get("decision_id") or ""
        )
        if _upstream_id:
            _decision["payload"]["upstream_decision_id"] = _upstream_id
        if isinstance(_incoming_payload.get("exploration"), dict):
            _decision["payload"]["exploration"] = dict(_incoming_payload["exploration"])
        # 重建执行信号时继续携带首次选择，供下一次 outbox/进程重启重试恢复。
        for _field in (
            "ftc_id",
            "ftc_track",
            "ftc_direction",
            "ftc_shadow_direction",
            "ftc_confidence",
            "ftc_rule_version",
            "ftc_selection_mode",
            "ftc_selection_reason",
            "epsilon_ftc",
            "track_multiplier",
            "track_multiplier_shadow",
            "track_sizing_applied",
            "admission_mode",
            "admission_reason",
            "epsilon_admission",
            "normal_probe_threshold",
            "effective_probe_threshold",
            "case_count",
            "case_count_source",
            "exploration_hit",
            "allowed_to_order",
            "counts_as_live_case",
        ):
            if _field in _incoming_payload:
                _decision["payload"][_field] = _incoming_payload[_field]
            elif _field == "ftc_track" and "top_ftc_track" in _incoming_payload:
                _decision["payload"]["ftc_track"] = _incoming_payload["top_ftc_track"]
            elif (
                isinstance(_incoming_payload.get("exploration"), dict)
                and _field in _incoming_payload["exploration"]
            ):
                _decision["payload"][_field] = _incoming_payload["exploration"][_field]
        _chain_id = str(
            _decision["payload"].get("upstream_decision_id")
            or _incoming.get("decision_id")
            or _decision.get("decision_id")
            or ""
        )
        _decision["payload"]["chain_id"] = _chain_id
        ctx["chain_id"] = _chain_id
        emit_stage(
            "N12",
            "entry_loop.dispatch.build_signal",
            _sym,
            "pass",
            chain_id=_chain_id,
            decision_id=str(_decision.get("decision_id") or ""),
            upstream_decision_id=str(_decision["payload"].get("upstream_decision_id") or ""),
            trace_id=str(ctx.get("trace_id") or ""),
            data={
                "action": _decision.get("action"),
                "tier": ctx["tier"],
                "notional_usdt": _notional,
                "confidence": round(float(ctx["confidence"]), 6),
                "ri": _decision["payload"].get("ri"),
                "l4_v": _decision["payload"].get("l4_v"),
                "regime": _decision["payload"].get("regime"),
                "admission_mode": _decision["payload"].get("admission_mode"),
                "epsilon_admission": _decision["payload"].get("epsilon_admission"),
                "ftc_id": _decision["payload"].get("ftc_id"),
                "ftc_track": _decision["payload"].get("ftc_track"),
                "ftc_selection_mode": _decision["payload"].get("ftc_selection_mode"),
                "epsilon_ftc": _decision["payload"].get("epsilon_ftc"),
                "track_multiplier": _decision["payload"].get("track_multiplier"),
                "track_multiplier_shadow": _decision["payload"].get("track_multiplier_shadow"),
                "track_sizing_applied": bool(
                    self._cfg.get("ftc_track_sizing_enabled", False)
                    and _decision["payload"].get("track_sizing_applied", True)
                ),
            },
        )

        if self._dispatcher is None:
            self._log(f"[P2-S4b] {_sym} 无 22 网关，放弃下单", "WARN")
            emit_stage(
                "N14",
                "gateway.submit",
                _sym,
                "failed",
                chain_id=_chain_id,
                decision_id=str(_decision.get("decision_id") or ""),
                trace_id=str(ctx.get("trace_id") or ""),
                data={"reason_code": "NO_GATEWAY"},
            )
            return {
                "status": "failed",
                "reason": "no_gateway_injected",
                "symbol": _sym,
                "direction": _dir,
                "notional_usdt": _notional,
            }

        _res = self._dispatcher.dispatch(_decision)
        _out = {
            "status": "opened" if _res.get("executed") else "failed",
            "symbol": _sym,
            "direction": _dir,
            "tier": ctx["tier"],
            "notional_usdt": _notional,
            "decision_id": _res.get("decision_id") or _decision.get("decision_id"),
            "reason": _res.get("reason", ""),
            "reason_code": _res.get("reason_code", ""),
            "result": _res,
        }
        if not _res.get("executed"):
            self._log(
                f"[P2-S4b] {_sym} {_dir} 建仓失败: "
                f"{_res.get('reason') or _res.get('reason_code') or 'unknown'}",
                "WARN",
            )
            return _out

        if self.on_opened is not None:
            try:
                self.on_opened(ctx, _res)
            except Exception as e:  # noqa: BLE001 — 落账异常不影响已成交订单
                self._log(f"[P2-S4b] {_sym} on_opened 回调异常(FAIL-OPEN): {e}", "WARN")

        self._log(
            f"[P2-S4b] {_sym} {_dir} 建仓成功 | 仓位={_notional:.1f}U tier={ctx['tier']} "
            f"mult={ctx['u_open']:.2f} conf={ctx['confidence']:.2f} d*={ctx['d_star']} "
            f"decision_id={_out['decision_id']}",
            "INFO",
        )
        return _out
