"""只读全币风险体检（risk-doctor）。

职责：
- 复用风险评估器、6T 契约客户端、风险策略层和 release 执行层；
- 即使全局槽位已满、交易器未进入开仓风险上下文，也产出每币证据；
- 只写 ``data/risk_doctor/`` 下的自有快照，不写 v15_state、不下单、不改参数。

API 应调用 :func:`evaluate_coin_risk_snapshot` 纯评估函数，不应调用
:func:`run_risk_doctor` / 文件清理逻辑。
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from asset_budget_policy import (
    DEFAULT_BUDGET_LEADERS,
    aggregate_leader_risks,
    parse_class_value_map,
    resolve_asset_class,
)
from cycle_assessment_client import load_cycle_assessment, summarize_cycle
from martin_risk_evaluator import evaluate_risk_bundle, load_risk_evaluator_config
from martin_risk_policy import resolve_entry_policy
from release_execution_policy import (
    evaluate_live_release,
    normalize_execution_mode,
    read_active_risk_params,
)
from release_mode_shadow import ReleaseModeShadowResolver
from token_pool_loader import load_allowlist, load_coins_with_override

SCHEMA = "v15_risk_doctor_snapshot.v1"
BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
DOCTOR_DIR = DATA_DIR / "risk_doctor"
STATE_FILE = DATA_DIR / "v15_state.json"
DEFAULT_ALLOCATION_FILE = DATA_DIR / "risk_replay" / "release_mode_allocation.json"
DEFAULT_ACTIVE_PARAMS_FILE = DATA_DIR / "bayesian_opt" / "active_params.json"
DEFAULT_RETENTION = 24
DEFAULT_PROFILE = "normalized"

_CANDLE_PROVIDER = Callable[[str], Mapping[str, Any]]


def _now_ms() -> int:
    return int(time.time() * 1000)


def _iso_utc(ms: Optional[int]) -> Optional[str]:
    if not ms:
        return None
    return (
        datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    )


def _env_bool(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    return str(value)


def build_public_market_client() -> Any:
    """构造仅用于公共行情读取的 OKX client；不调用交易接口。"""

    try:
        from config_loader import load_config

        load_config("v15")
    except Exception:
        # 独立 CLI/systemd 已通过 EnvironmentFile 注入变量；本地缺配置文件时仍可读公共行情。
        pass

    from okx_client import OKXSimulatedClient

    return OKXSimulatedClient(
        config={
            "api_key": os.getenv("OKX_API_KEY", ""),
            "secret_key": os.getenv("OKX_SECRET_KEY", ""),
            "passphrase": os.getenv("OKX_PASSPHRASE", ""),
            "simulated": False,
            "dry_run": False,
            "base_url": "https://www.okx.com",
            "default_inst_id": "BTC-USDT-SWAP",
        }
    )


def fetch_market_bundle(client: Any, coin: str) -> dict[str, Any]:
    """拉取个币日/周 K 与 Index bundle；供评估器使用。"""

    from okx_market_data import fetch_risk_index_candle_bundle
    from strategy_params import fetch_daily_klines, fetch_weekly_klines
    from symbol_mapper import to_swap

    cfg = load_risk_evaluator_config()
    inst_id = to_swap(coin)
    daily = fetch_daily_klines(client, inst_id, 251) or []
    weekly = fetch_weekly_klines(client, inst_id, 201) or []
    index_bundle = fetch_risk_index_candle_bundle(
        coin,
        swap_daily=daily,
        swap_weekly=weekly,
        range_window_bars=cfg.range_window_bars,
        daily_lookback=cfg.daily_lookback,
        min_weekly_bars=cfg.min_weekly_bars,
    )
    return {
        "daily_candles": daily,
        "weekly_candles": weekly,
        "index_daily_candles": index_bundle.get("index_daily_candles"),
        "index_weekly_candles": index_bundle.get("index_weekly_candles"),
        "index_bundle": index_bundle,
    }


def _load_position_coins(state_file: Path) -> list[str]:
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
        positions = state.get("positions") if isinstance(state, Mapping) else None
        if isinstance(positions, Mapping):
            return [str(c).strip().upper() for c in positions.keys() if str(c).strip()]
    except (OSError, ValueError, TypeError):
        pass
    return []


def resolve_doctor_coins(
    cli_coins: Optional[Sequence[str]] = None,
    *,
    state_file: Path = STATE_FILE,
) -> list[str]:
    """CLI 指定币优先；默认使用启用币集合（白名单/动态池）并并入持仓币。"""

    if cli_coins:
        coins = [str(c).strip().upper() for c in cli_coins if str(c).strip()]
        return list(dict.fromkeys(coins))

    allowlist = load_allowlist()
    if allowlist:
        coins = list(allowlist)
    else:
        coins = load_coins_with_override(
            "V15_COINS",
            ["BTC", "ETH", "SOL", "ARB", "OP", "UNI", "HYPE", "OKB"],
        )
    coins.extend(_load_position_coins(state_file))
    return list(dict.fromkeys(str(c).strip().upper() for c in coins if str(c).strip()))


def load_macro_class_from_state(
    asset_class: str, *, state_file: Path = STATE_FILE
) -> dict[str, Any] | None:
    """从交易器最近一次 class_policy_snapshot 读取类别观测（API 不主动评估龙头）。"""

    try:
        state = json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    snapshot = state.get("class_policy_snapshot") if isinstance(state, Mapping) else None
    if not isinstance(snapshot, Mapping):
        return None
    classes = snapshot.get("classes")
    if not isinstance(classes, Mapping):
        return None
    klass = str(asset_class or "").strip().lower()
    row = classes.get(klass)
    if not isinstance(row, Mapping):
        return None
    result = dict(row)
    result["snapshot_evaluated_at_ms"] = snapshot.get("evaluated_at_ms")
    return result


_CONTEXT_CACHE_LOCK = threading.Lock()


def get_risk_context(
    coin: str,
    *,
    allowed_coins: Optional[Sequence[str]] = None,
    candle_provider: Optional[_CANDLE_PROVIDER] = None,
    client: Any = None,
    state_file: Path = STATE_FILE,
    cycle_file: str | Path | None = None,
    allocation_file: str | Path = DEFAULT_ALLOCATION_FILE,
    ttl_sec: int = 60,
    now_ms: Optional[int] = None,
    cache: Optional[dict[str, tuple[int, dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """供 HTTP API 调用的只读单币上下文；带进程内 TTL 与币种范围校验。

    该函数不写 risk-doctor 快照文件；``cache`` 可由测试注入。
    """

    symbol = str(coin or "").strip().upper()
    scope = (
        list(allowed_coins)
        if allowed_coins is not None
        else resolve_doctor_coins(state_file=state_file)
    )
    scope_set = {str(item).strip().upper() for item in scope if str(item).strip()}
    if symbol not in scope_set:
        raise ValueError(f"COIN_NOT_IN_SCOPE: {symbol}")

    ts = int(now_ms or _now_ms())
    cache_map = cache if cache is not None else _CONTEXT_CACHE
    with _CONTEXT_CACHE_LOCK:
        cached = cache_map.get(symbol)
        if cached and ts - int(cached[0]) <= max(0, int(ttl_sec)) * 1000:
            return cached[1]

    if candle_provider is None:
        market_client = client if client is not None else build_public_market_client()

        def candle_provider(item: str) -> Mapping[str, Any]:
            return fetch_market_bundle(market_client, item)

    assert candle_provider is not None
    klass = resolve_asset_class(symbol)
    bundle = candle_provider(symbol)
    macro_class = load_macro_class_from_state(klass, state_file=state_file)
    cycle_loaded = load_cycle_assessment(cycle_file)
    resolver = ReleaseModeShadowResolver(Path(allocation_file).expanduser())
    context = evaluate_coin_risk_snapshot(
        symbol,
        candle_bundle=bundle,
        as_of_ms=ts,
        cycle_loaded=cycle_loaded,
        allocation_resolver=resolver,
        macro_class=macro_class,
        asset_class=klass,
    )

    with _CONTEXT_CACHE_LOCK:
        cache_map[symbol] = (ts, context)
        # 简单容量上限：淘汰最旧的 16 个币，避免 API 长期运行时缓存无界增长。
        if len(cache_map) > 64:
            oldest = sorted(cache_map.items(), key=lambda kv: int(kv[1][0]))[:16]
            for key, _ in oldest:
                cache_map.pop(key, None)
    return context


_CONTEXT_CACHE: dict[str, tuple[int, dict[str, Any]]] = {}


def _load_class_leaders() -> dict[str, str]:
    leaders = dict(DEFAULT_BUDGET_LEADERS)
    leaders.update(parse_class_value_map(os.getenv("V15_BUDGET_LEADERS", "")))
    return leaders


def evaluate_macro_snapshot(
    *,
    candle_provider: _CANDLE_PROVIDER,
    leaders_map: Optional[Mapping[str, str]] = None,
    as_of_ms: Optional[int] = None,
) -> dict[str, Any]:
    """评估 BTC/SPY/商品龙头并聚合类别观测；单类失败隔离。"""

    ts = int(as_of_ms or _now_ms())
    cfg = load_risk_evaluator_config()
    leaders_map = dict(leaders_map or _load_class_leaders())
    classes: dict[str, Any] = {}

    for klass in ("crypto", "us_stock", "commodity"):
        spec = str(leaders_map.get(klass) or "").strip()
        leaders = [item.strip().upper() for item in spec.split("|") if item.strip()]
        results: dict[str, Mapping[str, Any] | None] = {}
        errors: dict[str, str] = {}
        for leader in leaders:
            try:
                bundle = candle_provider(leader)
                risk = evaluate_risk_bundle(
                    leader,
                    daily_candles=bundle.get("daily_candles"),
                    weekly_candles=bundle.get("weekly_candles"),
                    index_daily_candles=bundle.get("index_daily_candles"),
                    index_weekly_candles=bundle.get("index_weekly_candles"),
                    as_of_ms=ts,
                    config=cfg,
                )
                results[leader] = risk
            except Exception as exc:  # 单龙头失败不影响其他龙头/类别
                results[leader] = None
                errors[leader] = str(exc)[:300]

        aggregate = aggregate_leader_risks(results)
        classes[klass] = {
            "leader": spec,
            "leader_errors": errors,
            **aggregate,
        }

    return {
        "evaluated_at_ms": ts,
        "evaluated_at": _iso_utc(ts),
        "classes": classes,
    }


def evaluate_coin_risk_snapshot(
    coin: str,
    *,
    candle_bundle: Optional[Mapping[str, Any]] = None,
    as_of_ms: Optional[int] = None,
    cycle_loaded: Optional[Mapping[str, Any]] = None,
    cycle_file: str | Path | None = None,
    provider_covered: Optional[bool] = None,
    allocation_selection: Optional[Mapping[str, Any]] = None,
    allocation_resolver: Optional[ReleaseModeShadowResolver] = None,
    optimized_risk_params: Optional[Mapping[str, Any]] = None,
    active_params_file: str | Path = DEFAULT_ACTIVE_PARAMS_FILE,
    mode: Optional[str] = None,
    profile: Optional[str] = None,
    data_quality_block: Optional[bool] = None,
    macro_class: Optional[Mapping[str, Any]] = None,
    include_release: bool = True,
    asset_class: Optional[str] = None,
) -> dict[str, Any]:
    """评估单个币的风险参数、策略门禁、6T 状态和 release 参数（无写盘副作用）。"""

    ts = int(as_of_ms or _now_ms())
    symbol = str(coin or "").strip().upper()
    klass = str(asset_class or resolve_asset_class(symbol)).strip().lower()
    cfg = load_risk_evaluator_config()
    bundle = candle_bundle if isinstance(candle_bundle, Mapping) else {}

    risk_params = evaluate_risk_bundle(
        symbol,
        daily_candles=bundle.get("daily_candles"),
        weekly_candles=bundle.get("weekly_candles"),
        index_daily_candles=bundle.get("index_daily_candles"),
        index_weekly_candles=bundle.get("index_weekly_candles"),
        as_of_ms=ts,
        config=cfg,
    )

    loaded = (
        cycle_loaded if isinstance(cycle_loaded, Mapping) else load_cycle_assessment(cycle_file)
    )
    covered_classes = {
        item.strip().lower()
        for item in os.getenv("V15_CYCLE_PROVIDER_CLASSES", "crypto").split(",")
        if item.strip()
    }
    covered = bool(provider_covered) if provider_covered is not None else klass in covered_classes
    cycle_summary = summarize_cycle(
        loaded,
        asset_class=klass,
        direction="LONG",
        provider_covered=covered,
        as_of_ms=ts,
    )

    risk_mode = str(mode or os.getenv("V15_RISK_EVALUATOR_MODE", "shadow") or "shadow").lower()
    profile_name = str(profile or os.getenv("V15_LAYER_PROFILE", DEFAULT_PROFILE))
    if data_quality_block is None:
        data_quality_block = _env_bool("V15_RISK_DATA_QUALITY_BLOCK", True)

    budget_tier = None
    if isinstance(macro_class, Mapping):
        budget_tier = macro_class.get("budget_tier") or macro_class.get("observed_budget_tier")

    decision = resolve_entry_policy(
        direction="LONG",
        mode=risk_mode,
        configured_profile=profile_name,
        risk_params=risk_params,
        asset_class=klass,
        cycle_assessment=(loaded or {}).get("payload") if isinstance(loaded, Mapping) else None,
        cycle_provider_covered=covered,
        class_budget=None,
        budget_tier=budget_tier,
        unknown_policy=os.getenv("V15_RISK_UNKNOWN_POLICY", "defensive"),
        error_policy=os.getenv("V15_RISK_ERROR_POLICY", "defensive"),
        min_drawdown_for_long=float(os.getenv("V15_MIN_DRAWDOWN_FOR_LONG", "0") or 0.0),
        data_quality_block=bool(data_quality_block),
        as_of_ms=ts,
    )

    applied_risk_params = optimized_risk_params
    if applied_risk_params is None:
        applied_risk_params = read_active_risk_params(Path(active_params_file))

    release_layer: dict[str, Any] | None = None
    if include_release:
        selection = allocation_selection
        if selection is None and allocation_resolver is not None:
            selection = allocation_resolver.resolve(symbol, ts)

        execution_mode = normalize_execution_mode(os.getenv("V15_RELEASE_LAYER_MODE", "enforce"))
        if execution_mode == "off":
            release_layer = {
                "execution_mode": execution_mode,
                "enforce": False,
                "allocation": selection,
                "risk_params": applied_risk_params,
                "evaluation": None,
                "execution": None,
            }
        else:
            evaluation = evaluate_live_release(
                coin=symbol,
                direction="LONG",
                daily_candles=bundle.get("daily_candles") or [],
                selected_mode=(
                    (selection or {}).get("mode") if isinstance(selection, Mapping) else None
                ),
                risk_params=applied_risk_params,
                decision_ms=ts,
                asset_class=klass,
            )
            release_layer = {
                "execution_mode": execution_mode,
                "enforce": execution_mode == "enforce",
                "allocation": selection,
                "risk_params": applied_risk_params,
                "evaluation": evaluation,
                "execution": evaluation.get("execution"),
            }

    return {
        "coin": symbol,
        "asset_class": klass,
        "evaluated_at_ms": ts,
        "evaluated_at": _iso_utc(ts),
        "risk_params": risk_params,
        "policy_decision": decision,
        "cycle_assessment": cycle_summary,
        "release_layer": release_layer,
        "applied_risk_params": applied_risk_params,
        "macro_class": macro_class,
        "data_sources": {
            "range_source": risk_params.get("range_source"),
            "anchor_candle_source": risk_params.get("anchor_candle_source"),
            "anchor_status": risk_params.get("anchor_status"),
            "data_quality": risk_params.get("data_quality"),
        },
    }


def _prune_timestamped(output_dir: Path, retention: int) -> None:
    files = sorted(
        output_dir.glob("risk_doctor_*.json"),
        key=lambda p: p.name,
        reverse=True,
    )
    for old in files[max(0, int(retention)) :]:
        try:
            old.unlink()
        except OSError:
            pass


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def run_risk_doctor(
    *,
    coins: Optional[Sequence[str]] = None,
    output_dir: str | Path = DOCTOR_DIR,
    candle_provider: Optional[_CANDLE_PROVIDER] = None,
    client: Any = None,
    cycle_file: str | Path | None = None,
    allocation_file: str | Path = DEFAULT_ALLOCATION_FILE,
    active_params_file: str | Path = DEFAULT_ACTIVE_PARAMS_FILE,
    state_file: Path = STATE_FILE,
    include_macro: bool = True,
    include_release: bool = True,
    as_of_ms: Optional[int] = None,
    retention: int = DEFAULT_RETENTION,
) -> dict[str, Any]:
    """评估全部币并原子写 latest + 时间戳快照；返回快照与输出路径。"""

    ts = int(as_of_ms or _now_ms())
    output_dir = Path(output_dir)
    selected_coins = resolve_doctor_coins(coins, state_file=state_file)

    if candle_provider is None:
        market_client = client if client is not None else build_public_market_client()

        def candle_provider(coin: str) -> Mapping[str, Any]:
            return fetch_market_bundle(market_client, coin)

    assert candle_provider is not None

    cycle_loaded = load_cycle_assessment(cycle_file)
    allocation_path = Path(
        os.getenv("V15_RELEASE_MODE_ALLOCATION_FILE", "") or allocation_file
    ).expanduser()
    allocation_resolver = ReleaseModeShadowResolver(allocation_path)
    optimized_params = read_active_risk_params(Path(active_params_file))

    macro: dict[str, Any] | None = None
    macro_by_class: dict[str, Mapping[str, Any]] = {}
    macro_error: str | None = None
    if include_macro:
        try:
            macro = evaluate_macro_snapshot(candle_provider=candle_provider, as_of_ms=ts)
            macro_by_class = dict((macro.get("classes") or {}).items())
        except Exception as exc:
            macro_error = str(exc)[:400]
            macro = {"error": macro_error, "evaluated_at_ms": ts}

    coin_snapshots: dict[str, Any] = {}
    errors = 0
    blocked = 0
    would_block = 0
    band_counts: dict[str, int] = {}
    cycle_counts: dict[str, int] = {}

    for coin in selected_coins:
        try:
            bundle = candle_provider(coin)
            klass = resolve_asset_class(coin)
            snapshot = evaluate_coin_risk_snapshot(
                coin,
                candle_bundle=bundle,
                as_of_ms=ts,
                cycle_loaded=cycle_loaded,
                allocation_resolver=allocation_resolver,
                optimized_risk_params=optimized_params,
                active_params_file=active_params_file,
                macro_class=macro_by_class.get(klass),
                include_release=include_release,
                asset_class=klass,
            )
            coin_snapshots[coin] = snapshot
            decision = snapshot.get("policy_decision") or {}
            if decision.get("allowed") is False:
                blocked += 1
            if decision.get("would_allow_open") is False or decision.get("would_block"):
                would_block += 1
            band = str((snapshot.get("risk_params") or {}).get("risk_band") or "unknown")
            band_counts[band] = band_counts.get(band, 0) + 1
            cycle_status = str((snapshot.get("cycle_assessment") or {}).get("status") or "unknown")
            cycle_counts[cycle_status] = cycle_counts.get(cycle_status, 0) + 1
        except Exception as exc:
            errors += 1
            coin_snapshots[coin] = {
                "coin": coin,
                "evaluated_at_ms": ts,
                "error": str(exc)[:500],
            }

    payload = {
        "schema": SCHEMA,
        "generated_at_ms": ts,
        "generated_at": _iso_utc(ts),
        "source": "read_only_risk_doctor",
        "mode": os.getenv("V15_RISK_EVALUATOR_MODE", "shadow"),
        "release_mode": normalize_execution_mode(os.getenv("V15_RELEASE_LAYER_MODE", "enforce")),
        "cycle_assessment_file": cycle_loaded.get("path"),
        "allocation_file": str(allocation_path),
        "active_params_file": str(active_params_file),
        "macro": macro,
        "coins": coin_snapshots,
        "errors": {
            coin: data.get("error")
            for coin, data in coin_snapshots.items()
            if isinstance(data, Mapping) and data.get("error")
        },
        "summary": {
            "total": len(selected_coins),
            "evaluated": len(selected_coins) - errors,
            "errors": errors,
            "blocked": blocked,
            "would_block": would_block,
            "risk_bands": band_counts,
            "cycle_statuses": cycle_counts,
            "macro_error": macro_error,
        },
    }

    timestamp_name = f"risk_doctor_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    timestamp_path = output_dir / timestamp_name
    latest_path = output_dir / "latest.json"
    _atomic_write_json(timestamp_path, payload)
    _atomic_write_json(latest_path, payload)
    _prune_timestamped(output_dir, retention)

    return {
        "snapshot": payload,
        "output_path": str(latest_path),
        "timestamp_path": str(timestamp_path),
    }
