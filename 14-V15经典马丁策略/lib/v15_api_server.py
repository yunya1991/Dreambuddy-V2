#!/usr/bin/env python3
"""
V15经典马丁策略 HTTP API服务
支持 monitor.html 的 V15CT tab 调用

API接口:
- GET /api/v15-ct/decision?coin=BTC - 获取单币种决策信号
- GET /api/v15-ct/status - 获取策略状态
- GET /api/v15-ct/backtest?coin=BTC - 获取回测结果
- GET /api/v15-ct/decisions - 获取多币种决策
- GET /api/capital/allocation - 资金分配
- GET /api/capital/signal-trigger - 信号触发状态
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BASE_DIR / "core"))
sys.path.insert(0, str(BASE_DIR / "lib"))

import symbol_mapper  # noqa: E402
from asset_budget_policy import (  # noqa: E402
    annotate_entry_blocks,
    build_account_policy_view,
)
from capital_manager import (  # noqa: E402
    V15_CLASS_POLICY_SNAPSHOT_MAX_AGE_SEC,
    V15_CLASS_QUOTA_ENFORCE,
    V15_MARGIN_TARGET_PCT,
    _resolve_group_policy_config,
    calculate_capital_allocation,
    calculate_single_position_cost,
    get_account_balance,
    get_current_positions,
)
from capital_manager import (  # noqa: E402
    V15_MAX_POSITION_USD as _V15_MAX_POSITION_USD,
)
from capital_manager import (  # noqa: E402
    V15_MAX_TOTAL_NOTIONAL_USD as _V15_MAX_TOTAL_NOTIONAL_USD,
)
from capital_manager_engine import CapitalManagerEngine  # noqa: E402
from coin_pool_loader import load_coin_pool  # noqa: E402
from strategy_params import get_coin_strategy_params  # noqa: E402
from v15_backtest import run_backtest  # noqa: E402
from v15_signal import v15_decision  # noqa: E402

# 马丁策略固定初始资金（USDT）—— 小额观测实际表现
V15_INITIAL_CAPITAL = 150.0

# /decisions 币集合 = 动态币池（池不可用时回落内置 8 币）；结果做进程内 TTL 缓存，
# 避免前端轮询反复触发全池 K 线拉取（P4 技术排名消费）。
DEFAULT_DECISION_COINS = ["BTC", "ETH", "SOL", "ARB", "OP", "UNI", "HYPE", "OKB"]
DECISIONS_CACHE_TTL = 300.0
DECISIONS_MAX_WORKERS = 4
_decisions_cache = {"ts": 0.0, "coins": (), "payload": None}


def _decisions_coins():
    """返回 ``(coins, source)``：交易池 + 美股观察池（去重，池在前）。

    观察池（``watchlist``）只做展示/排名，**不进入下单链路**
    （下单侧 ``COINS`` 只读 ``pool``，见 ``token_pool_loader``）。
    """
    try:
        pool = load_coin_pool()
        if pool is not None and pool.pool:
            coins = list(pool.pool)
            coins.extend(c for c in pool.watchlist if c not in set(coins))
            return coins, "pool"
    except Exception:
        pass
    return list(DEFAULT_DECISION_COINS), "default"


def _is_stock(coin):
    """美股代币判定（symbol_mapper 为唯一口径，未知币种按加密处理）。"""
    try:
        return symbol_mapper.get_category(coin) == symbol_mapper.AssetCategory.STOCK
    except Exception:
        return False


def _asset_class(coin):
    return "us_stock" if _is_stock(coin) else "crypto"


def _inst_id(coin):
    """决策用交易对：美股只有永续（``-USDT-SWAP``），加密沿用现货（``-USDT``）。"""
    return f"{coin}-USDT-SWAP" if _is_stock(coin) else f"{coin}-USDT"


def _compute_decision(coin):
    """单币决策（异常一律降级为 WAIT，不抛给 HTTP 层）。"""
    try:
        result = v15_decision(_inst_id(coin))
        coin_params = get_coin_strategy_params(coin, "LONG")
        stop_loss = coin_params.get("stop_loss", {})
        vol_params = coin_params.get("vol_params", {})
        return {
            "symbol": coin,
            "asset_class": _asset_class(coin),
            "action": result.get("action", "WAIT"),
            "confidence": result.get("confidence", 0),
            "tier": result.get("tier"),
            "trend_signal": result.get("trend_signal"),
            "fib_zone": result.get("fib_zone"),
            "boll_signal": result.get("boll_signal"),
            "stop_loss_triggered": stop_loss.get("is_triggered", False),
            "stop_loss_type": stop_loss.get("stop_type", "--"),
            "stop_loss_price": stop_loss.get("stop_loss_price"),
            "take_profit_pct": vol_params.get("tp_pct", 4.0),
            "addon_pct": vol_params.get("addon_pct", 8.0),
            "vol_ratio": result.get("vol_mult", 1.0),
        }
    except Exception:
        return {
            "symbol": coin,
            "asset_class": _asset_class(coin),
            "action": "WAIT",
            "confidence": 0,
            "tier": None,
            "trend_signal": None,
            "fib_zone": None,
            "boll_signal": None,
            "stop_loss_triggered": False,
            "stop_loss_type": "--",
            "stop_loss_price": None,
            "take_profit_pct": 4.0,
            "addon_pct": 8.0,
            "vol_ratio": 1.0,
        }


def _load_v15_baseline():
    """加载或创建马丁策略每日基准快照（从今天起以 150 为基准）"""
    baseline_file = BASE_DIR / "data" / "account_baseline.json"
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    baseline = None
    if baseline_file.exists():
        try:
            with open(baseline_file) as f:
                baseline = json.load(f)
        except Exception:
            baseline = None
    # 日期变更或不存在 → 初始化新基准（OKX 权益待首次成功时填充）
    if not baseline or baseline.get("baseline_date") != today:
        baseline = {
            "baseline_date": today,
            "initial_capital": V15_INITIAL_CAPITAL,
            "okx_total_eq_baseline": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        # 立即保存（固定基准日期为今天），OKX 恢复后补充 okx_total_eq_baseline
        _save_v15_baseline(baseline)
    return baseline


def _save_v15_baseline(baseline):
    try:
        with open(BASE_DIR / "data" / "account_baseline.json", "w") as f:
            json.dump(baseline, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


RISK_AUDIT_FIELDS = (
    "asset_class",
    "layer_profile",
    "budget_tier",
    "budget_tier_source",
    "class_target_pct",
    "class_target_margin_usd",
    "class_slot_quota",
    "class_positions_at_entry",
    "class_budget_remaining_usd",
    "class_used_source_at_entry",
    "leader_symbol",
    "leader_risk_band",
    "risk_band",
    "risk_type",
    "depth_band",
    "trend_state",
    "risk_ratio",
    "risk_eval_applied",
    "risk_eval_schema_version",
    "risk_policy_decision",
    "stress_loss_audit",
)


V15_STATE_FILE = BASE_DIR / "data" / "v15_state.json"


def _read_v15_state_file():
    """返回 ``(state, updated_at_iso, readable)``；不吞掉文件 mtime。"""

    state_file = V15_STATE_FILE
    if not state_file.exists():
        return {}, None, False
    try:
        updated_at = datetime.fromtimestamp(state_file.stat().st_mtime, tz=timezone.utc).isoformat()
        with open(state_file) as f:
            state = json.load(f)
        if not isinstance(state, dict):
            return {}, updated_at, False
        return state, updated_at, True
    except Exception:
        try:
            updated_at = datetime.fromtimestamp(
                state_file.stat().st_mtime, tz=timezone.utc
            ).isoformat()
        except OSError:
            updated_at = None
        return {}, updated_at, False


def _load_v15_state_snapshot():
    state, _updated_at, readable = _read_v15_state_file()
    return state if readable else {}


def _risk_audit_fields(position):
    if not isinstance(position, dict):
        return None
    snapshot = {key: position.get(key) for key in RISK_AUDIT_FIELDS if key in position}
    return snapshot or None


def _load_v15_local_positions():
    """从 v15_state.json 读取本地持仓（OKX 不可用时降级用）"""
    state = _load_v15_state_snapshot()
    positions = state.get("positions", {}) or {}
    result = []
    for coin, p in positions.items():
        item = {
            "coin": coin,
            "inst_id": p.get("inst_id", f"{coin}-USDT-SWAP"),
            "direction": p.get("direction", "LONG"),
            "entry_price": float(p.get("entry_price", 0) or 0),
            "sz": float(p.get("sz", 0) or 0),
            "open_time": p.get("open_time", ""),
            "per_coin_budget": float(p.get("per_coin_budget", 0) or 0),
            "addons": int(p.get("addons", 0) or 0),
            "source": "local",
        }
        risk = _risk_audit_fields(p)
        if risk:
            item["risk_audit"] = risk
        result.append(item)
    return result


class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class V15APIHandler(BaseHTTPRequestHandler):
    def _send_json(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data, indent=2, ensure_ascii=False).encode())

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        try:
            if path == "/api/v15-ct/decision":
                coin = params.get("coin", ["BTC"])[0].upper()
                self._handle_decision(coin)

            elif path == "/api/v15-ct/risk-context":
                coin = params.get("coin", ["BTC"])[0].upper()
                self._handle_risk_context(coin)

            elif path == "/api/v15-ct/status":
                self._handle_status()

            elif path == "/api/v15-ct/backtest":
                coin = params.get("coin", ["BTC"])[0].upper()
                self._handle_backtest(coin)

            elif path == "/api/v15-ct/decisions":
                # 可选 ?symbols=A,B,C（刷池脚本按候选集取技术分，与池内容解耦）
                raw_symbols = (params.get("symbols") or [""])[0]
                symbols = [s.strip().upper() for s in raw_symbols.split(",") if s.strip()]
                self._handle_decisions(symbols or None)

            elif path == "/api/v15-ct/account-overview":
                self._handle_account_overview()

            elif path == "/api/capital/allocation":
                self._handle_capital_allocation()

            elif path == "/api/capital/signal-trigger":
                self._handle_signal_trigger()

            elif path == "/health":
                self._send_json({"status": "ok", "service": "v15-api"})

            else:
                self._send_json({"error": "unknown endpoint"}, 404)

        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def _read_json_body(self):
        """读取并解析 POST 请求的 JSON 体，失败时返回空字典"""
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except Exception:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)
        body = self._read_json_body()

        def param(name, default):
            if name in body and body[name] is not None:
                return str(body[name])
            return params.get(name, [default])[0]

        try:
            if path == "/api/v15-ct/decision":
                coin = param("coin", "BTC").upper()
                self._handle_decision(coin)

            elif path == "/api/v15-ct/status":
                self._handle_status()

            elif path == "/api/v15-ct/backtest":
                coin = param("coin", "BTC").upper()
                self._handle_backtest(coin)

            elif path == "/api/v15-ct/decisions":
                self._handle_decisions()

            elif path == "/api/v15-ct/account-overview":
                self._handle_account_overview()

            elif path == "/api/capital/allocation":
                self._handle_capital_allocation()

            elif path == "/api/capital/signal-trigger":
                self._handle_signal_trigger()

            elif path == "/health":
                self._send_json({"status": "ok", "service": "v15-api"})

            elif path == "/" or path == "":
                self._send_json(
                    {
                        "status": "ok",
                        "service": "v15-api",
                        "method": "POST",
                        "supported_endpoints": [
                            "/api/v15-ct/decision",
                            "/api/v15-ct/risk-context?coin=BTC",
                            "/api/v15-ct/status",
                            "/api/v15-ct/backtest",
                            "/api/v15-ct/decisions",
                            "/api/v15-ct/account-overview",
                            "/api/capital/allocation",
                            "/api/capital/signal-trigger",
                            "/health",
                        ],
                    }
                )

            else:
                self._send_json({"error": "unknown endpoint"}, 404)

        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def _handle_decision(self, coin):
        try:
            result = v15_decision(f"{coin}-USDT")
            coin_params = get_coin_strategy_params(coin, "LONG")

            stop_loss = coin_params.get("stop_loss", {})
            vol_params = coin_params.get("vol_params", {})

            response = {
                "action": result.get("action", "WAIT"),
                "confidence": result.get("confidence", 0),
                "reasons": result.get("reasons", []),
                "mode": "v15",
                "decision_scope": "technical_signal_only",
                "risk_layer_included": False,
                "risk_layer_endpoint": (f"/api/v15-ct/risk-context?coin={coin}"),
                "vol_mult": result.get("vol_mult", 1.0),
                "position": result.get("position", "IN_ZONE"),
                "rsi": result.get("rsi"),
                "fib_zone": result.get("fib_zone"),
                "trend_signal": result.get("trend_signal"),
                "boll_signal": result.get("boll_signal"),
                "stop_loss_triggered": stop_loss.get("is_triggered", False),
                "stop_loss_type": stop_loss.get("stop_type", "--"),
                "stop_loss_price": stop_loss.get("stop_loss_price"),
                "current_price": result.get("current_price"),
                "take_profit_pct": vol_params.get("tp_pct", 4.0),
                "addon_pct": vol_params.get("addon_pct", 8.0),
            }
            self._send_json(response)
        except Exception as e:
            self._send_json(
                {
                    "error": str(e),
                    "action": "WAIT",
                    "confidence": 0,
                    "decision_scope": "technical_signal_only",
                    "risk_layer_included": False,
                    "risk_layer_endpoint": f"/api/v15-ct/risk-context?coin={coin}",
                }
            )

    def _handle_risk_context(self, coin):
        from risk_doctor import get_risk_context

        try:
            context = get_risk_context(coin)
            self._send_json({"schema": "v15_risk_context.v1", **context})
        except ValueError as exc:
            self._send_json({"error": str(exc), "coin": coin}, 400)
        except Exception as exc:
            self._send_json(
                {
                    "schema": "v15_risk_context.v1",
                    "coin": coin,
                    "error": str(exc),
                },
                500,
            )

    def _handle_status(self):
        try:
            engine = CapitalManagerEngine()
            status = engine.get_status()

            response = {
                "auto_execute": True,
                "v15_ct_positions": [],
                "current_params": status.get("current_params", {}),
                "optimization_status": status.get("optimization_status", {}),
            }
            self._send_json(response)
        except Exception as e:
            self._send_json({"error": str(e), "auto_execute": False, "v15_ct_positions": []})

    def _handle_account_overview(self):
        """马丁策略账户总览：从今天起以 150 USDT 为基准，计算策略自身收益

        策略自身收益 = OKX 实时权益 - 基准日 OKX 权益（排除历史累计，只看今天起的变化）
          - 初始资金：V15_INITIAL_CAPITAL (150 USDT)
          - 基准 OKX 权益：今天首次成功获取的 OKX total_eq
          - 总盈亏 = 当前OKX权益 - 基准OKX权益
          - 当前虚拟余额 = 150 + 总盈亏
          - 涨跌幅 = 总盈亏 / 150 × 100%
          - 未实现盈亏 = 当前持仓 upl 之和（OKX 实时）
          - 已实现盈亏 = 总盈亏 - 未实现盈亏
        OKX 不可用时降级：用 v15_state.json 本地持仓展示，盈亏显示为待更新
        """
        try:
            baseline = _load_v15_baseline()

            # ── OKX 实时账户余额 ──
            balance = get_account_balance()
            live_ok = balance.get("ok", False)
            live_error = balance.get("error", "") if not live_ok else ""

            current_okx_eq = None
            avail_balance = None
            if live_ok:
                current_okx_eq = float(balance.get("total_eq", 0) or 0)
                avail_balance = float(balance.get("avail_balance", 0) or 0)
                # 首次成功获取 OKX 权益时，写入基准（今天起点）
                if baseline.get("okx_total_eq_baseline") is None:
                    baseline["okx_total_eq_baseline"] = current_okx_eq
                    baseline["created_at"] = datetime.now(timezone.utc).isoformat()
                    _save_v15_baseline(baseline)

            baseline_eq = baseline.get("okx_total_eq_baseline")

            # ── 持仓：优先 OKX 实时，降级用 v15_state.json ──
            v15_state, state_updated_at, state_readable = _read_v15_state_file()
            state_positions = v15_state.get("positions", {}) or {}
            okx_positions = get_current_positions() if live_ok else []
            use_local = (not live_ok) or (len(okx_positions) == 0)
            positions = okx_positions if not use_local else _load_v15_local_positions()

            open_positions_count = len(positions)
            positions_detail = []
            unrealized_pnl_sum = 0.0
            has_realtime_upl = False
            for p in positions:
                upl = float(p.get("unrealized_pnl", 0) or 0)
                is_local = p.get("source") == "local"
                if not is_local:
                    has_realtime_upl = True
                    unrealized_pnl_sum += upl
                coin = str(p.get("coin", p.get("symbol", "")) or "")
                state_pos = state_positions.get(coin)
                if state_pos is None and coin:
                    state_pos = state_positions.get(coin.split("-")[0])
                risk_audit = _risk_audit_fields(state_pos)
                detail = {
                    "coin": coin,
                    "inst_id": p.get("inst_id", ""),
                    "direction": p.get("direction", ""),
                    "upl": upl if not is_local else None,
                    "upl_ratio": float(p.get("upl_ratio", 0) or 0) if not is_local else None,
                    "mark_px": float(p.get("mark_price", 0) or 0) if not is_local else None,
                    "entry_price": float(p.get("entry_price", 0) or 0),
                    "sz": float(p.get("pos_sz", p.get("sz", 0)) or 0),
                    "lever": p.get("lever", ""),
                    "source": p.get("source", "okx_live"),
                    "open_time": p.get("open_time", ""),
                }
                if risk_audit:
                    detail["risk_audit"] = risk_audit
                positions_detail.append(detail)

            # ── 本地统计（v15_state.json）──
            total_trades = int(v15_state.get("total_trades", 0) or 0)
            total_wins = int(v15_state.get("total_wins", 0) or 0)
            consecutive_losses = int(v15_state.get("consecutive_losses", 0) or 0)
            raw_entry_blocks = v15_state.get("entry_blocks", {}) or {}
            entry_blocks = annotate_entry_blocks(
                raw_entry_blocks,
                last_poll_iso=v15_state.get("last_poll"),
            )
            stress_aggregate = v15_state.get("last_stress_loss_aggregate")

            # ── 槽位组 / 类别预算线 / Provider 审计（state 口径，前端不重算）──
            try:
                group_policy = _resolve_group_policy_config()
                policy_view = build_account_policy_view(
                    state=v15_state,
                    state_available=bool(state_readable),
                    equity_usd=current_okx_eq if live_ok else None,
                    exchange_positions_count=(len(okx_positions) if live_ok else None),
                    live_ok=live_ok,
                    state_updated_at=state_updated_at,
                    total_slots=group_policy["total_slots"],
                    group_map=group_policy["group_map"],
                    group_quotas=group_policy["group_quotas"],
                    group_hard_caps=group_policy["group_hard_caps"],
                    budget_weights=group_policy["budget_weights"],
                    quota_source=group_policy["quota_source"],
                    static_quota_source=group_policy["quota_source"],
                    config_warnings=group_policy["config_warnings"],
                    account_margin_target_pct=float(V15_MARGIN_TARGET_PCT),
                    overflow_max=group_policy["overflow_max"],
                    quota_enforce=bool(V15_CLASS_QUOTA_ENFORCE),
                    asset_overrides=group_policy.get("asset_overrides") or {},
                    snapshot_max_age_sec=int(V15_CLASS_POLICY_SNAPSHOT_MAX_AGE_SEC),
                )
            except Exception as policy_exc:
                policy_view = {
                    "slot_accounting": None,
                    "slot_groups": [],
                    "class_budget_lines": [],
                    "budget_policy_schema": "class_budget_pool.v2",
                    "quota_source": "error",
                    "static_quota_source": None,
                    "config_warnings": [f"policy_view_error:{type(policy_exc).__name__}"],
                    "account_margin_target_pct": float(V15_MARGIN_TARGET_PCT),
                    "budget_weights_are_class_lines_not_additive_account_cap": True,
                    "budget_error": str(policy_exc),
                    "parameter_provider": {
                        "name": "none",
                        "mode": "off",
                        "status": "error",
                        "segments": {},
                        "warnings": [str(policy_exc)],
                    },
                    "snapshot_fresh": False,
                    "snapshot_stale": False,
                    "snapshot_age_sec": None,
                }

            # ── 盈亏计算（基于基准 OKX 权益差值 = 策略自身收益）──
            total_pnl = None
            current_balance = None
            pnl_pct = None
            realized_pnl = None
            if current_okx_eq is not None and baseline_eq is not None:
                total_pnl = current_okx_eq - baseline_eq
                current_balance = V15_INITIAL_CAPITAL + total_pnl
                pnl_pct = (total_pnl / V15_INITIAL_CAPITAL) * 100 if V15_INITIAL_CAPITAL > 0 else 0
                # 拆分已实现 / 未实现（需要实时持仓 upl）
                if has_realtime_upl:
                    realized_pnl = total_pnl - unrealized_pnl_sum
                # 不可用时 realized_pnl 保持 None

            win_rate = (total_wins / total_trades) if total_trades > 0 else 0.0

            # 基准状态提示
            baseline_note = ""
            if baseline_eq is None:
                baseline_note = "今日基准尚未建立（等待 OKX 首次连接）"
            else:
                baseline_note = (
                    f"基准日 {baseline.get('baseline_date')} 起 OKX 权益 {round(baseline_eq, 2)}"
                )

            response = {
                "strategy": "v15_martin",
                "strategy_name": "V15 经典马丁策略",
                "initial_capital": V15_INITIAL_CAPITAL,
                "baseline_date": baseline.get("baseline_date"),
                "baseline_okx_eq": round(baseline_eq, 2) if baseline_eq is not None else None,
                "baseline_note": baseline_note,
                "current_balance": (
                    round(current_balance, 2) if current_balance is not None else None
                ),
                "avail_balance": round(avail_balance, 2) if avail_balance is not None else None,
                "total_pnl": round(total_pnl, 2) if total_pnl is not None else None,
                "pnl_pct": round(pnl_pct, 2) if pnl_pct is not None else None,
                "realized_pnl": round(realized_pnl, 2) if realized_pnl is not None else None,
                "unrealized_pnl": round(unrealized_pnl_sum, 2) if has_realtime_upl else None,
                "total_trades": total_trades,
                "win_count": total_wins,
                "win_rate": round(win_rate, 4),
                "win_rate_pct": round(win_rate * 100, 2),
                "consecutive_losses": consecutive_losses,
                "open_positions": open_positions_count,
                "positions_detail": positions_detail,
                "entry_blocks": entry_blocks,
                "stress_loss_aggregate": stress_aggregate,
                "live_ok": live_ok,
                "live_error": live_error,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                **{
                    key: policy_view.get(key)
                    for key in (
                        "slot_accounting",
                        "slot_groups",
                        "class_budget_lines",
                        "budget_policy_schema",
                        "quota_source",
                        "static_quota_source",
                        "config_warnings",
                        "account_margin_target_pct",
                        "budget_weights_are_class_lines_not_additive_account_cap",
                        "budget_error",
                        "parameter_provider",
                        "snapshot_fresh",
                        "snapshot_stale",
                        "snapshot_age_sec",
                    )
                },
            }
            self._send_json(response)
        except Exception as e:
            self._send_json(
                {"error": str(e), "strategy": "v15_martin", "initial_capital": V15_INITIAL_CAPITAL}
            )

    def _handle_backtest(self, coin):
        try:
            result = run_backtest(coin)
            if "error" in result:
                self._send_json({"error": result["error"]})
            else:
                metrics = result.get("metrics", {})
                self._send_json(
                    {
                        "metrics": {
                            "total_return_pct": round(metrics.get("total_return_pct", 0), 2),
                            "total_trades": metrics.get("total_trades", 0),
                            "win_rate": metrics.get("win_rate", 0),
                            "profit_factor": round(metrics.get("profit_factor", 0), 2),
                            "max_drawdown_pct": round(metrics.get("max_drawdown_pct", 0), 2),
                            "sharpe_ratio": round(metrics.get("sharpe_ratio", 0), 4),
                            "avg_bars_held": metrics.get("avg_bars_held", 0),
                        },
                        "trades": result.get("trades", []),
                    }
                )
        except Exception as e:
            self._send_json({"error": str(e)})

    def _handle_decisions(self, symbols=None):
        if symbols:
            coins, coins_source = list(symbols), "query"
        else:
            coins, coins_source = _decisions_coins()
        now = time.time()
        cached = _decisions_cache
        if (
            cached["payload"] is not None
            and list(cached["coins"]) == coins
            and now - cached["ts"] < DECISIONS_CACHE_TTL
        ):
            self._send_json(cached["payload"])
            return

        workers = min(DECISIONS_MAX_WORKERS, max(1, len(coins)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            decisions = list(pool.map(_compute_decision, coins))

        payload = {
            "decisions": decisions,
            "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "coins_source": coins_source,
        }
        _decisions_cache.update({"ts": now, "coins": tuple(coins), "payload": payload})
        self._send_json(payload)

    def _handle_capital_allocation(self):
        try:
            allocation = calculate_capital_allocation()
            cost = calculate_single_position_cost()

            balance = allocation.get("balance", {})
            calc = allocation.get("calculations", {})
            rec = allocation.get("recommendations", {})
            params = allocation.get("parameters", {})

            addon_details = cost.get("addon_details", [])
            addon_costs = [
                {"cost_usd": addon_details[0]["cost_usd"] if len(addon_details) > 0 else 0},
                {"cost_usd": addon_details[1]["cost_usd"] if len(addon_details) > 1 else 0},
                {"cost_usd": addon_details[2]["cost_usd"] if len(addon_details) > 2 else 0},
            ]

            response = {
                "balance": {
                    "total_eq": balance.get("total_eq", 0),
                    "avail_balance": balance.get("avail_balance", 0),
                },
                "calculations": {
                    "current_positions_count": calc.get("current_positions_count", 0),
                    "margin_usage_pct": calc.get("margin_usage_pct", 0),
                },
                "recommendations": {
                    "risk_level": rec.get("risk_level", "MEDIUM"),
                    "allow_open_new_position": rec.get("allow_open_new_position", True),
                    "allow_addon": rec.get("allow_addon", True),
                    "advice": rec.get("advice", "V15经典马丁策略资金管理建议"),
                },
                "single_position_cost": {
                    "base_usd": round(cost.get("base_usd", 0), 2),
                    "addon_details": addon_costs,
                    "total_cost_usd": round(cost.get("total_cost_usd", 0), 2),
                },
                "parameters": {
                    "max_concurrent_positions": params.get("max_concurrent_positions", 6),
                },
                # T9 规模上限（未设 → null；前端据此显示「上限生效/未设/未知」三态）
                "position_caps": {
                    "max_position_usd": _V15_MAX_POSITION_USD or None,
                    "max_total_notional_usd": _V15_MAX_TOTAL_NOTIONAL_USD or None,
                    "pool_size_usdt_is_floor": True,
                },
            }
            self._send_json(response)
        except Exception as e:
            self._send_json({"error": str(e)})

    def _handle_signal_trigger(self):
        coins = ["BTC", "ETH", "SOL", "ARB", "OP", "UNI", "HYPE", "OKB"]
        result = {}

        for coin in coins:
            try:
                decision = v15_decision(f"{coin}-USDT")
                result[coin] = {
                    "can_trigger": decision.get("action") == "OPEN_BULL",
                    "has_position": False,
                }
            except Exception:
                result[coin] = {
                    "can_trigger": False,
                    "has_position": False,
                }

        self._send_json({"coins": result})

    def log_message(self, format, *args):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{ts}] V15 API: {args[0]}")


def main():
    import argparse

    parser = argparse.ArgumentParser(description="V15经典马丁策略 HTTP API服务")
    parser.add_argument("--port", type=int, default=8771, help="API端口")
    args = parser.parse_args()

    server = ThreadedHTTPServer(("0.0.0.0", args.port), V15APIHandler)
    print(f"V15经典马丁策略 API服务启动: http://localhost:{args.port} (多线程模式)")
    print("  GET  /api/v15-ct/decision?coin=BTC - 技术信号试算（不含风险执行层）")
    print("  GET  /api/v15-ct/risk-context?coin=BTC - 风险层只读上下文")
    print("  GET  /api/v15-ct/status - 策略状态")
    print("  GET  /api/v15-ct/backtest?coin=BTC - 回测结果")
    print("  GET  /api/v15-ct/decisions - 多币种决策")
    print("  GET  /api/v15-ct/account-overview - 账户总览（初始资金150）")
    print("  GET  /api/capital/allocation - 资金分配")
    print("  GET  /api/capital/signal-trigger - 信号触发状态")
    print("  GET  /health - 健康检查")
    server.serve_forever()


if __name__ == "__main__":
    main()
