#!/usr/bin/env python3
"""
资金管理引擎 - 马丁策略统一资金管理模块

整合三大维度：
1. 回测引擎：基于历史数据统计各层加仓的触发频率和收益特征
2. 三屏趋势过滤：周线+日线MA104双周期趋势一致性检查，熊市禁止做多
3. 贝叶斯参数优化：基于回测数据优化资金分配参数（卡尔马比率最大化）

核心策略：底仓现货思维 + 黑天鹅加仓 + 趋势过滤
- 底仓22%资金 + 5倍杠杆 ≈ 110%现货敞口
- 加仓资金用于黑天鹅时拉低成本
- 止盈固定4%（BTC基准，其他币种按波动率放大）

运行模式：
- monthly: 每月运行一次完整优化流程（回测→趋势分析→贝叶斯优化→更新配置）
- status: 查看当前资金状态和最优参数
- trend <coin>: 查看某币种的趋势过滤状态
- api: 启动HTTP API服务，供其他系统调用

API接口（默认端口8770）：
- GET /status          - 获取资金管理整体状态
- GET /trend/<coin>    - 获取某币种趋势过滤状态
- GET /params          - 获取当前最优参数
- GET /check/<coin>    - 检查某币种是否允许开仓（综合资金+趋势+止损）
- POST /optimize       - 触发手动优化
"""

import argparse
import fcntl
import json
import os
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).parent  # lib/ 目录
STRATEGY_DIR = BASE_DIR.parent  # 14-V15经典马丁策略/ 目录
ROOT_DIR = STRATEGY_DIR.parent  # 项目根目录

sys.path.insert(0, str(BASE_DIR))

try:
    from config_loader import (
        get_config,
        get_config_float,
        get_config_int,
        get_config_list,
        load_config,
    )

    load_config("v15")
except Exception:
    pass

import okx_market_data  # noqa: E402
import risk_cell_adapter as cell_adapter  # noqa: E402
import strategy_optimizer_governance as gov  # noqa: E402
from asset_tp_profile_provider import (  # noqa: E402
    build_asset_tp_profile,
    canonical_asset_class,
)
from capital_reporting import (  # noqa: E402
    format_monthly_report,
    notify_monthly_report,
)
from token_pool_loader import load_allowlist  # noqa: E402

ARTIFACTS_DIR = STRATEGY_DIR / "data" / "capital_manager"
ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

STATE_FILE = ARTIFACTS_DIR / "engine_state.json"
OPTIMIZATION_HISTORY = ARTIFACTS_DIR / "optimization_history.json"
WEEKLY_LOCK_FILE = ARTIFACTS_DIR / ".weekly_optimizer.lock"
LATEST_WEEKLY_REPORT = ARTIFACTS_DIR / "latest_weekly_optimizer_report.json"
CONFIG_FILE = STRATEGY_DIR / "config" / ".env.v15"


def resolve_publish_authorization(
    *, cli_publish: bool, env: dict | None = None
) -> tuple[bool, str]:
    """双授权：CLI 显式 ``--publish`` + 环境变量显式授权。"""

    environment = os.environ if env is None else env
    if not cli_publish:
        return False, "PUBLISH_FLAG_MISSING"
    if str(environment.get("V15_OPTIMIZER_PUBLISH_AUTHORIZED", "")).strip().lower() != "true":
        return False, "PUBLISH_AUTHORIZATION_ENV_MISSING"
    return True, "AUTHORIZED"


@contextmanager
def weekly_optimizer_lock(lock_path: Path | str = WEEKLY_LOCK_FILE):
    """非阻塞文件锁；timer 与 trader 子进程并发时只允许一个寻优任务。"""

    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        handle.close()


