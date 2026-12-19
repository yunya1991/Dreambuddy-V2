"""22 执行层 — 13 域离场权威（实盘持仓离场决策与执行）。

SPEC: ``.trae/specs/13域离场统一收口与实盘接入/tasks.md`` Task 10
（目标已从 50 域/V15 收口为 **22 域持仓管理**）。

职责边界：
- 13 域 ``RiskEngine.check_exit`` 是离场决策 SSoT（含 regime 参数集）；
- 22 域是持仓与真实下单唯一出口：本模块每 tick 读取交易所真实持仓 →
  逐笔调 13 域决策 → ``CLOSE`` 全平、``REDUCE`` 按 ``reduce_frac`` 部分平仓
  （两者均 reduce-only）；
- 与 OCO（SL/TP 条件单）并行：开关关闭时本模块零动作，行为与接入前一致，
  由 OCO 兜底。

安全约束：
- ``EXIT_AUTHORITY_ENABLED`` 默认关闭（未显式开启绝不读持仓/下单）；
  systemd 不接受数字开头的变量名，故同时兼容历史名 ``22_EXIT_AUTHORITY_ENABLED``；
- kill switch：``EXIT_AUTHORITY_KILL=1``（兼容 ``22_EXIT_AUTHORITY_KILL``）或
  ``runtime/EXIT_AUTHORITY_KILL`` 文件存在 → 每 tick 检查并整轮阻断；
- FAIL-OPEN：持仓/引擎/下单任何异常只留痕，不抛给调用方（OCO 仍在）；
- 幂等：同持仓平仓后在 ``idempotent_window_s`` 内不重复提交；
- 跨 tick 持有 ``mfe / trailing_armed / trailing_stop / px_window`` 状态，
  否则 Chandelier 跟踪止损每 tick 重置、永不激活（对齐 13 域 shadow runner）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
_RISK_DIR = REPO_ROOT / "13-通用风控模块"

KILL_FILE = Path(__file__).resolve().parent / "runtime" / "EXIT_AUTHORITY_KILL"
DEFAULT_STATE_PATH = Path(__file__).resolve().parent / "runtime" / "exit_authority_state.json"
DEFAULT_AUDIT_PATH = Path(__file__).resolve().parent / "audit" / "exit_authority.jsonl"
DEFAULT_LEDGER_DB = Path(__file__).resolve().parent / "runtime" / "position_ledger.db"
SOURCE_TAG = "13-exit-authority"

_ENABLED_VALUES = ("1", "true", "on", "yes")
# systemd 拒绝数字开头的环境变量名；新名合法，旧名保留供 shell 兼容
_ENABLED_ENV = "EXIT_AUTHORITY_ENABLED"
_LEGACY_ENABLED_ENV = "22_EXIT_AUTHORITY_ENABLED"
_KILL_ENV = "EXIT_AUTHORITY_KILL"
_LEGACY_KILL_ENV = "22_EXIT_AUTHORITY_KILL"
# 真实 ATR 注入开关（默认关闭，显式 opt-in 才启用，保持线上 baseline）
_REAL_ATR_ENV = "EXIT_AUTHORITY_USE_REAL_ATR"
# ATR 取样周期可配：1H 的单位波动偏低（实测 0.4%~1.4%，远低于默认 2%），
# 4H 更贴近日内持仓的实际波动尺度；极端低波动标的可退到 1D。
# 非法值回退默认档，避免一个手误把 OKX 拉挂或让 ATR 失真。
_REAL_ATR_BAR_ENV = "EXIT_AUTHORITY_ATR_BAR"
_REAL_ATR_BAR_DEFAULT = "4H"
_REAL_ATR_BAR_ALLOWED = ("1H", "2H", "4H", "6H", "12H", "1D")
_REAL_ATR_CACHE_TTL = 600.0  # 10 分钟；ATR 不需要每 tick 重算
_REAL_ATR_KLINE_LIMIT = 30  # 足够算 ATR14（14 个 TR 需 15 根，留余量）
_FALLBACK_ATR_PCT = 0.02


# 与 13 域影子 runner 同一份离场参数集（单一来源，避免两处配置漂移）
DEFAULT_EXIT_CONFIG: Dict[str, Any] = {
    "max_loss_stop": {"max_loss_margin_pct": 0.5},
    "max_hold_time": {"max_hold_sec": 30 * 86400},
    "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.04},
    "take_profit_barrier": {
        "tp_method": "pct",
        "take_profit_pct": 0.06,
        "tp_reduce_frac": 0.5,
    },
    "time_barrier": {"time_barrier_sec": 86400, "time_barrier_min_profit_pct": 0.01},
    "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.025},
    "exit_regimes": {
        "trend": {
            "trailing_stop": {
                "trailing_method": "chandelier",
                "trailing_arm_pct": 0.01,
                "chandelier_N": 22,
                "chandelier_k": 3.0,
            },
            "max_hold_time": {"max_hold_sec": 365 * 86400},
            "time_barrier": {"time_barrier_sec": 365 * 86400, "time_barrier_min_profit_pct": 0.01},
        },
        "chop": {
            "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.02},
        },
    },
}

_13_MODULES: Optional[Dict[str, Any]] = None
_LOAD_ERROR = ""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _base_symbol(inst_id: str) -> str:
    """``DOT-USDT-SWAP`` → ``DOT``（regime 缓存按基础币种为键）。"""
    return str(inst_id or "").strip().upper().replace("/", "-").split("-")[0]


def resolve_position_strategy(
    inst_id: str,
    pos_side: str,
    *,
    db_path: Optional[Path] = None,
) -> str:
    """只读 open lots；只有唯一、可信的入场策略来源才返回，否则 unknown。"""
    path = Path(db_path or DEFAULT_LEDGER_DB)
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "SELECT DISTINCT source_detail FROM position_lots"
                " WHERE inst_id=? AND pos_side=? AND status='open' AND remaining_qty>0",
                (inst_id, pos_side),
            ).fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return "unknown"
    sources = {str(row[0] or "").strip() for row in rows}
    sources.discard("")
    if sources.intersection({"migration", "unknown", SOURCE_TAG}):
        return "unknown"
    return next(iter(sources)) if len(sources) == 1 else "unknown"


# ---------------------------------------------------------------- 13 加载


def _load_13_exit() -> Optional[Dict[str, Any]]:
    """按需加载 13 域离场组件（包名隔离，与 risk_bridge 同构）。

    11/12/13/16/50 都存在顶层 ``core`` 包：加载 13 前临时把 13 目录置顶并摘除
    ``core.*`` 缓存，加载后恢复，避免跨域包冲突。失败返回 None（调用方跳过本轮）。
    """
    global _13_MODULES, _LOAD_ERROR
    if _13_MODULES is not None:
        return _13_MODULES or None

    saved_path = list(sys.path)
    _13_str = str(_RISK_DIR)
    sys.path[:] = [p for p in sys.path if p != _13_str]
    sys.path.insert(0, _13_str)

    saved = {k: v for k, v in sys.modules.items() if k == "core" or k.startswith("core.")}
    for key in list(saved):
        del sys.modules[key]
    try:
        from core.context import (  # noqa: E402
            Direction,
            ExitAction,
            MarketSnapshot,
            PositionState,
            RiskContext,
        )
        from core.engine import RiskEngine  # noqa: E402
        from core.exit_snapshots import SnapshotParamProvider, SnapshotStore  # noqa: E402
        from core.regime_adapter import resolve_exit_regime  # noqa: E402

        _13_MODULES = {
            "Direction": Direction,
            "ExitAction": ExitAction,
            "MarketSnapshot": MarketSnapshot,
            "PositionState": PositionState,
            "RiskContext": RiskContext,
            "RiskEngine": RiskEngine,
            "SnapshotParamProvider": SnapshotParamProvider,
            "SnapshotStore": SnapshotStore,
            "resolve_exit_regime": resolve_exit_regime,
        }
        return _13_MODULES
    except Exception as exc:  # noqa: BLE001
        _LOAD_ERROR = f"{type(exc).__name__}: {exc}"
        _13_MODULES = {}
        return None
    finally:
        for key in [k for k in sys.modules if k == "core" or k.startswith("core.")]:
            del sys.modules[key]
        sys.modules.update(saved)
        sys.path[:] = saved_path


def build_exit_engine(
    config: Optional[Dict[str, Any]] = None,
    param_provider: Optional[Any] = None,
) -> Any:
    """构造 13 RiskEngine；默认注入 60 秒只读快照 provider，失败回安全基线。"""
    modules = _load_13_exit()
    if not modules:
        return None
    try:
        base = config or DEFAULT_EXIT_CONFIG
        if param_provider is None:
            store = modules["SnapshotStore"](_RISK_DIR / "artifacts" / "exit_snapshots", base)
            param_provider = modules["SnapshotParamProvider"](store, ttl_sec=60.0)
        engine = modules["RiskEngine"]({"exit": base, "exit_param_provider": param_provider})
        engine.register_default_rules()
        return engine
    except Exception:  # noqa: BLE001
        return None


def _action_value(result: Any) -> str:
    action = getattr(result, "action", None)
    value = getattr(action, "value", action)
    return str(value or "hold").lower()


def _engine_check(engine: Any, position: Any, regime: str) -> Any:
    """兼容 ``RiskEngine.check_exit`` 与 ``ExitEngine.check``（注入替身亦然）。"""
    fn = getattr(engine, "check_exit", None) or getattr(engine, "check", None)
    if fn is None:
        raise AttributeError("engine 缺少 check_exit/check 方法")
    return fn(position, exit_regime=regime)


def _priority_value(result: Any) -> str:
    priority = getattr(result, "priority", None)
    value = getattr(priority, "value", priority)
    return str(value or "")


# ---------------------------------------------------------------- 状态/审计


def _load_state(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("positions"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"positions": {}}


def _save_state(path: Path, state: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass  # 状态落盘失败不阻断离场（FAIL-OPEN）


def _default_alert(level: str, message: str, details: dict | None = None) -> None:
    """平仓失败推 15 飞书；凭证缺失/导入失败静默（不阻断主流程）。"""
    try:
        _15 = REPO_ROOT / "15-监控告警系统"
        if str(_15) not in sys.path:
            sys.path.insert(0, str(_15))
        import feishu_alert  # noqa: PLC0415

        feishu_alert.send_alert("trading", level, message, details=details or {}, system=SOURCE_TAG)
    except Exception:  # noqa: BLE001
        pass


class ExitAuthority:
    """把 13 域 ``check_exit`` 决策落到 22 域真实持仓平仓。

    Args:
        gateway: 22 ``TradeExecutionGateway``（真实下单唯一出口）。
        okx_client: 需暴露 ``get_positions()``；None 时必须注入 position_source。
        engine: 可注入的 13 离场引擎（测试/复用）；None 时按 config 构造。
        position_source: 可选持仓来源 callable，返回 get_positions 同构 dict。
        enabled: None 时读 ``EXIT_AUTHORITY_ENABLED``；显式 bool 覆盖（测试用）。
        live: False 时只决策与留痕、不提交订单（dry-run）。
    """

    def __init__(
        self,
        gateway: Any,
        okx_client: Any = None,
        *,
        engine: Any = None,
        config: Optional[Dict[str, Any]] = None,
        state_path: str | Path | None = None,
        audit_path: str | Path | None = None,
        kill_file: str | Path | None = None,
        position_source: Optional[Callable[[], Any]] = None,
        enabled: Optional[bool] = None,
        live: bool = True,
        idempotent_window_s: float = 300.0,
        max_batch: int = 20,
        alert_fn: Optional[Callable[[str, str, dict], None]] = None,
        strategy_resolver: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self.gateway = gateway
        self.okx_client = okx_client
        self.engine = engine
        self.config = config or DEFAULT_EXIT_CONFIG
        self.state_path = Path(state_path) if state_path else DEFAULT_STATE_PATH
        self.audit_path = Path(audit_path) if audit_path else DEFAULT_AUDIT_PATH
        self.kill_file = Path(kill_file) if kill_file else KILL_FILE
        self.position_source = position_source
        self._enabled_override = enabled
        self.live = bool(live)
        self.idempotent_window_s = float(idempotent_window_s)
        self.max_batch = max(0, int(max_batch))
        self.alert_fn = alert_fn if alert_fn is not None else _default_alert
        self.strategy_resolver = strategy_resolver or resolve_position_strategy
        # CLOSE 用时间窗幂等；REDUCE 用「信号状态位」幂等（见 run_once）
        self._recent_close: Dict[str, float] = {}
        # 与引擎共享的 60s 快照 provider（惰性构造；用于 params_source 观测）
        self._provider: Any = None
        # 真实 ATR 内存缓存：{inst_id: (atr_pct, updated_ts)}
        # TTL = 10min，避免每 tick 都拉 OKX klines（FAIL-OPEN 回退 0.02）
        self._atr_cache: Dict[str, tuple[float, float]] = {}

    # ---------------------------------------------------------- 开关

    def _enabled(self) -> bool:
        if self._enabled_override is not None:
            return bool(self._enabled_override)
        for name in (_ENABLED_ENV, _LEGACY_ENABLED_ENV):
            if str(os.getenv(name, "0")).strip().lower() in _ENABLED_VALUES:
                return True
        return False

    def _killed(self) -> bool:
        if any(str(os.getenv(name, "0")).strip() == "1" for name in (_KILL_ENV, _LEGACY_KILL_ENV)):
            return True
        try:
            return self.kill_file.exists()
        except OSError:
            return False

    def _use_real_atr(self) -> bool:
        """真实 ATR 注入开关（显式 opt-in 才启用，FAIL-OPEN 默认 False）。"""
        return str(os.getenv(_REAL_ATR_ENV, "0")).strip().lower() in _ENABLED_VALUES

    def _atr_bar(self) -> str:
        """ATR 取样周期：env 覆盖，非法值回退默认档（FAIL-OPEN）。"""
        raw = str(os.getenv(_REAL_ATR_BAR_ENV, _REAL_ATR_BAR_DEFAULT)).strip().upper()
        return raw if raw in _REAL_ATR_BAR_ALLOWED else _REAL_ATR_BAR_DEFAULT

    def _atr_source_label(self) -> str:
        """来源标签随周期变化：okx_4h_atr14_sma / okx_1d_atr14_sma。"""
        return f"okx_{self._atr_bar().lower()}_atr14_sma"

    def _compute_atr_pct(self, inst_id: str, now_ts: float) -> float:
        """拉 OKX K 线（周期可配 1H/4H/1D）算 ATR14 SMA / 最新收盘价，FAIL-OPEN 回退 _FALLBACK_ATR_PCT。

        缓存（内存 + state）双保险：
          - 内存缓存 TTL = 10min，避免每 tick 都请求 OKX public endpoint；
          - state 持久化让进程重启后 ATR 仍新鲜；
          - 任何异常（网络/解析/数据不足）→ 直接回退，不阻断离场主流程。

        观测（FAIL-OPEN，只读旁路）：回退时写一条 ``atr_fallback`` 审计事件并做
        **负缓存**——降级结果同样缓存 TTL，避免 OKX 故障期间每 tick 重试并刷审计，
        同时让 exporter 能按 ``reason`` 归因「看似启用实则一直 0.02」的静默降级。
        """
        # 1) 内存缓存命中（含负缓存：降级值同样缓存，TTL 内不重试）
        cached = self._atr_cache.get(inst_id)
        if cached is not None and (now_ts - cached[1]) < _REAL_ATR_CACHE_TTL:
            return cached[0]

        def _fallback(reason: str) -> float:
            self._atr_cache[inst_id] = (_FALLBACK_ATR_PCT, now_ts)
            self._write_audit(
                {
                    "event": "atr_fallback",
                    "inst_id": inst_id,
                    "bar": self._atr_bar(),
                    "reason": reason,
                }
            )
            return _FALLBACK_ATR_PCT

        # 2) 没有 okx_client → 回退
        if self.okx_client is None:
            return _fallback("no_client")
        try:
            resp = self.okx_client.get_kline(
                inst_id=inst_id, bar=self._atr_bar(), limit=_REAL_ATR_KLINE_LIMIT
            )
        except Exception as exc:  # noqa: BLE001 — 网络/超时 fail-open
            return _fallback(f"http_error:{type(exc).__name__}")
        if not resp or not resp.get("ok"):
            return _fallback("kline_not_ok")
        candles = resp.get("candles") or []
        if len(candles) < 15:  # ATR14 SMA 至少需要 15 根
            return _fallback("insufficient_candles")
        # OKX candles 返回顺序：新的在前 → 反转让旧的在前便于逐笔累积
        candles = list(reversed(candles))
        # True Range = max(H-L, |H-prev_C|, |L-prev_C|)
        trs: list[float] = []
        prev_c: float | None = None
        for c in candles:
            high, low, cl = c["h"], c["l"], c["c"]
            if prev_c is None:
                trs.append(high - low)
            else:
                trs.append(max(high - low, abs(high - prev_c), abs(low - prev_c)))
            prev_c = cl
        # ATR14 SMA = 最近 14 个 TR 的均值
        atr14 = sum(trs[-14:]) / 14.0
        latest_close = candles[-1]["c"]
        if latest_close <= 0 or atr14 <= 0:
            return _fallback("degenerate_kline")
        atr_pct = atr14 / latest_close
        # 合理性边界：ATR 占比 > 20% 视为异常（极端行情，回退 0.02 保守值）
        if atr_pct > 0.20:
            return _fallback("out_of_bounds")
        # 写入内存缓存
        self._atr_cache[inst_id] = (atr_pct, now_ts)
        return atr_pct

    # ---------------------------------------------------------- 主入口

    def _ensure_provider(self, modules: Dict[str, Any]) -> Any:
        """惰性构造与引擎共享的 60s 快照 provider（供 params_source 观测）。"""
        if self._provider is None:
            self._provider = modules["SnapshotParamProvider"](
                modules["SnapshotStore"](_RISK_DIR / "artifacts" / "exit_snapshots", self.config),
                ttl_sec=60.0,
            )
        return self._provider

    def run_once(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        moment = now or datetime.now(timezone.utc)
        now_ts = moment.timestamp()

        if not self._enabled():
            return {"ok": True, "skipped": "disabled", "closed": 0}
        if self._killed():
            return {"ok": True, "skipped": "kill_switch", "closed": 0}

        modules = _load_13_exit()
        if not modules:
            self._write_audit({"event": "engine_unavailable", "error": _LOAD_ERROR})
            return {"ok": False, "skipped": "engine_unavailable", "closed": 0}

        engine = self.engine
        if engine is None:
            engine = build_exit_engine(self.config, self._ensure_provider(modules))
        if engine is None:
            self._write_audit({"event": "engine_unavailable", "error": _LOAD_ERROR})
            return {"ok": False, "skipped": "engine_unavailable", "closed": 0}

        positions = self._fetch_positions()
        if positions is None:
            self._write_audit({"event": "position_unavailable"})
            return {"ok": False, "skipped": "position_unavailable", "closed": 0}

        state = _load_state(self.state_path)
        closed = reduced = failed = errors = 0
        decisions = 0

        for row in positions:
            inst_id = str(row.get("inst_id") or row.get("instId") or "")
            pos_side = str(row.get("pos_side") or row.get("posSide") or "").lower()
            qty = abs(float(row.get("pos") or 0))
            if pos_side not in ("long", "short"):
                pos_side = "long" if float(row.get("pos") or 0) > 0 else "short"
            if not inst_id or qty <= 0:
                continue
            key = f"{inst_id}|{pos_side}"
            st = state["positions"].get(key) or {}

            try:
                position = self._build_position(row, st, inst_id, pos_side, now_ts, modules)
            except Exception as exc:  # noqa: BLE001 — 单仓映射失败不影响其它持仓
                errors += 1
                self._write_audit(
                    {
                        "event": "decision_error",
                        "inst_id": inst_id,
                        "pos_side": pos_side,
                        "error": f"build_position:{exc}",
                    }
                )
                continue
            if position is None:
                continue
            try:
                strategy_id = str(self.strategy_resolver(inst_id, pos_side) or "unknown")
            except Exception:  # noqa: BLE001 — 归属失败回安全基线，不阻断 P0/OCO
                strategy_id = "unknown"
            position.metadata["strategy_id"] = strategy_id

            # regime 以「开仓后首次解析到的非 default 值」冻结，避免持仓期间键漂移；
            # 训练按 opened_at 的 regime 打标签，live 冻结后与之语义一致。
            stored_regime = str(st.get("exit_regime") or "")
            if stored_regime and stored_regime != "default":
                regime = stored_regime
            else:
                regime = self._resolve_regime(modules, inst_id)

            try:
                result = _engine_check(engine, position, regime)
            except Exception as exc:  # noqa: BLE001 — 引擎异常 fail-open，不下单
                errors += 1
                self._write_audit(
                    {
                        "event": "decision_error",
                        "inst_id": inst_id,
                        "pos_side": pos_side,
                        "error": str(exc),
                    }
                )
                continue

            decisions += 1
            # 减仓「信号状态位」：同一规则信号连续成立期间只执行一次，
            # 信号消失（本 tick 无 reduce）即解除，可再次触发。
            latches = [str(x) for x in (st.get("reduce_latched") or [])]
            state["positions"][key] = {
                "entry_price": position.entry_price,
                # 持仓轮次身份（交易所 cTime）：均价相同但换了仓也必须重置跟踪状态
                "opened_at": position.metadata.get("_opened_at", 0.0),
                "mfe_pnl_pct": position.mfe_pnl_pct,
                "trailing_armed": position.trailing_armed,
                "trailing_stop_price": position.trailing_stop_price,
                "px_window": list(position.metadata.get("_px_window", [])),
                "atr_pct": position.atr_pct,
                "atr_source": position.metadata.get("atr_source", "default_constant_2pct"),
                "atr_updated_at": position.metadata.get("_atr_updated_at"),
                "window_period": position.metadata.get("window_period", "60s_service_tick"),
                "exit_regime": regime,
                "strategy_id": strategy_id,
                "last_px": position.current_price,
                "last_pnl_pct": position.unrealized_pnl_pct,
                "reduce_latched": latches,
                "updated_at": moment.isoformat(),
            }

            action = _action_value(result)
            params_source = "unknown"
            if self._provider is not None:
                try:
                    params_source = (
                        "snapshot" if self._provider.for_position(position, regime) else "baseline"
                    )
                except Exception:  # noqa: BLE001 — 观测失败不影响决策
                    params_source = "unknown"
            details = getattr(result, "details", None) or {}
            px_window = list(position.metadata.get("_px_window", []))
            record = {
                "event": "decision",
                "inst_id": inst_id,
                "pos_side": pos_side,
                "action": action,
                "priority": _priority_value(result),
                "reason": str(getattr(result, "reason", "") or ""),
                "exit_regime": regime,
                "strategy_id": strategy_id,
                "params_source": params_source,
                "mark_px": position.current_price,
                "pnl_pct": round(position.unrealized_pnl_pct, 6),
                "mfe_pnl_pct": details.get("mfe_pnl_pct", position.mfe_pnl_pct),
                "trailing_armed": position.trailing_armed,
                "trailing_stop_price": details.get(
                    "trailing_stop_price", position.trailing_stop_price
                ),
                "candidate_stop_price": details.get("candidate_stop_price"),
                "peak_price": details.get("peak_price"),
                "atr_pct": position.atr_pct,
                "atr_source": position.metadata.get("atr_source", "default_constant_2pct"),
                "window_period": position.metadata.get("window_period", "60s_service_tick"),
                "window_samples": details.get("window_samples", len(px_window)),
                "net_pnl_after_fee": None,
                "fee_total": None,
                "live": self.live,
                "executed": False,
            }

            signal_id = ""
            if action == "reduce":
                details = getattr(result, "details", None) or {}
                rule_name = str(details.get("rule_name") or _priority_value(result))
                signal_id = f"reduce:{rule_name}"
                record["rule_name"] = rule_name
            else:
                # 非减仓信号 → 状态位解除（下一轮可重新触发）
                latches = []
                state["positions"][key]["reduce_latched"] = []

            if action not in ("close", "reduce"):
                self._write_audit(record)
                continue

            if action == "reduce":
                if signal_id in latches:
                    record["skipped"] = "signal_latched"
                    self._write_audit(record)
                    continue
                frac = float(getattr(result, "reduce_frac", 0.0) or 0.0)
                if not 0.0 < frac < 1.0:
                    record["skipped"] = "invalid_reduce_frac"
                    self._write_audit(record)
                    continue
                exec_sz = qty * frac
            else:
                frac = 0.0
                exec_sz = qty
                last = self._recent_close.get(key)
                if last is not None and (now_ts - last) < self.idempotent_window_s:
                    record["skipped"] = "idempotent"
                    self._write_audit(record)
                    continue

            if (closed + reduced) >= self.max_batch:
                record["skipped"] = "max_batch"
                self._write_audit(record)
                continue
            if not self.live:
                record["skipped"] = "dry_run"
                self._write_audit(record)
                continue

            outcome = self._submit(row, position, result, regime, moment, action, exec_sz, frac)
            record.update(
                executed=bool(outcome["executed"]),
                sz=exec_sz,
                decision_id=outcome.get("decision_id", ""),
                reason_code=outcome.get("reason_code", ""),
                submit_reason=outcome.get("reason", ""),
            )
            if outcome["executed"] and outcome.get("decision_id"):
                try:
                    ledger = getattr(self.gateway, "_ledger", None)
                    fills = ledger.recent_fills(20) if ledger is not None else []
                    matched = [
                        fill
                        for fill in fills
                        if str(fill.get("decision_id") or "") == outcome["decision_id"]
                    ]
                    pnl_values = [
                        float(fill["realized_pnl"])
                        for fill in matched
                        if fill.get("realized_pnl") is not None
                    ]
                    if pnl_values:
                        # realized_pnl 已扣费；fee_total 单列，禁止再次扣减。
                        record["net_pnl_after_fee"] = sum(pnl_values)
                    if matched:
                        record["fee_total"] = sum(
                            abs(float(fill.get("fee") or 0.0)) for fill in matched
                        )
                except Exception:  # noqa: BLE001 — 审计增强不得影响真实平仓
                    pass
            # 数量对齐后不足一手：不是执行故障，也不应每 tick 推 P1 告警
            _below_lot = (
                not outcome["executed"] and outcome.get("reason_code") == "SZ_BELOW_LOT_SIZE"
            )
            if _below_lot:
                record["skipped"] = "below_lot_size"
            self._write_audit(record)
            if outcome["executed"]:
                if action == "close":
                    closed += 1
                    self._recent_close[key] = now_ts
                else:
                    reduced += 1
                    latches = latches + [signal_id]
                    state["positions"][key]["reduce_latched"] = latches
            elif _below_lot:
                pass  # 已在审计留痕，无需告警
            else:
                failed += 1
                self._alert(
                    "P1",
                    f"13 离场执行失败: {inst_id} {pos_side} {action}",
                    {
                        "inst_id": inst_id,
                        "pos_side": pos_side,
                        "action": action,
                        "reason": outcome.get("reason"),
                        "reason_code": outcome.get("reason_code"),
                    },
                )

        _save_state(self.state_path, state)
        summary = {
            "ok": True,
            "ts": moment.isoformat(),
            "positions": len(positions),
            "decisions": decisions,
            "closed": closed,
            "reduced": reduced,
            "failed": failed,
            "errors": errors,
            "live": self.live,
            # 观测：真实 ATR 开关状态（供 exporter 判定「开关 on 但持续降级」）
            "real_atr_enabled": self._use_real_atr(),
        }
        self._write_audit({"kind": "summary", "event": "summary", **summary})
        return summary

    # ---------------------------------------------------------- 内部

    def _resolve_regime(self, modules: Dict[str, Any], inst_id: str) -> str:
        """解析离场 regime：先按完整 inst_id，未命中再按基础币种（缓存键为 BTC/ETH）。

        ``resolve_exit_regime`` 未命中时返回 ``source="default"``；据此区分「miss」
        与「确实 default」，永不抛错。
        """
        resolve = modules.get("resolve_exit_regime")
        if not resolve:
            return "default"
        base = _base_symbol(inst_id)
        keys = (inst_id, base) if base and base != inst_id else (inst_id,)
        for key in keys:
            try:
                sig = resolve(key)
            except Exception:  # noqa: BLE001
                continue
            if str(getattr(sig, "source", "default")) != "default":
                return str(getattr(sig, "exit_regime", "default"))
        return "default"

    def _fetch_positions(self) -> Optional[list[Dict[str, Any]]]:
        try:
            if self.position_source is not None:
                resp = self.position_source()
            elif self.okx_client is not None:
                resp = self.okx_client.get_positions()
            else:
                return None
        except Exception:  # noqa: BLE001 — 持仓不可用 → 本轮跳过（OCO 兜底）
            return None
        if not isinstance(resp, dict):
            return None
        if not resp.get("ok", True):
            return None
        rows = resp.get("positions")
        if rows is None:
            rows = resp.get("data") or []
        return [row for row in rows if isinstance(row, dict)]

    def _build_position(
        self,
        row: Dict[str, Any],
        st: Dict[str, Any],
        inst_id: str,
        pos_side: str,
        now_ts: float,
        modules: Dict[str, Any],
    ) -> Any:
        entry = float(row.get("avg_px") or row.get("avgPx") or 0) or float(
            st.get("entry_price") or 0
        )
        mark = float(row.get("mark_px") or row.get("markPx") or 0) or entry
        if entry <= 0 or mark <= 0:
            return None
        # 同 symbol 平后重开（均价变化）→ 旧 mfe/trailing/window 全部作废，
        # 否则会带着上一笔的峰值/跟踪价立刻触发离场。
        st_entry = float(st.get("entry_price") or 0)
        if st_entry > 0 and abs(entry - st_entry) / st_entry > 0.001:
            st = {}
        sign = 1 if pos_side == "long" else -1
        # 价格口径收益率（不含杠杆）；13 pnl_eff = 价格变动% × leverage
        pnl_pct = (mark - entry) / entry * sign
        try:
            leverage = float(row.get("lever") or row.get("leverRate") or 1) or 1.0
        except (TypeError, ValueError):
            leverage = 1.0
        try:
            ctime_ms = float(row.get("cTime") or row.get("cTimeMs") or 0)
        except (TypeError, ValueError):
            ctime_ms = 0.0
        age = max(0.0, now_ts - ctime_ms / 1000.0) if ctime_ms > 0 else 0.0

        # 均价几乎相同（如 ARB 0.11→0.11 反复开）时上面的均价漂移检测会漏判，
        # 上一轮 trailing_armed/trailing_stop_price 残留会让新仓一开就"已武装"，
        # 价格微动即触发跟踪止损（2026-12-18 ARB 两次 2.8min 内平仓的根因）。
        # 用交易所持仓开仓时间 cTime 作为「持仓轮次」身份，轮次变化即作废跟踪状态。
        # 老状态文件没有 opened_at（升级前写入）→ 一律视为陈旧：宁可丢掉一次
        # mfe 重建，也不能让上一轮的 trailing_stop_price（可能等于入场价）继续生效。
        st_opened = float(st.get("opened_at") or 0)
        if ctime_ms > 0 and (st_opened <= 0 or abs(ctime_ms - st_opened) > 1000):
            st = {}

        # 真实 ATR 注入（开关 on 才启用，FAIL-OPEN 回退常量 0.02）
        atr_source = "default_constant_2pct"
        atr_updated_at: Optional[float] = None
        if self._use_real_atr():
            # state 里有新鲜 ATR（10min 内）→ 直接复用，省一次 HTTP
            st_atr_updated = float(st.get("atr_updated_at") or 0)
            st_atr = st.get("atr_pct")
            if (
                st_atr is not None
                and st_atr_updated > 0
                and (now_ts - st_atr_updated) < _REAL_ATR_CACHE_TTL
            ):
                atr_pct = float(st_atr)
                atr_source = str(st.get("atr_source") or self._atr_source_label())
                atr_updated_at = st_atr_updated
            else:
                # state / 内存缓存都过期 → 清内存缓存强制重拉
                self._atr_cache.pop(inst_id, None)
                atr_pct = self._compute_atr_pct(inst_id, now_ts)
                atr_updated_at = now_ts
                # FAIL-OPEN 回退时，source 也改回默认（语义一致）
                atr_source = (
                    "default_constant_2pct"
                    if atr_pct == _FALLBACK_ATR_PCT
                    else self._atr_source_label()
                )
        else:
            atr_pct = float(st.get("atr_pct", _FALLBACK_ATR_PCT))

        Direction = modules["Direction"]
        return modules["PositionState"](
            coin=inst_id,
            side=Direction.LONG if sign == 1 else Direction.SHORT,
            entry_price=entry,
            current_price=mark,
            position_size=abs(float(row.get("pos") or 0)),
            position_age_sec=age,
            unrealized_pnl_pct=pnl_pct,
            leverage=leverage,
            atr_pct=atr_pct,
            mfe_pnl_pct=float(st.get("mfe_pnl_pct", 0.0)),
            trailing_armed=bool(st.get("trailing_armed", False)),
            trailing_stop_price=float(st.get("trailing_stop_price", 0.0)),
            liq_price=float(row.get("liq_px") or row.get("liqPx") or 0),
            metadata={
                "_px_window": list(st.get("px_window", [])),
                "atr_source": atr_source,
                "window_period": str(st.get("window_period") or "60s_service_tick"),
                # 新鲜度时间戳（_build_position 返回值无 state 直接写回，
                # 持久化在 run_once 的 state["positions"][key] 里）
                "_atr_updated_at": atr_updated_at,
                # 持仓轮次身份：下一 tick 用它与交易所 cTime 比对，变化即重置
                "_opened_at": ctime_ms,
            },
        )

    def _submit(
        self,
        row: Dict[str, Any],
        position: Any,
        result: Any,
        regime: str,
        moment: datetime,
        action: str,
        exec_sz: float,
        reduce_frac: float,
    ) -> Dict[str, Any]:
        inst_id = str(row.get("inst_id") or row.get("instId") or "")
        pos_side = str(row.get("pos_side") or row.get("posSide") or "").lower()
        qty = abs(float(row.get("pos") or 0))
        payload = {
            "reduce_only": True,
            "exit_regime": regime,
            "priority": _priority_value(result),
            "exit_reason": str(getattr(result, "reason", "") or ""),
            "position_before": {
                "qty": qty,
                "avg_entry": position.entry_price,
                "mark_px": position.current_price,
            },
        }
        if action == "reduce":
            payload["reduce_frac"] = reduce_frac
        intent = {
            "signal_id": f"{SOURCE_TAG}|{inst_id}|{moment.strftime('%Y%m%dT%H%M%S')}",
            "decision_id": f"13exit|{inst_id}|{pos_side}|{int(moment.timestamp())}",
            "source": SOURCE_TAG,
            "symbol": inst_id,
            "direction": pos_side,
            "confidence": 1.0,
            "action": action,
            "sz": exec_sz,
            "pos_side": pos_side,
            "ts": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "reason": f"13离场:{_priority_value(result)}:{getattr(result, 'reason', '')}",
            "payload": payload,
        }
        try:
            outcome = self.gateway.submit(intent)
        except Exception as exc:  # noqa: BLE001 — 提交异常按失败处理，OCO 兜底
            return {"executed": False, "reason": f"submit_exc:{exc}", "reason_code": "SUBMIT_EXC"}
        return {
            "executed": bool(getattr(outcome, "executed", False)),
            "reason": str(getattr(outcome, "reason", "") or ""),
            "reason_code": str(getattr(outcome, "reason_code", "") or ""),
            "decision_id": intent["decision_id"],
        }

    def _write_audit(self, record: Dict[str, Any]) -> None:
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"ts": _now_iso(), "source": SOURCE_TAG, **record}
            with self.audit_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            pass  # 留痕失败不阻断主流程（FAIL-OPEN）

    def _alert(self, level: str, message: str, details: Dict[str, Any]) -> None:
        if self.alert_fn is None:
            return
        try:
            self.alert_fn(level, message, details)
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- CLI


def _build_runtime() -> tuple[Any, Any]:
    """构造真实执行栈（凭证必需）；凭证缺失直接抛错，避免"假平仓"。"""
    from executors.credentials import load_okx_config  # noqa: PLC0415
    from executors.okx_client import OKXSimulatedClient  # noqa: PLC0415
    from position_ledger import PositionLedger  # noqa: PLC0415
    from trade_execution_gateway import TradeExecutionGateway  # noqa: PLC0415

    cfg = load_okx_config()
    if not cfg or not cfg.get("api_key"):
        raise RuntimeError("缺少 OKX 凭证（22 credentials.load_okx_config 为空）")
    raw = OKXSimulatedClient(cfg)
    ledger = PositionLedger()
    gateway = TradeExecutionGateway(okx_client=raw, ledger=ledger)
    return gateway, raw


def main(argv: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser(description="13 域离场权威（22 域持仓管理）")
    parser.add_argument("--once", action="store_true", help="执行一轮后退出")
    parser.add_argument("--loop", action="store_true", help="按 interval 循环执行")
    parser.add_argument("--interval", type=int, default=60, help="循环间隔秒（默认 60）")
    parser.add_argument("--live", action="store_true", help="真正提交平仓；默认只决策留痕")
    parser.add_argument("--config", help="离场配置 JSON 路径（默认内置基线）")
    args = parser.parse_args(argv)

    config = DEFAULT_EXIT_CONFIG
    if args.config:
        config = json.loads(Path(args.config).read_text(encoding="utf-8"))

    if args.live:
        gateway, okx = _build_runtime()
        authority = ExitAuthority(gateway, okx, config=config, live=True)
    else:
        # 演练：只读持仓并打印决策，不触碰网关
        from executors.credentials import load_okx_config  # noqa: PLC0415
        from executors.okx_client import OKXSimulatedClient  # noqa: PLC0415

        cfg = load_okx_config()
        okx = OKXSimulatedClient(cfg) if cfg else None
        authority = ExitAuthority(None, okx, config=config, live=False)

    def _tick() -> Dict[str, Any]:
        summary = authority.run_once()
        print(json.dumps(summary, ensure_ascii=False))
        return summary

    if args.loop:
        while True:
            _tick()
            time.sleep(max(1, args.interval))
    _tick()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
