"""23 独立开仓 runner。

目标：23 的开仓链路不再依赖 11 主循环。
- 行情源：18-数据获取中心（data_center.compat.market_compat，ccxt 公共行情）
- 复盘/装配：23 DataPipelineAdapter（data_center.db 衍生数据 + 18 行情）
- 决策：23 KlineEventHandler → EvolutionPipeline → EvolutionEntryLoop
- 闸门数据：22 PositionLedger（LedgerGuards：持仓/冷静期/子池）
- 执行：22 TradeExecutionGateway（13 校验 + 审计 + 自动落账）

本模块不 import 任何 11 模块。
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

_HERE = Path(__file__).resolve().parents[2]  # 23-四层闭环自进化交易架构
_REPO = _HERE.parent
for _p in (
    _REPO / "22-执行引擎中心",
    _REPO / "22-执行引擎中心" / "executors",
    _HERE,
    _REPO / "18-数据获取中心",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from dreambuddy_evolution.adapters.data_pipeline import DataPipelineAdapter  # noqa: E402
from dreambuddy_evolution.adapters.macro_constraint_adapter import (  # noqa: E402
    load_macro_constraint,
)
from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler  # noqa: E402
from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline  # noqa: E402
from dreambuddy_evolution.execution.chain_events import emit_stage, new_trace_id  # noqa: E402
from dreambuddy_evolution.execution.entry_loop import EvolutionEntryLoop  # noqa: E402
from dreambuddy_evolution.execution.ledger_guards import LedgerGuards  # noqa: E402
from dreambuddy_evolution.scripts.symbol_pool import (  # noqa: E402
    SNAPSHOT_ANCHORS,
    DynamicSymbolProvider,
)

logger = logging.getLogger("entry23")

DATA_CENTER_DB = _REPO / "18-数据获取中心" / "data_center.db"
GENE_DATA_ROOT = _HERE / "dreambuddy_evolution" / "gene_data"
DEFAULT_SYMBOLS = SNAPSHOT_ANCHORS
DEFAULT_EXEC_TAGS = ("23-evolution", "evolution", "event_arbitrage")

# D-2: 巡检统计 — light_* 是轻仓开仓，应计入 opened 而非 waited
_OPENED_ACTIONS = {"long", "short", "light_long", "light_short"}


def _action_is_opened(action: str) -> bool:
    """判断决策动作是否产生开仓信号（含 light 轻仓），用于巡检统计分类."""
    return str(action or "").strip().lower() in _OPENED_ACTIONS


def _resolved_leverage(tier: str, confidence: float) -> int:
    """23 定容用的杠杆：统一走 22 域 leverage_tier.resolve_leverage（单一事实源）。

    异常/配置缺失回 3x（FAIL-OPEN，与 entry_loop 配置默认一致）。
    """
    from leverage_tier import resolve_leverage

    return int(resolve_leverage(tier, confidence))


def _coarse_asset_class(symbol_or_inst: str) -> str:
    """标的 → 40 粗资产类别（crypto_usdt/us_stock/precious_metal）。

    未知标的回退 crypto_usdt（与 entry_loop 默认一致，FAIL-OPEN）。
    入参可为币种（XAU）或 OKX inst_id（XAU-USDT-SWAP）。
    """
    from dreambuddy_evolution.engines.asset_class_mapper import get_coarse_class

    coin = str(symbol_or_inst or "").upper().split("-")[0]
    return get_coarse_class(coin) or "crypto_usdt"


# 23 域 source 前缀（与 22 域 position_ledger.domain_of 映射一致）
_23_SOURCE_PREFIXES = ("23-evolution", "evolution", "bcrm", "strategy", "event_arbitrage")


def _is_23_position(row: dict) -> bool:
    """仅统计 23 域自身仓位，排除 50-nn 等其他域的持仓。"""
    src = str(row.get("source") or "").strip().lower()
    return any(src == p or src.startswith(p) for p in _23_SOURCE_PREFIXES)


def _used_notional_by_class(positions: Optional[list[dict]]) -> Dict[str, float]:
    """按资产类别累计已用名义，供 40 配额 gate 的 used_notional_fn 消费。

    口径与 22 账本一致：qty（张）× avg_entry × ct_val（合约面值）。
    22 账本无挂单读接口，故只计持仓；缺字段/非正数仓位跳过。
    仅统计 23 域自身仓位（domain 隔离）。
    """
    used: Dict[str, float] = {}
    for row in positions or []:
        if not _is_23_position(row):
            continue
        try:
            qty = float(row.get("qty") or 0.0)
            px = float(row.get("avg_entry") or 0.0)
        except (TypeError, ValueError):
            continue
        if qty <= 0 or px <= 0:
            continue
        notional = qty * px * float(row.get("ct_val") or 1.0)
        cls = _coarse_asset_class(str(row.get("inst_id") or ""))
        used[cls] = used.get(cls, 0.0) + notional
    return used


def _positions_snapshot(positions: Optional[list[dict]]) -> Dict[str, Any]:
    """富持仓快照（40 弹性约束消费）：by_class / by_symbol / by_direction / gross。

    - by_symbol 键取 inst_id 币种部分（与 entry_loop symbol 归一化后对齐）。
    - by_direction 依赖 row.pos_side（long/short）；缺失则不计入（concentration 钳位 FAIL-OPEN）。
    - gross = 多空名义绝对值之和（总敞口）。
    口径与 _used_notional_by_class 一致：qty × avg_entry × ct_val。
    仅统计 23 域自身仓位（domain 隔离）。
    """
    snap: Dict[str, Any] = {
        "by_class": {},
        "by_symbol": {},
        "by_direction": {"long": 0.0, "short": 0.0},
        "gross": 0.0,
    }
    for row in positions or []:
        if not _is_23_position(row):
            continue
        try:
            qty = float(row.get("qty") or 0.0)
            px = float(row.get("avg_entry") or 0.0)
        except (TypeError, ValueError):
            continue
        if qty <= 0 or px <= 0:
            continue
        notional = qty * px * float(row.get("ct_val") or 1.0)
        inst_id = str(row.get("inst_id") or "")
        cls = _coarse_asset_class(inst_id)
        sym = inst_id.split("-")[0] if inst_id else ""
        snap["by_class"][cls] = snap["by_class"].get(cls, 0.0) + notional
        if sym:
            snap["by_symbol"][sym] = snap["by_symbol"].get(sym, 0.0) + notional
        side = str(row.get("pos_side") or "").lower()
        if side in ("long", "short"):
            snap["by_direction"][side] += notional
        snap["gross"] += notional
    return snap


_STOP = False


def _on_signal(signum, _frame) -> None:
    global _STOP
    _STOP = True
    logger.info("收到信号 %s，准备退出", signum)


# ── 18 行情源 ─────────────────────────────────────────────────────────
class DataCenterMarketClient:
    """把 18 的统一行情接口包装成 23 适配器需要的 OKX 客户端形状。

    `OKXMarketAdapter` 只消费 `get_kline` / `get_ticker`；其余方法缺失时由
    适配器内部 FAIL-OPEN 降级，因此这里只实现行情只读部分。
    """

    def __init__(
        self,
        bar: str = "1H",
        candles_fn: Optional[Callable[..., List[dict]]] = None,
        ticker_fn: Optional[Callable[..., Optional[dict]]] = None,
        positions_fn: Optional[Callable[[], List[dict]]] = None,
        raw_client: Any = None,
    ) -> None:
        self._bar = bar
        self._candles_fn = candles_fn
        self._ticker_fn = ticker_fn
        self._positions_fn = positions_fn
        # 22 OKX 客户端透传：供订单簿公开 REST（auth=False）等直连数据使用
        self._raw = raw_client

    def _get(self, path: str, params: Optional[dict] = None, auth: bool = True) -> Dict[str, Any]:
        """透传 22 OKX 客户端 REST。仅用于公开端点（订单簿/多空比）。"""
        if self._raw is None:
            raise RuntimeError("no raw okx client")
        return self._raw._get(path, params, auth=auth)

    @staticmethod
    def to_ccxt_symbol(inst_id: str) -> str:
        _coin = str(inst_id or "").upper().replace("-USDT-SWAP", "").split("-")[0]
        return f"{_coin}/USDT:USDT"

    def _fetch_candles(self, symbol: str, bar: str, limit: int) -> List[dict]:
        if self._candles_fn is not None:
            return self._candles_fn(symbol, bar=bar, limit=limit)
        from data_center.compat.market_compat import fetch_candles

        return fetch_candles(symbol, bar, limit)

    def _fetch_ticker(self, symbol: str) -> Optional[dict]:
        if self._ticker_fn is not None:
            return self._ticker_fn(symbol)
        from data_center.compat.market_compat import fetch_ticker

        return fetch_ticker(symbol)

    def get_kline(self, inst_id: str, bar: str | None = None, limit: int = 200) -> Dict[str, Any]:
        _sym = self.to_ccxt_symbol(inst_id)
        try:
            candles = self._fetch_candles(_sym, bar or self._bar, int(limit))
        except Exception as exc:  # noqa: BLE001 — 行情失败由适配器 FAIL-OPEN
            logger.warning("%s 18 行情获取失败: %s", inst_id, exc)
            return {"ok": False, "error": str(exc)}
        if not candles:
            return {"ok": False, "error": "data_center_empty"}
        # 18 返回升序（旧→新）；OKXMarketAdapter 约定降序（新→旧）
        return {"ok": True, "candles": list(reversed(candles))}

    def get_ticker(self, inst_id: str) -> Dict[str, Any]:
        _sym = self.to_ccxt_symbol(inst_id)
        try:
            data = self._fetch_ticker(_sym) or {}
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s 18 ticker 获取失败: %s", inst_id, exc)
            return {"ok": False, "error": str(exc)}
        _last = float(data.get("last") or 0.0)
        if _last <= 0:
            return {"ok": False, "error": "no_last"}
        # 公共行情无盘口，用最新价填充 bid/ask（价差=0，不影响下单）
        return {
            "ok": True,
            "last": _last,
            "bid": _last,
            "ask": _last,
            "market_event_time": data.get("timestamp") or data.get("ts"),
        }

    def get_positions(self, inst_id: str | None = None) -> Dict[str, Any]:
        """账户多空占比（22 账本口径），供 okx_market 的持仓维度消费。

        `OKXMarketAdapter._fetch_positions` 只接受 `{long, short}` 比例字典；
        按名义价值统计账户全部持仓，与 11 原口径（账户级、非全市场）一致。
        """
        if self._positions_fn is None:
            return {"ok": False, "error": "no_positions_source"}
        try:
            rows = self._positions_fn() or []
        except Exception as exc:  # noqa: BLE001 — 持仓维度 FAIL-OPEN
            logger.warning("22 账本持仓查询失败: %s", exc)
            return {"ok": False, "error": str(exc)}
        _long = _short = 0.0
        for _r in rows:
            _qty = float(_r.get("qty") or 0.0)
            _px = float(_r.get("avg_entry") or 0.0)
            if _qty <= 0:
                continue
            # 22 账本 qty 为张数：乘合约面值 ct_val 才得到真实名义
            _notional = _qty * _px * float(_r.get("ct_val") or 1.0)
            if str(_r.get("pos_side") or "long").lower() == "short":
                _short += _notional
            else:
                _long += _notional
        _total = _long + _short
        if _total <= 0:
            return {"ok": False, "error": "empty_positions"}
        return {"ok": True, "positions": {"long": _long / _total, "short": _short / _total}}


# ── 22 账户/合约辅助 ──────────────────────────────────────────────────
def _equity(okx: Any) -> float:
    try:
        _bal = okx.get_balance() or {}
        for _k in ("total_eq", "adj_eq", "iso_eq"):
            _v = float(_bal.get(_k) or 0.0)
            if _v > 0:
                return _v
    except Exception as exc:  # noqa: BLE001
        logger.warning("权益查询失败(用 100 兜底): %s", exc)
    return 100.0


def _min_sz(okx: Any, inst_id: str) -> float:
    fn = getattr(okx, "get_instrument", None)
    if not callable(fn):
        return 0.0
    try:
        info = fn(inst_id) or {}
        if info.get("ok"):
            return float(info.get("min_sz") or info.get("lot_sz") or 0.0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("%s 最小下单量查询失败: %s", inst_id, exc)
    return 0.0


# ── 主流程 ────────────────────────────────────────────────────────────
class EntryRunner:
    """KlineEventHandler → EvolutionEntryLoop → 22 网关。"""

    def __init__(
        self,
        adapter: Any,
        handler: Any,
        loop: EvolutionEntryLoop,
        symbols: List[str],
        bar: str = "1H",
        symbol_provider: Any = None,
        has_position_fn: Any = None,
    ) -> None:
        self._adapter = adapter
        self._handler = handler
        self._loop = loop
        self._symbols = [s.strip().upper() for s in symbols if s and s.strip()]
        self._bar = bar
        self._symbol_provider = symbol_provider
        # P2 信号生成端持仓去重：注入 has_position(inst_id)->bool（复用 22 LedgerGuards）
        self._has_position_fn = has_position_fn
        self._pool_source = "fixed"
        self._klines: Dict[str, Dict[str, Any]] = {}
        if getattr(handler, "_build_position_callback", None) is None:
            if hasattr(handler, "set_build_position_callback"):
                handler.set_build_position_callback(self.on_signal)
            else:
                handler._build_position_callback = self.on_signal

    def on_signal(
        self,
        symbol: str,
        action: str,
        u_open: float,
        d_star: str,
        confidence: float,
        tier: str = "standard",
        source_tag: Optional[str] = None,
        cbr_sim: float = 0.5,
        signal: Optional[dict] = None,
    ) -> Dict[str, Any]:
        """建仓回调：把 23 决策交给 23 自己的闸门/定容/22 下单。"""
        _coin = str(symbol or "").upper().replace("-USDT-SWAP", "")
        _kline = self._klines.get(_coin) or {}
        return self._loop.run(
            symbol=_coin,
            action=action,
            u_open=u_open,
            d_star=d_star,
            confidence=confidence,
            tier=tier,
            source_tag=source_tag,
            cbr_sim=cbr_sim,
            signal=signal,
            kline=_kline,
        )

    def assemble(self, coin: str) -> Dict[str, Any]:
        _inst = f"{coin}-USDT-SWAP"
        kline_data = self._adapter.assemble(symbol=coin, inst_id=_inst)
        if not isinstance(kline_data, dict):
            kline_data = {}
        kline_data["symbol"] = coin
        # 趋势确认需要知道主链 K 线周期（1H 序列不得当作日线用）
        kline_data["bar"] = self._bar
        return kline_data

    def _refresh_symbols(self) -> None:
        """每轮刷新币池；provider 异常/空结果保留上一轮池（FAIL-OPEN）。"""
        if self._symbol_provider is None:
            self._pool_source = "fixed"
            return
        try:
            _pool = self._symbol_provider.get() or []
        except Exception as exc:  # noqa: BLE001 — 刷新失败不影响本轮巡检
            logger.warning("币池刷新失败(FAIL-OPEN)，沿用上一轮: %s", exc)
            return
        if not _pool:
            logger.warning("币池刷新为空(FAIL-OPEN)，沿用上一轮")
            return
        self._symbols = [str(s).upper() for s in _pool if str(s).strip()]
        self._pool_source = str(getattr(self._symbol_provider, "last_source", "dynamic"))

    def set_symbol_provider(self, provider: Any) -> None:
        """注入动态币池提供器（main() 在 dynamic 模式下调用）。"""
        self._symbol_provider = provider

    def run_once(self) -> Dict[str, Any]:
        self._refresh_symbols()
        _opened = _blocked = _waited = _failed = 0
        for _coin in self._symbols:
            try:
                kline_data = self.assemble(_coin)
                _close = kline_data.get("close")
                _trace_id = new_trace_id(_coin)
                kline_data["trace_id"] = _trace_id
                # P2 信号生成端持仓去重：已有持仓的币种不再生成开仓信号（FAIL-OPEN）
                _pre_held = False
                if self._has_position_fn is not None:
                    try:
                        _pre_held = bool(self._has_position_fn(f"{_coin}-USDT-SWAP"))
                    except Exception as _hp_e:  # noqa: BLE001 — 持仓查询失败不阻塞
                        logger.debug("[FO] has_position 查询失败 %s: %s", _coin, _hp_e)
                        _pre_held = False
                _bars_ok = _close is not None and len(_close) >= 20
                emit_stage(
                    "N0",
                    "entry_runner.assemble",
                    _coin,
                    "pass" if (_bars_ok and not _pre_held) else "skip",
                    trace_id=_trace_id,
                    data={
                        "kline_bars": int(len(_close)) if _close is not None else 0,
                        "funding_rate": kline_data.get("funding_rate"),
                        "open_interest": kline_data.get("open_interest"),
                        "long_short_ratio": kline_data.get("long_short_ratio"),
                        "orderbook_ready": (
                            kline_data.get("bids_depth") is not None
                            and kline_data.get("asks_depth") is not None
                        ),
                        "held_position": _pre_held,
                    },
                )
                if _close is None or len(_close) < 20:
                    logger.warning("%s 行情不足（close 缺失或 <20 根），跳过", _coin)
                    _failed += 1
                    continue
                if _pre_held:
                    # 已持仓 → 信号生成端短路，避免下游重复信号与 gate 算力浪费
                    _waited += 1
                    logger.info("%s 已有持仓，信号生成端跳过（避免重复同向信号）", _coin)
                    continue
                self._klines[_coin] = kline_data
                result = self._handler.on_kline_close(kline_data, alpha=0.1, beta=0.2, gamma=0.2)
            except Exception as exc:  # noqa: BLE001 — 单币失败不影响其他币
                logger.exception("%s 开仓巡检异常(FAIL-OPEN): %s", _coin, exc)
                _failed += 1
                continue

            _action = str((result or {}).get("action") or "WAIT")
            if _action_is_opened(_action):
                _opened += 1
            else:
                _waited += 1
            logger.info(
                "%s action=%s d_star=%s ri=%.3f tier=%s auto_execute=%s",
                _coin,
                _action,
                (result or {}).get("d_star"),
                float((result or {}).get("ri") or 0.0),
                (result or {}).get("tier"),
                (result or {}).get("auto_execute"),
            )
        logger.info(
            "巡检完成 symbols=%s signal=%s wait=%s failed=%s",
            len(self._symbols),
            _opened,
            _waited,
            _failed,
        )
        return {
            "symbols": len(self._symbols),
            "pool_source": self._pool_source,
            "signal": _opened,
            "wait": _waited,
            "failed": _failed,
            "blocked": _blocked,
        }


def _log_fn(msg: str, level: str = "INFO") -> None:
    """把 entry loop 的闸门/定容日志接入 entry23 日志（默认 lambda 会丢弃）。"""
    logger.log(getattr(logging, str(level).upper(), logging.INFO), msg)


def _authority(dry_run: bool, tags: tuple[str, ...]) -> Callable[[str], bool]:
    """执行权闸门：dry-run / 全局开关 off 一律拦截；live 仅放行白名单标签。"""
    _allow = {t.lower() for t in tags}

    def _fn(tag: str) -> bool:
        _enabled = str(os.getenv("EVOLUTION_ENTRY23_ENABLED", "on")).strip().lower()
        return (
            (not dry_run)
            and _enabled not in ("0", "off", "false", "no")
            and str(tag or "").lower() in _allow
        )

    return _fn


def _default_exploration_db() -> Path:
    return Path(
        os.getenv(
            "EVOLUTION_EXPLORATION_DB",
            str(_HERE / "runtime" / "exploration_decisions.sqlite3"),
        )
    )


def _default_ftc_state_db() -> Path:
    return Path(
        os.getenv(
            "EVOLUTION_FTC_STATE_DB",
            str(_default_exploration_db().with_name("ftc_state.sqlite3")),
        )
    )


def _build_ftc_feedback(*, dry_run: bool = False):
    if dry_run:
        return None
    try:
        from dreambuddy_evolution.execution.ftc_feedback import FTCFeedbackStore

        default_path = _default_exploration_db().with_name("ftc_feedback.sqlite3")
        return FTCFeedbackStore(os.getenv("EVOLUTION_FTC_FEEDBACK_DB", str(default_path)))
    except Exception as exc:  # noqa: BLE001
        logger.warning("FTC 反馈状态不可用，主链继续: %s", exc)
        return None


def _build_exploration_store(*, dry_run: bool = False):
    """决策状态独立于 22 账本；baseline 未显式登记时保持 unknown。"""
    if dry_run:
        return None
    try:
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        store = ExplorationDecisionStore(_default_exploration_db())
        raw_baseline = os.getenv("EVOLUTION_EXPLORATION_CASE_BASELINE", "").strip()
        if raw_baseline:
            baseline = int(raw_baseline)
            if baseline < 0:
                raise ValueError("baseline must be >= 0")
            store.mark_case_count_ready(baseline, source="explicit_online_attributed_baseline")
        return store
    except Exception as exc:  # noqa: BLE001 — 学习状态故障不阻断开仓
        logger.warning("探索决策状态不可用，按 unknown 降级: %s", exc)
        return None


def _execution_notional_fn(gateway: Any, *, ct_val_fn: Callable[[str], float] | None = None):
    """从 22 已落账开仓批次求实际名义；缺失时返回 None，不用目标金额冒充。"""

    def _notional(execution_decision_id: str) -> float | None:
        ledger = getattr(gateway, "_ledger", None)
        if ledger is None:
            get_ledger = getattr(gateway, "_get_ledger", None)
            ledger = get_ledger() if callable(get_ledger) else None
        list_lots = getattr(ledger, "list_lots", None)
        if not callable(list_lots):
            return None
        lots = list_lots(only_open=False) or []
        matched = [
            lot for lot in lots if str(lot.get("decision_id") or "") == str(execution_decision_id)
        ]
        if not matched:
            return None
        if ct_val_fn is None:
            from position_ledger import ct_val

            contract_value = ct_val
        else:
            contract_value = ct_val_fn
        total = 0.0
        for lot in matched:
            qty = float(lot.get("qty") or 0.0)
            px = float(lot.get("px") or 0.0)
            if qty <= 0 or px <= 0:
                return None
            total += qty * px * float(contract_value(str(lot.get("inst_id") or "")))
        return total if total > 0 else None

    return _notional


def _bind_exploration_execution(store, *, notional_fn=None):
    """成交后绑定 upstream↔execution；失败只影响学习归因，不影响持仓。"""
    if store is None:
        return None

    def _on_opened(ctx, result):
        signal = ctx.get("signal") or {}
        payload = signal.get("payload") or {}
        upstream = str(payload.get("upstream_decision_id") or signal.get("decision_id") or "")
        execution = str(result.get("decision_id") or "")
        if not upstream or not execution:
            return
        store.bind_execution(upstream, execution)
        if notional_fn is None or not hasattr(store, "execution_ids"):
            return
        total = 0.0
        for execution_id in store.execution_ids(upstream):
            notional = notional_fn(execution_id)
            if notional is None or float(notional) <= 0:
                return
            total += float(notional)
        if total > 0:
            # 每次按全部 execution 的 22 实际批次重算并覆盖，重试不重复累加。
            store.record_execution_notional(upstream, total)

    return _on_opened


def build_runtime(dry_run: bool, symbols: List[str], bar: str = "1H"):
    """构造 18 行情 + 23 管线 + 22 执行栈。"""
    from credentials import load_okx_config  # 22/executors/credentials.py
    from executors.okx_client import OKXSimulatedClient
    from trade_execution_gateway import TradeExecutionGateway

    cfg = load_okx_config()
    if not cfg or not cfg.get("api_key"):
        raise RuntimeError("缺少 OKX 凭证（22 credentials.load_okx_config 为空）")

    raw = OKXSimulatedClient(cfg)
    gateway = TradeExecutionGateway(okx_client=raw, shadow_only=bool(dry_run))
    guards = LedgerGuards(gateway)
    market = DataCenterMarketClient(
        bar=bar, positions_fn=gateway.list_effective_positions, raw_client=raw
    )
    adapter = DataPipelineAdapter(
        okx_client=market,
        trader=None,
        data_center_db=str(DATA_CENTER_DB),
        gene_data_root=str(GENE_DATA_ROOT),
        ftc_state_path=None if dry_run else str(_default_ftc_state_db()),
    )

    tags = tuple(
        t.strip().lower()
        for t in str(os.getenv("EVOLUTION_EXEC_TAGS", ",".join(DEFAULT_EXEC_TAGS))).split(",")
        if t.strip()
    )

    pipeline = EvolutionPipeline()

    _ftc_track_sizing_enabled = str(
        os.getenv("EVOLUTION_FTC_TRACK_SIZING_ENABLED", "0")
    ).strip().lower() in {"1", "true", "yes", "on"}
    loop = EvolutionEntryLoop(
        gateway=gateway,
        log_fn=_log_fn,
        authority_fn=_authority(dry_run, tags),
        has_position_fn=guards.has_position,
        cooldown_fn=guards.cooldown,
        subpool_fn=guards.subpool,
        config={"ftc_track_sizing_enabled": _ftc_track_sizing_enabled},
        track_mult_fn=lambda kd: adapter.get_ftc_track_multiplier(
            (kd or {}).get("top_ftc_track", "exploit")
        ),
        equity_fn=lambda: _equity(raw),
        min_sz_fn=lambda inst_id: _min_sz(raw, inst_id),
        price_fn=lambda inst_id: float(market.get_ticker(inst_id).get("last") or 0.0),
        asset_class_fn=_coarse_asset_class,
        leverage_fn=_resolved_leverage,
        used_notional_fn=lambda: _positions_snapshot(gateway.list_effective_positions()),
        macro_constraint_fn=load_macro_constraint,
        on_opened=None,
    )

    exploration_store = _build_exploration_store(dry_run=dry_run)
    loop.on_opened = _bind_exploration_execution(
        exploration_store, notional_fn=_execution_notional_fn(gateway)
    )
    handler = KlineEventHandler(
        mode="Phase2",
        build_position_callback=None,
        project_root=str(_REPO),
        pipeline=pipeline,
        exploration_store=exploration_store,
        ftc_feedback=_build_ftc_feedback(dry_run=dry_run),
    )
    runner = EntryRunner(
        adapter=adapter,
        handler=handler,
        loop=loop,
        symbols=symbols,
        bar=bar,
        has_position_fn=guards.has_position,
    )
    return runner, gateway, adapter


def _sleep_with_heartbeat(interval: int, heartbeat: int = 300) -> None:
    """休眠指定秒数，期间每 heartbeat 秒打一条心跳；按 5s 切片以便及时响应退出。"""
    _remain = max(1, int(interval))
    _hb = max(1, int(heartbeat))
    _since_beat = 0
    while _remain > 0 and not _STOP:
        _step = min(5, _remain)
        time.sleep(_step)
        _remain -= _step
        _since_beat += _step
        if _since_beat >= _hb and _remain > 0 and not _STOP:
            _since_beat = 0
            logger.info("休眠心跳 剩余 %ss（interval=%ss）", _remain, interval)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="23 独立开仓 runner")
    parser.add_argument(
        "--symbols",
        default="",
        help="逗号分隔币种（不含 -USDT-SWAP）；显式指定时自动切换 fixed 模式",
    )
    parser.add_argument(
        "--pool-mode",
        choices=("dynamic", "fixed"),
        default="dynamic",
        help="dynamic=CoinScanner 动态扫描；fixed=固定 --symbols/基线池",
    )
    parser.add_argument("--scan-top", type=int, default=8, help="动态模式扫描候选数")
    parser.add_argument("--max-pool", type=int, default=11, help="动态模式池子上限")
    parser.add_argument("--bar", default="1H", help="K 线周期")
    parser.add_argument("--interval", type=int, default=300, help="巡检间隔秒")
    parser.add_argument("--once", action="store_true", help="只跑一轮")
    parser.add_argument("--dry-run", action="store_true", help="影子模式：只产出决策不执行")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    _explicit = [s.strip().upper() for s in str(args.symbols).split(",") if s.strip()]
    _symbols = _explicit or list(DEFAULT_SYMBOLS)
    _pool_mode = "fixed" if _explicit else str(args.pool_mode)

    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    try:
        runner, _gateway, _adapter = build_runtime(args.dry_run, _symbols, args.bar)
    except Exception as exc:  # noqa: BLE001
        logger.error("运行时构造失败: %s", exc)
        return 2

    if _pool_mode == "dynamic":
        runner.set_symbol_provider(
            DynamicSymbolProvider(
                _adapter.get_coin_scanner(),
                scan_top=args.scan_top,
                max_pool=args.max_pool,
            )
        )
        logger.info(
            "动态币池已启用 scan_top=%s max_pool=%s",
            args.scan_top,
            args.max_pool,
        )
    else:
        logger.info("固定币池模式 symbols=%s", ",".join(_symbols))

    while not _STOP:
        try:
            runner.run_once()
        except Exception as exc:  # noqa: BLE001 — 单轮失败不影响下一轮
            logger.exception("巡检异常(FAIL-OPEN): %s", exc)
        # 月度模型退化自检（后台线程，FAIL-OPEN，不阻塞巡检；每月约28天一次）
        try:
            from dreambuddy_evolution.core import model_governance

            model_governance.maybe_run_monthly_check_async()
        except Exception as exc:  # noqa: BLE001
            logger.debug("月度模型自检跳过: %s", exc)
        if args.once:
            break
        _sleep_with_heartbeat(args.interval)
    logger.info("entry runner 退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