class CapitalManagerEngine:
    """资金管理引擎 - 统一管理回测、趋势过滤、贝叶斯优化和资金分配"""

    def __init__(self):
        self.state = self._load_state()
        self._klines_cache = {}

    # ── 状态管理 ──────────────────────────────────────────────────────────

    def _load_state(self) -> dict:
        default_state = {
            "last_optimization": None,
            "last_backtest": None,
            "current_params": self._normalize_current_params(None),
            "optimization_count": 0,
        }

        if STATE_FILE.exists():
            try:
                state = json.loads(STATE_FILE.read_text())
                if isinstance(state, dict):
                    state["current_params"] = self._normalize_current_params(
                        state.get("current_params")
                    )
                    return state
            except:  # noqa: E722
                pass

        return default_state

    def _save_state(self):
        STATE_FILE.write_text(json.dumps(self.state, indent=2, ensure_ascii=False))

    def _get_default_params(self) -> dict:
        return {
            "base_position_pct": get_config_float("BASE_POSITION_PCT", 0.22),
            "leverage": get_config_float("LEVERAGE", 5.0),
            "tp_pct_btc": get_config_float("BASE_TP_PCT", 0.04),
            "trend_filter_mode": get_config("TREND_FILTER_MODE", "none"),
            "trend_filter_period": get_config_int("TREND_FILTER_PERIOD", 200),
            "addon1_pct": get_config_float("ADDON1_PCT", 0.20),
            "addon2_pct": get_config_float("ADDON2_PCT", 0.05),
            "addon3_pct": get_config_float("ADDON3_PCT", 0.10),
            "max_concurrent_positions": get_config_int("MAX_CONCURRENT_POSITIONS", 6),
            "total_budget": get_config_float("TOTAL_BUDGET", 100),
            "max_base_holding_hours": get_config_float("V15_MAX_BASE_HOLDING_HOURS", 48.0),
            "max_post_addon_hours": get_config_float("V15_MAX_POST_ADDON_HOURS", 24.0),
            "golden_window_hours": get_config_float("V15_GOLDEN_WINDOW_HOURS", 12.0),
        }

    def _normalize_current_params(self, params=None) -> dict:
        """把历史/优化器返回的局部参数合并到完整 schema。

        优化器可能只返回当前搜索的智能参数子集；旧 state 也可能停留在更早 schema。
        默认值负责补齐缺失键，显式传入值（含额外键）保持覆盖优先级。
        """
        normalized = self._get_default_params()
        if isinstance(params, dict):
            normalized.update(params)
        return normalized

    def _current_params(self) -> dict:
        return self._normalize_current_params(self.state.get("current_params"))

    # ── 周度策略参数寻优治理 ───────────────────────────────────────────────

    @staticmethod
    def _hash_file(path: Path) -> str | None:
        import hashlib

        try:
            if not path.is_file():
                return None
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(65536), b""):
                    digest.update(chunk)
            return digest.hexdigest()
        except OSError:
            return None

    def _optimizer_code_hashes(self) -> dict[str, str]:
        files = {
            "governance": BASE_DIR / "strategy_optimizer_governance.py",
            "bayesian_optimizer": BASE_DIR / "bayesian_optimizer.py",
            "capital_manager_engine": BASE_DIR / "capital_manager_engine.py",
            "token_pool_loader": BASE_DIR / "token_pool_loader.py",
            "v15_backtest": STRATEGY_DIR / "core" / "v15_backtest.py",
        }
        hashes: dict[str, str] = {}
        for name, path in files.items():
            file_hash = self._hash_file(path)
            if file_hash:
                hashes[name] = file_hash
        return hashes

    def _optimizer_data_hashes(self, symbols: list[str]) -> dict[str, str]:
        """对本地回测 K 线缓存做内容 hash；无缓存的币返回 missing 标记。"""

        data_dir = STRATEGY_DIR / "data" / "backtest_cache"
        hashes: dict[str, str] = {}
        for symbol in symbols:
            symbol_key = str(symbol).upper()
            files = sorted(data_dir.glob(f"{symbol_key}_*.json"))
            if not files:
                hashes[symbol_key] = "missing"
                continue
            combined = []
            for path in files:
                file_hash = self._hash_file(path)
                if file_hash:
                    combined.append(f"{path.name}:{file_hash}")
            hashes[symbol_key] = gov._canonical_hash(combined) if combined else "missing"
        return hashes

    def build_optimizer_universe(
        self,
        coins=None,
        *,
        allowlist=None,
        tradable_symbols=None,
    ) -> dict:
        """构造白名单 universe manifest；未显式传 allowlist 时读环境配置。"""

        if allowlist is None:
            allowlist = load_allowlist("V15_COIN_ALLOWLIST")

        if tradable_symbols is None:
            try:
                from symbol_mapper import is_supported

                candidate = coins or allowlist or []
                tradable_symbols = [symbol for symbol in candidate if is_supported(symbol, "okx")]
            except Exception:
                # 交易性过滤不可用时不伪造过滤结果；白名单边界仍强制生效。
                tradable_symbols = None

        requested = coins if coins is not None else allowlist
        manifest = gov.resolve_optimizer_universe(
            requested_symbols=requested,
            allowlist=allowlist or [],
            tradable_symbols=tradable_symbols,
            code_hashes=self._optimizer_code_hashes(),
        )
        if manifest.get("universe"):
            manifest["data_hashes"] = self._optimizer_data_hashes(manifest["universe"])
            # universe hash 需要把 data hash 也纳入，重新归一化一次。
            manifest["universe_hash"] = gov._canonical_hash(
                {
                    "universe": manifest["universe"],
                    "code_hashes": manifest["code_hashes"],
                    "data_hashes": manifest["data_hashes"],
                }
            )
        return manifest

    def _optimizer_champion_params(self) -> dict:
        try:
            from bayesian_optimizer import load_active_params

            params = load_active_params()
            if isinstance(params, dict) and params:
                return self._normalize_current_params(params)
        except Exception:
            pass
        return self._current_params()

    def build_weekly_gate(
        self,
        *,
        universe_manifest: dict,
        candidate_params: dict | None,
        cell_reports: dict,
        report_hash: str | None,
        champion_params: dict | None = None,
        risk_types=gov.DEFAULT_RISK_TYPES,
        strategy_ids=gov.DEFAULT_STRATEGY_IDS,
        profiles=gov.DEFAULT_LAYER_PROFILES,
    ) -> dict:
        champion = champion_params or self._optimizer_champion_params()
        cells = gov.build_optimization_cells(
            universe_manifest.get("universe") or [],
            asset_resolver=canonical_asset_class,
            risk_types=risk_types,
            strategy_ids=strategy_ids,
            profiles=profiles,
        )
        return gov.evaluate_promotion_gate(
            candidate_params=candidate_params or {},
            champion_params=champion,
            universe_manifest=universe_manifest,
            cells=cells,
            cell_reports=cell_reports or {},
            report_hash=report_hash,
        )

    def apply_weekly_search_bounds(
        self,
        optimizer,
        *,
        champion_params: dict | None = None,
        max_weekly_relative_change: float = gov.DEFAULT_MAX_WEEKLY_RELATIVE_CHANGE,
    ) -> dict:
        """把治理层单周变化包络应用到 Bayesian 优化器现有搜索空间。"""

        champion = champion_params or self._optimizer_champion_params()
        existing_space = dict(getattr(optimizer, "params_space", {}) or {})
        governed_space = gov.build_weekly_search_bounds(
            champion,
            existing_space=existing_space,
            max_relative_change=max_weekly_relative_change,
        )
        # 不向优化器新增其目标函数尚未消费的参数；同时剔除治理层不认识的键。
        narrowed = {key: bounds for key, bounds in governed_space.items() if key in existing_space}
        optimizer.params_space = narrowed
        return narrowed

    @staticmethod
    def _build_validation_grid(
        base_params: dict,
    ) -> list[dict]:
        """围绕候选参数构造单维 ±邻域，用于参数高原与 CSCV/PBO。"""

        specs = (
            ("trailing_atr_mult", 0.15),
            ("trailing_start_ratio", 0.10),
            ("max_base_holding_hours", 0.10),
        )
        grid: list[dict] = []
        seen: set[tuple[str, float]] = set()
        for key, pct in specs:
            bound = gov.PARAM_BOUNDS.get(key) or {}
            try:
                center = float(base_params.get(key))
            except (TypeError, ValueError):
                continue
            for direction in (-1.0, 1.0):
                value = center * (1.0 + direction * pct)
                if bound:
                    value = max(float(bound["min"]), min(float(bound["max"]), value))
                if bound.get("type") == "int":
                    value = float(int(round(value)))
                value = round(value, 6)
                dedupe_key = (key, value)
                if abs(value - center) < 1e-9 or dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                params = dict(base_params)
                params[key] = int(value) if bound.get("type") == "int" else value
                label = f"{'down' if direction < 0 else 'up'}_{abs(int(pct * 100))}pct"
                grid.append({"name": f"{key}:{label}", "params": params})
        return grid

    def run_segmented_matrix(
        self,
        universe: list[str],
        candidate_params: dict | None,
        *,
        champion_params: dict | None = None,
        profiles=gov.DEFAULT_LAYER_PROFILES,
        max_addons: int = 3,
        progress_callback=None,
    ) -> tuple[list[dict], dict]:
        """按 profile × champion/candidate 独立回测并生成 risk cell reports。"""

        # 回测核心位于历史中文目录结构下；入口运行期需要定位 core/。
        core_path = str(STRATEGY_DIR / "core")
        if core_path not in sys.path:
            sys.path.insert(0, core_path)  # noqa: guard-sys-path
        from v15_backtest import fetch_klines
        from v15_backtest import run_backtest as bt_run

        champion = champion_params or self._optimizer_champion_params()
        candidate_effective = {**dict(champion or {}), **dict(candidate_params or {})}
        validation_grid = self._build_validation_grid(candidate_effective)
        wf_config = {
            "folds": 4,
            "warmup_bars": 200,
            "purge_bars": 24,
            "embargo_bars": 6,
        }
        current = self._current_params()
        audit_leverage = float(current.get("leverage") or champion.get("leverage") or 5.0)

        def market_data_provider(symbol: str):
            data, sources = okx_market_data.fetch_market_snapshot(
                symbol,
                (("4h", 1500), ("1d", 400), ("1w", 200)),
                primary_fetch=fetch_klines,
            )
            # 适配器只读取周期键；下划线元数据用于在 run 记录中保留数据源。
            data["_sources"] = sources
            return data

        def backtest_fn(symbol: str, klines, params: dict, **kwargs):
            tp_profile = build_asset_tp_profile(symbol)
            capital_per_coin = float(current.get("total_budget") or 10000.0) / max(1, len(universe))
            base_usd = capital_per_coin * float(current.get("base_position_pct") or 0.22)
            addon_total = capital_per_coin * sum(
                float(current.get(key) or 0.0) for key in ("addon1_pct", "addon2_pct", "addon3_pct")
            )
            effective_base_pct = (
                (base_usd + addon_total) / capital_per_coin
                if capital_per_coin > 0
                else float(current.get("base_position_pct") or 0.22)
            )

            bt_module = sys.modules.get("v15_backtest")
            old_floor = getattr(bt_module, "_elder_ray_floor", 0.9)
            old_ceil = getattr(bt_module, "_elder_ray_ceil", 1.5)
            if bt_module is not None:
                bt_module._elder_ray_floor = float(params.get("elder_ray_floor", old_floor))
                bt_module._elder_ray_ceil = float(params.get("elder_ray_ceil", old_ceil))
            try:
                return bt_run(
                    coin=symbol,
                    klines=klines,
                    initial_capital=capital_per_coin,
                    base_position_pct=effective_base_pct,
                    confidence_threshold=0,
                    long_only=True,
                    position_tf="4h",
                    tp_profile=tp_profile,
                    apply_signal_vol_to_levels=False,
                    trend_filter_mode=current.get("trend_filter_mode", "none"),
                    trend_filter_period=current.get("trend_filter_period", 60),
                    use_trailing_tp=True,
                    trailing_atr_mult=float(params.get("trailing_atr_mult", 1.0)),
                    trailing_start_pct_of_tp=float(params.get("trailing_start_ratio", 0.8)),
                    btc_windvane_confirm_days=int(params.get("btc_windvane_confirm_days", 3)),
                    max_base_holding_hours=float(params.get("max_base_holding_hours", 29.9)),
                    max_post_addon_hours=float(params.get("max_post_addon_hours", 37.7)),
                    golden_window_hours=float(params.get("golden_window_hours", 11.1)),
                    regime_cooldown_bars=int(params.get("regime_cooldown_bars", 0)),
                    **kwargs,
                )
            finally:
                if bt_module is not None:
                    bt_module._elder_ray_floor = old_floor
                    bt_module._elder_ray_ceil = old_ceil

        return cell_adapter.execute_profile_matrix(
            universe,
            champion_params=champion,
            candidate_params=candidate_effective,
            market_data_provider=market_data_provider,
            backtest_fn=backtest_fn,
            profiles=profiles,
            max_addons=max_addons,
            asset_resolver=canonical_asset_class,
            parameter_grid=validation_grid,
            wf_config=wf_config,
            progress_callback=progress_callback,
            leverage=audit_leverage,
        )

    def run_weekly(
        self,
        coins=None,
        *,
        cell_reports: dict | None = None,
        candidate_params: dict | None = None,
        optimization_runner=None,
        cell_runner=None,
        matrix_summary: dict | None = None,
        release_store=None,
        risk_types=gov.DEFAULT_RISK_TYPES,
        strategy_ids=gov.DEFAULT_STRATEGY_IDS,
        profiles=gov.DEFAULT_LAYER_PROFILES,
        now: datetime | None = None,
        publish_enabled: bool = False,
    ) -> dict:
        """周度寻优入口。

        ``cell_runner`` 通常由 CLI 注入 ``self.run_segmented_matrix``；单元测试可
        注入 fake 或直接传 ``cell_reports``。未提供分格证据时门禁 fail-closed。
        """

        now = now or datetime.now(timezone.utc)
        manifest = self.build_optimizer_universe(coins)
        optimization_result = None
        optimization_error = None

        if manifest.get("allowed"):
            if optimization_runner is None:
                optimization_runner = lambda coins: self.run_optimization(  # noqa: E731
                    coins, apply=False
                )
            try:
                optimization_result = optimization_runner(manifest["universe"])
            except Exception as exc:
                optimization_error = f"{type(exc).__name__}: {exc}"
            if candidate_params is None and isinstance(optimization_result, dict):
                raw_best = optimization_result.get("best_params") or {}
                candidate_params = {
                    key: value for key, value in raw_best.items() if key in gov.PARAM_BOUNDS
                }

        cell_run_error = None
        if (
            cell_reports is None
            and cell_runner is not None
            and manifest.get("allowed")
            and candidate_params
        ):
            try:
                matrix_output = cell_runner(
                    manifest["universe"],
                    candidate_params,
                    profiles=profiles,
                )
                if isinstance(matrix_output, tuple) and len(matrix_output) == 2:
                    matrix_runs, cell_reports = matrix_output
                else:
                    matrix_runs, cell_reports = [], matrix_output
                matrix_summary = {
                    "run_count": len(matrix_runs or []),
                    "error_runs": sum(
                        1
                        for run in (matrix_runs or [])
                        if isinstance(run, dict)
                        and (run.get("execution_error") or run.get("data_error"))
                    ),
                }
            except Exception as exc:
                cell_run_error = f"{type(exc).__name__}: {exc}"
                cell_reports = {}

        report_core = {
            "schema": gov.REPORT_SCHEMA,
            "report_type": "weekly_strategy_optimization",
            "report_date": now.isoformat(),
            "universe_manifest": manifest,
            "cell_reports": cell_reports or {},
            "matrix_summary": matrix_summary,
            "cell_run_error": cell_run_error,
            "optimization_result": optimization_result,
            "optimization_error": optimization_error,
            "publish_enabled": bool(publish_enabled),
            "activation_policy": (
                "gate_then_authorized_versioned_atomic_publish_with_rollback"
                if publish_enabled
                else "report_only_until_explicit_authorization"
            ),
            "activation_mode": "restart_required_v1",
        }
        report_hash = gov._canonical_hash(report_core)
        gate = self.build_weekly_gate(
            universe_manifest=manifest,
            candidate_params=candidate_params,
            cell_reports=cell_reports or {},
            report_hash=report_hash,
            risk_types=risk_types,
            strategy_ids=strategy_ids,
            profiles=profiles,
        )

        timestamp = now.strftime("%Y%m%d")
        report_file = ARTIFACTS_DIR / f"weekly_optimizer_report_{timestamp}.json"
        release_info = None
        published = False
        publish_error = None
        publish_skipped_reason = None

        if not gate.get("approved"):
            publish_skipped_reason = "GATE_NOT_APPROVED"
        elif not publish_enabled:
            publish_skipped_reason = "PUBLISH_DISABLED_REPORT_ONLY"
        else:
            store = release_store or gov.ParameterReleaseStore()
            try:
                release_info = store.publish(
                    candidate_params=candidate_params or {},
                    gate_decision=gate,
                    universe_manifest=manifest,
                    report=report_core,
                    source_report_path=report_file,
                    published_at=now.isoformat(),
                    score=float((optimization_result or {}).get("best_score") or 0.0),
                )
                published = True
            except Exception as exc:  # 发布失败不能让周报落盘失败
                publish_error = str(exc)
                publish_skipped_reason = "PUBLISH_ERROR"

        report = {
            **report_core,
            "report_hash": report_hash,
            "gate_decision": gate,
            "champion_params": self._optimizer_champion_params(),
            "candidate_params": candidate_params,
            "published": published,
            "publish_enabled": bool(publish_enabled),
            "publish_skipped_reason": publish_skipped_reason,
            "publish_error": publish_error,
            "release": release_info,
        }

        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        latest_file = ARTIFACTS_DIR / "latest_weekly_optimizer_report.json"
        report_file.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        latest_file.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        return report

    # ── 回测引擎 ──────────────────────────────────────────────────────────

    def run_backtest(self, coins=None) -> dict:
        """运行回测，统计各层加仓的触发频率和收益特征"""
        coins = coins or get_config_list("V15_COINS", ["BTC", "ETH", "SOL", "ARB", "OP"])

        try:
            core_path = str(STRATEGY_DIR / "core")
            if core_path not in sys.path:
                sys.path.insert(0, core_path)
            from v15_backtest import fetch_klines
            from v15_backtest import run_backtest as bt_run
        except ImportError as e:
            return {"error": f"无法导入回测模块: {e}"}

        params = self._current_params()

        level_stats = {
            1: {"count": 0, "total_pnl": 0, "wins": 0, "losses": 0},
            2: {"count": 0, "total_pnl": 0, "wins": 0, "losses": 0},
            3: {"count": 0, "total_pnl": 0, "wins": 0, "losses": 0},
            4: {"count": 0, "total_pnl": 0, "wins": 0, "losses": 0},
        }

        coin_results = {}
        total_trades = 0

        for coin in coins:
            klines = fetch_klines(coin, "4h", 1500)
            if not klines or len(klines) < 200:
                continue

            tp_profile = build_asset_tp_profile(coin)
            capital_per_coin = params["total_budget"] / len(coins)
            base_usd = capital_per_coin * params["base_position_pct"]
            addon_total = capital_per_coin * (
                params["addon1_pct"] + params["addon2_pct"] + params["addon3_pct"]
            )
            effective_base_pct = (base_usd + addon_total) / capital_per_coin

            result = bt_run(
                coin=coin,
                klines=klines,
                initial_capital=capital_per_coin,
                base_position_pct=effective_base_pct,
                max_addons=3,
                confidence_threshold=0,
                long_only=True,
                position_tf="4h",
                tp_profile=tp_profile,
                apply_signal_vol_to_levels=False,
                trend_filter_mode=params["trend_filter_mode"],
                trend_filter_period=params["trend_filter_period"],
            )

            if "error" in result:
                continue

            m = result["metrics"]
            coin_results[coin] = {
                "total_return_pct": m.get("total_return_pct", 0),
                "max_drawdown_pct": m.get("max_drawdown_pct", 0),
                "sharpe_ratio": m.get("sharpe_ratio", 0),
                "win_rate": m.get("win_rate", 0),
                "total_trades": m.get("total_trades", 0),
                "level_distribution": m.get("level_distribution", {}),
            }
            total_trades += m.get("total_trades", 0)

            for trade in result.get("trades", []):
                level = trade.get("levels_used", 1)
                pnl = trade.get("pnl_pct", 0)
                level_stats[level]["count"] += 1
                level_stats[level]["total_pnl"] += pnl
                if pnl > 0:
                    level_stats[level]["wins"] += 1
                else:
                    level_stats[level]["losses"] += 1

        backtest_result = {
            "level_stats": level_stats,
            "total_trades": total_trades,
            "coin_results": coin_results,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        self.state["last_backtest"] = backtest_result
        self._save_state()

        return backtest_result

    # ── 趋势过滤器 ────────────────────────────────────────────────────────

    def check_trend(self, coin: str) -> dict:
        """检查某币种的三屏趋势过滤状态"""
        try:
            from strategy_params import check_trend_filter
        except ImportError:
            sys.path.insert(0, str(BASE_DIR))
            from strategy_params import check_trend_filter

        try:
            core_path = str(STRATEGY_DIR / "core")
            if core_path not in sys.path:
                sys.path.insert(0, core_path)
            from v15_backtest import fetch_klines
        except ImportError as e:
            return {"error": f"无法导入回测模块: {e}"}

        params = self._current_params()

        daily_klines = fetch_klines(coin, "1d", 400)
        weekly_klines = fetch_klines(coin, "1w", 200)

        if not daily_klines or not weekly_klines:
            return {"error": f"无法获取{coin}的日线/周线数据"}

        current_price = float(daily_klines[-1]["c"])

        result = check_trend_filter(
            current_price,
            daily_klines,
            weekly_klines,
            mode=params["trend_filter_mode"],
            period=params["trend_filter_period"],
        )

        result["coin"] = coin
        result["current_price"] = current_price
        return result

    def check_trend_batch(self, coins=None) -> dict:
        """批量检查趋势过滤状态"""
        coins = coins or get_config_list("V15_COINS", ["BTC", "ETH", "SOL"])
        results = {}
        for coin in coins:
            results[coin] = self.check_trend(coin)
        return results

    # ── 贝叶斯优化 ────────────────────────────────────────────────────────

    def run_optimization(
        self,
        coins=None,
        init_points=5,
        iterations=20,
        apply: bool = False,
    ) -> dict:
        """运行贝叶斯参数优化。

        默认 ``apply=False``：只记录提案与历史，不覆盖当前生效参数，也不写
        ``.env.v15``。显式 ``apply=True`` 才沿用旧的自动写配置行为。

        流程：
        1. 先运行回测，获取各层收益特征
        2. 基于回测数据运行贝叶斯优化
        3. 按 apply 决定是否更新当前参数和配置文件
        """
        coins = coins or ["BTC", "ETH", "SOL", "ARB", "OP"]

        print("阶段1: 运行回测，收集各层收益特征...")
        backtest = self.run_backtest(coins)
        if "error" in backtest:
            return backtest

        print("阶段2: 运行三轮反馈迭代优化...")
        try:
            from bayesian_optimizer import V15CapitalOptimizer
        except ImportError as e:
            return {"error": f"无法导入优化器: {e}"}

        optimizer = V15CapitalOptimizer(coins=coins, initial_capital=10000.0)
        champion_params = self._optimizer_champion_params()
        weekly_search_space = self.apply_weekly_search_bounds(
            optimizer,
            champion_params=champion_params,
        )
        best_params, round_results = optimizer.iterate_optimize(
            rounds=3,
            init_points=init_points,
            n_iter=iterations,
            save=True,
        )

        print("阶段3: 保存优化提案" + ("并更新配置..." if apply else "（仅报告，不写配置）..."))
        normalized_best_params = self._normalize_current_params(best_params)
        timestamp = datetime.now(timezone.utc).isoformat()

        # 报告模式下 current_params 仍代表当前/配置基线；优化结果作为提案单独保存。
        self.state["last_proposed_params"] = normalized_best_params
        if apply:
            self.state["current_params"] = normalized_best_params

        self.state["last_optimization"] = {
            "timestamp": timestamp,
            "best_score": optimizer.best_score,
            "coins": coins,
            "init_points": init_points,
            "iterations": iterations,
            "mode": "three_round_iterative",
            "rounds": len(round_results),
            "applied": apply,
            "weekly_search_space": {
                key: list(bounds) for key, bounds in weekly_search_space.items()
            },
        }
        self.state["optimization_count"] = self.state.get("optimization_count", 0) + 1
        self._save_state()

        if apply:
            self._update_config_file(normalized_best_params)

        self._append_optimization_history(
            {
                "timestamp": timestamp,
                "params": normalized_best_params,
                "applied": apply,
                "best_score": optimizer.best_score,
                "mode": "three_round_iterative",
                "weekly_search_space": {
                    key: list(bounds) for key, bounds in weekly_search_space.items()
                },
                "round_results": round_results,
                "backtest_summary": {
                    "total_trades": backtest.get("total_trades", 0),
                    "level_stats": backtest.get("level_stats", {}),
                },
            }
        )

        return {
            "best_params": normalized_best_params,
            "best_score": optimizer.best_score,
            "applied": apply,
            "config_applied": apply,
            "apply_mode": "config_write" if apply else "report_only",
            "rounds": len(round_results),
            "weekly_search_space": {
                key: list(bounds) for key, bounds in weekly_search_space.items()
            },
            "round_results": round_results,
            "backtest_summary": {
                "total_trades": backtest.get("total_trades", 0),
                "level_stats": backtest.get("level_stats", {}),
            },
        }

    def _update_config_file(self, params: dict):
        """更新 .env.v15 配置文件中的参数"""
        if not CONFIG_FILE.exists():
            return

        content = CONFIG_FILE.read_text()
        replacements = {
            "BASE_POSITION_PCT": f'{params["base_position_pct"]}',
            "LEVERAGE": f'{params["leverage"]}',
            "ADDON1_PCT": f'{params["addon1_pct"]}',
            "ADDON2_PCT": f'{params["addon2_pct"]}',
            "ADDON3_PCT": f'{params["addon3_pct"]}',
            "MAX_CONCURRENT_POSITIONS": str(params["max_concurrent_positions"]),
            "TREND_FILTER_MODE": params.get("trend_filter_mode", "none"),
            "TREND_FILTER_PERIOD": str(params.get("trend_filter_period", 200)),
            "V15_MAX_BASE_HOLDING_HOURS": str(params.get("max_base_holding_hours", 48.0)),
            "V15_MAX_POST_ADDON_HOURS": str(params.get("max_post_addon_hours", 24.0)),
            "V15_GOLDEN_WINDOW_HOURS": str(params.get("golden_window_hours", 12.0)),
        }

        for key, val in replacements.items():
            lines = content.split("\n")
            for i, line in enumerate(lines):
                if line.strip().startswith(f"{key}="):
                    lines[i] = f"{key}={val}"
                    break
            content = "\n".join(lines)

        CONFIG_FILE.write_text(content)

    def _append_optimization_history(self, entry: dict):
        """追加优化历史记录"""
        history = []
        if OPTIMIZATION_HISTORY.exists():
            try:
                history = json.loads(OPTIMIZATION_HISTORY.read_text())
            except:  # noqa: E722
                pass
        history.append(entry)
        if len(history) > 50:
            history = history[-50:]
        OPTIMIZATION_HISTORY.write_text(json.dumps(history, indent=2, ensure_ascii=False))

    # ── 资金管理状态 ──────────────────────────────────────────────────────

    def get_status(self) -> dict:
        """获取资金管理整体状态"""
        params = self._current_params()

        base_usd = params["total_budget"] * params["base_position_pct"]
        addon1_usd = params["total_budget"] * params["addon1_pct"]
        addon2_usd = params["total_budget"] * params["addon2_pct"]
        addon3_usd = params["total_budget"] * params["addon3_pct"]
        total_per_position = base_usd + addon1_usd + addon2_usd + addon3_usd

        try:
            from capital_manager import calculate_capital_allocation

            capital_status = calculate_capital_allocation()
        except Exception:
            capital_status = None

        return {
            "strategy": "底仓现货思维 + 黑天鹅加仓 + 三屏趋势过滤",
            "params": params,
            "capital_allocation": {
                "base_usd": round(base_usd, 2),
                "addon1_usd": round(addon1_usd, 2),
                "addon2_usd": round(addon2_usd, 2),
                "addon3_usd": round(addon3_usd, 2),
                "total_per_position": round(total_per_position, 2),
                "addon_total": round(addon1_usd + addon2_usd + addon3_usd, 2),
            },
            "holding_time": {
                "max_base_holding_hours": params.get("max_base_holding_hours", 48.0),
                "max_post_addon_hours": params.get("max_post_addon_hours", 24.0),
                "golden_window_hours": params.get("golden_window_hours", 12.0),
            },
            "leverage_exposure": f'{params["base_position_pct"] * params["leverage"] * 100:.0f}% 现货敞口',
            "last_optimization": self.state.get("last_optimization"),
            "last_backtest": (
                self.state.get("last_backtest", {}).get("timestamp")
                if self.state.get("last_backtest")
                else None
            ),
            "optimization_count": self.state.get("optimization_count", 0),
            "live_capital": capital_status,
        }

    def check_open_permission(self, coin: str) -> dict:
        """综合检查某币种是否允许开仓（资金+趋势+止损）"""
        result = {
            "coin": coin,
            "allowed": True,
            "reasons": [],
            "checks": {},
        }

        # 1. 趋势过滤检查
        trend = self.check_trend(coin)
        result["checks"]["trend_filter"] = trend
        if trend.get("blocked", False):
            result["allowed"] = False
            result["reasons"].append(f"趋势过滤: {trend.get('reason', '')}")

        # 2. 资金检查
        try:
            from capital_manager import calculate_capital_allocation

            cap = calculate_capital_allocation()
            result["checks"]["capital"] = {
                "can_open": cap.get("can_open_new", False),
                "available_balance": cap.get("available_balance", 0),
                "risk_level": cap.get("risk_level", "UNKNOWN"),
            }
            if not cap.get("can_open_new", False):
                result["allowed"] = False
                result["reasons"].append(f"资金不足: 余额${cap.get('available_balance', 0):.2f}")
        except Exception as e:
            result["checks"]["capital"] = {"error": str(e)}

        # 3. 策略参数检查（MA200止损）
        try:
            from strategy_params import get_coin_strategy_params

            params = get_coin_strategy_params(coin, "LONG")
            sl = params.get("stop_loss", {})
            result["checks"]["stop_loss"] = {
                "triggered": sl.get("triggered", False),
                "type": sl.get("type", ""),
            }
            if sl.get("triggered", False):
                result["allowed"] = False
                result["reasons"].append(f"MA200止损: {sl.get('type', '')}")
        except Exception as e:
            result["checks"]["stop_loss"] = {"error": str(e)}

        return result

    # ── 月度运行 ──────────────────────────────────────────────────────────

    def run_monthly(self, coins=None, apply: bool = False) -> dict:
        """月度运行入口：完整的三轮反馈优化流程。

        默认只生成报告并通过监控系统通知，不更新配置；显式 apply=True
        才写回 .env.v15（保留给人工/明确授权的执行入口）。

        流程：
        1. 回测（统计各层收益特征 + 基线数据）
        2. 趋势过滤分析（当前各币种趋势状态）
        3. 三轮反馈迭代优化（回测→贝叶斯优化→回测验证，三轮收敛）
        4. 生成报告并通知；apply 模式才更新配置文件
        """
        mode_label = "参数写入模式" if apply else "仅报告模式（不写配置）"
        print(f"\n{'='*70}")
        print(f"  资金管理引擎 - 月度运行（三轮反馈优化 · {mode_label}）")
        print(f"  时间: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
        print(f"{'='*70}\n")

        coins = coins or ["BTC", "ETH", "SOL", "ARB", "OP"]

        # 阶段1: 回测
        print("[1/4] 运行回测...")
        backtest = self.run_backtest(coins)

        # 阶段2: 趋势分析
        print("\n[2/4] 趋势过滤分析...")
        trend_status = self.check_trend_batch(coins)
        for coin, ts in trend_status.items():
            if "error" not in ts:
                print(
                    f"  {coin}: {'blocked' if ts.get('blocked') else 'allowed'} - {ts.get('reason', '')}"
                )

        # 阶段3: 贝叶斯优化
        print("\n[3/4] 贝叶斯参数优化...")
        opt_result = self.run_optimization(coins, init_points=5, iterations=20, apply=apply)

        # 阶段4: 生成报告
        print("\n[4/4] 生成月度报告...")
        report = self._generate_monthly_report(
            backtest,
            trend_status,
            opt_result,
            apply=apply,
            coins=coins,
        )

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d")
        report_file = ARTIFACTS_DIR / f"monthly_report_{timestamp}.json"
        latest_file = ARTIFACTS_DIR / "latest_monthly_report.json"
        report_text = format_monthly_report(report, str(report_file))
        report["summary_text"] = report_text

        report_file.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        latest_file.write_text(json.dumps(report, indent=2, ensure_ascii=False))

        notification_ok = notify_monthly_report(report, str(report_file))
        report["monitor_notification_sent"] = notification_ok
        # 通知结果回写一次，便于排查监控接收器是否可用。
        report_file.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        latest_file.write_text(json.dumps(report, indent=2, ensure_ascii=False))

        print(f"\n  月度报告已保存: {report_file}")
        print(f"  监控通知: {'已发送' if notification_ok else '发送失败（报告已落盘）'}")
        print(f"{'='*70}\n")

        return report

    def _generate_monthly_report(self, backtest, trend_status, opt_result, apply=False, coins=None):
        params = self._current_params()
        proposed_params = opt_result.get("best_params", params)

        return {
            "report_date": datetime.now(timezone.utc).isoformat(),
            "coins": coins or [],
            "apply_mode": "config_write" if apply else "report_only",
            "config_applied": bool(apply and opt_result.get("config_applied", apply)),
            "risk_evaluator": {
                "status": "not_connected",
                "framework_stage": "design",
                "note": (
                    "风险评估器/分策略框架尚未接入；本次优化结果仅为单策略参数提案，"
                    "未自动写回 .env.v15，也不改变持仓或订单。"
                ),
                "future_contract": {
                    "strategy_profiles": "风险评估器输出的策略分层/风险预算/约束",
                    "optimizer_inputs": "按 strategy_id 注入币池、TP/加仓/杠杆/最大持仓与回撤约束",
                    "output": "每个策略 profile 一份可审计提案报告，仍需人工或授权后应用",
                },
            },
            "strategy": "底仓现货思维 + 黑天鹅加仓 + 三屏趋势过滤",
            "backtest_summary": {
                "total_trades": backtest.get("total_trades", 0),
                "level_stats": backtest.get("level_stats", {}),
                "coin_results": backtest.get("coin_results", {}),
            },
            "trend_status": trend_status,
            "optimization_result": {
                "best_params": proposed_params,
                "best_score": opt_result.get("best_score", 0),
                "applied": opt_result.get("applied", apply),
                "error": opt_result.get("error"),
            },
            "current_params": params,
            "proposed_params": proposed_params,
            "capital_allocation": {
                "base_pct": params["base_position_pct"],
                "leverage": params["leverage"],
                "addon1_pct": params["addon1_pct"],
                "addon2_pct": params["addon2_pct"],
                "addon3_pct": params["addon3_pct"],
                "max_positions": params["max_concurrent_positions"],
                "max_base_holding_hours": params.get("max_base_holding_hours", 48.0),
                "max_post_addon_hours": params.get("max_post_addon_hours", 24.0),
                "golden_window_hours": params.get("golden_window_hours", 12.0),
            },
        }

    def should_run_monthly(self) -> bool:
        """检查是否应该运行月度优化（每月1号运行）"""
        now = datetime.now(timezone.utc)
        last_opt = self.state.get("last_optimization")

        if now.day != 1:
            return False

        if last_opt:
            last_date = last_opt.get("timestamp", "")[:10]
            today_str = now.strftime("%Y-%m-%d")
            if last_date == today_str:
                return False

        return True


# ── HTTP API 服务 ────────────────────────────────────────────────────────


class CapitalManagerAPI(BaseHTTPRequestHandler):
    """HTTP API 处理器"""

    engine = None

    def _send_json(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(data, indent=2, ensure_ascii=False).encode())

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/status":
            self._send_json(self.engine.get_status())

        elif path == "/params":
            params = self.engine._current_params()
            self._send_json(params)

        elif path.startswith("/trend/"):
            coin = path.split("/trend/")[-1].upper()
            self._send_json(self.engine.check_trend(coin))

        elif path.startswith("/check/"):
            coin = path.split("/check/")[-1].upper()
            self._send_json(self.engine.check_open_permission(coin))

        elif path == "/history":
            if OPTIMIZATION_HISTORY.exists():
                self._send_json(json.loads(OPTIMIZATION_HISTORY.read_text()))
            else:
                self._send_json([])

        else:
            self._send_json(
                {
                    "error": "unknown endpoint",
                    "endpoints": [
                        "/status",
                        "/params",
                        "/trend/<coin>",
                        "/check/<coin>",
                        "/history",
                    ],
                },
                404,
            )

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/optimize":
            self._send_json({"message": "优化已启动，请稍后查看 /status"})
            threading.Thread(target=self.engine.run_optimization, daemon=True).start()
        else:
            self._send_json({"error": "unknown endpoint"}, 404)

    def log_message(self, format, *args):
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{ts}] {args[0]}")


# ── CLI 入口 ─────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(description="资金管理引擎 - 马丁策略统一资金管理")
    parser.add_argument(
        "mode", choices=["monthly", "status", "trend", "check", "api", "backtest"], help="运行模式"
    )
    parser.add_argument("--coin", type=str, default=None, help="币种（trend/check模式）")
    parser.add_argument("--coins", nargs="+", default=None, help="币种列表")
    parser.add_argument("--port", type=int, default=8770, help="API端口")
    parser.add_argument("--init-points", type=int, default=5, help="贝叶斯优化初始点数")
    parser.add_argument("--iterations", type=int, default=20, help="贝叶斯优化迭代次数")
    args = parser.parse_args()

    engine = CapitalManagerEngine()

    if args.mode == "monthly":
        result = engine.run_monthly(args.coins)
        print(json.dumps(result, indent=2, ensure_ascii=False))

    elif args.mode == "status":
        status = engine.get_status()
        print(json.dumps(status, indent=2, ensure_ascii=False))

    elif args.mode == "trend":
        if args.coin:
            result = engine.check_trend(args.coin.upper())
        else:
            result = engine.check_trend_batch(args.coins)
        print(json.dumps(result, indent=2, ensure_ascii=False))

    elif args.mode == "check":
        if not args.coin:
            print("请指定 --coin 参数")
            sys.exit(1)
        result = engine.check_open_permission(args.coin.upper())
        print(json.dumps(result, indent=2, ensure_ascii=False))

    elif args.mode == "backtest":
        result = engine.run_backtest(args.coins)
        print(json.dumps(result, indent=2, ensure_ascii=False))

    elif args.mode == "api":
        CapitalManagerAPI.engine = engine
        server = HTTPServer(("0.0.0.0", args.port), CapitalManagerAPI)
        print(f"资金管理API服务启动: http://localhost:{args.port}")
        print("  GET  /status          - 资金管理状态")
        print("  GET  /params          - 当前最优参数")
        print("  GET  /trend/<coin>    - 趋势过滤状态")
        print("  GET  /check/<coin>    - 开仓许可检查")
        print("  GET  /history         - 优化历史")
        print("  POST /optimize        - 触发手动优化")
        server.serve_forever()


if __name__ == "__main__":
    main()
