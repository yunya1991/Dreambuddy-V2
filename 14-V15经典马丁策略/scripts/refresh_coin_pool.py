#!/usr/bin/env python3
"""V15 动态币池季度刷新器（SPEC-V15-动态币池-季度刷新 §4 / §7）
================================================================

漏斗（顺序固定）::

    R1 宽池 = asset_universe.json → classes.crypto.members
              ∩ is_supported(okx) ∩ is_martin_safe()
    R2 估值 = tier ∈ {L1, L0.5} 且 V ≥ min_v（上游全空则不施加）
    R3 技术 = 阶段 A（影子 <20 交易日）不施加；阶段 B 只用中位数否决
    R4 容量 = (L1 先, V 降序) 取前 pool_max_size
    R5 持仓 = pool = 稳定序(selected ∪ carried_over)，按 members 声明序

硬约束：
- 不 import 40 域代码、不新增 ``sys.path.insert``（B-001 / B-003）；lib 模块按文件路径加载。
- 默认 ``--dry-run``；写盘须在云端且 ``--apply --approved-by <git email>`` 人工确认。
- ``selected[].rank`` 仅供审计，禁止进入任何排序路径（N5）。

用法::

    python3 scripts/refresh_coin_pool.py --dry-run
    python3 scripts/refresh_coin_pool.py --apply --approved-by x@y.com --expect-host VM-0-5-ubuntu
    python3 scripts/refresh_coin_pool.py --rollback 2026Q3
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

_V15_ROOT = Path(__file__).resolve().parents[1]
_PROJECT_ROOT = _V15_ROOT.parent

DEFAULT_UNIVERSE_PATH = _PROJECT_ROOT / "40-周期神经网络系统" / "config" / "asset_universe.json"
DEFAULT_ASSET_CLASSES_PATH = _PROJECT_ROOT / "40-周期神经网络系统" / "asset_classes.py"
DEFAULT_POOL_PATH = _V15_ROOT / "data" / "v15_coin_pool.json"
DEFAULT_HISTORY_DIR = _V15_ROOT / "data" / "pool_history"
DEFAULT_STATE_PATH = _V15_ROOT / "data" / "v15_state.json"
DEFAULT_SHADOW_DIR = _V15_ROOT / "data" / "shadow"
DEFAULT_SNAPSHOT_DIR = _PROJECT_ROOT / "11-易经推理系统" / ".workbuddy" / "bdsm"

POOL_SCHEMA = "v15_coin_pool.v1"
UNIVERSE_SCHEMA = "asset_universe.v1"
DEFAULT_MIN_V = 0.2
DEFAULT_MIN_CONF = 60
DEFAULT_WINDOW_DAYS = 20
DEFAULT_POOL_MAX_SIZE = 20
MIN_POOL_SIZE = 3

TIER_ORDER: Dict[Optional[str], int] = {"L1": 0, "L0.5": 1}
ALLOWED_TIERS = ("L1", "L0.5")


# ── 内部：lib 模块按文件路径加载（不污染 sys.path）───────────────────────
def _load_lib(name: str):
    key = f"_v15_refresh_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, _V15_ROOT / "lib" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod  # dataclass 解析注解需要模块已注册
    spec.loader.exec_module(mod)
    return mod


@dataclass(frozen=True)
class Universe:
    """40 域宽池读取结果。``members`` 为空表示不可用。"""

    members: Tuple[str, ...] = ()
    generated_at: Optional[str] = None
    source_sha256: Optional[str] = None
    source_mtime: Optional[str] = None
    degraded: Tuple[str, ...] = ()


# ── T2.1 宽池读取 + 漂移校验（N1 / P13）─────────────────────────────────
def load_universe(
    universe_path: Optional[Path] = None,
    asset_classes_path: Optional[Path] = None,
) -> Universe:
    """读 40 域 ``asset_universe.json``，并与 ``asset_classes.py`` 的 mtime 比对。"""
    universe_path = Path(universe_path or DEFAULT_UNIVERSE_PATH)
    asset_classes_path = Path(asset_classes_path or DEFAULT_ASSET_CLASSES_PATH)

    try:
        raw = json.loads(universe_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return Universe(degraded=("universe_stale",))

    if not isinstance(raw, dict) or raw.get("schema") != UNIVERSE_SCHEMA:
        return Universe(degraded=("universe_stale",))

    classes = raw.get("classes")
    crypto = classes.get("crypto") if isinstance(classes, dict) else None
    members_raw = crypto.get("members") if isinstance(crypto, dict) else None
    if not isinstance(members_raw, list):
        return Universe(degraded=("universe_stale",))
    members = tuple(str(c).strip().upper() for c in members_raw if isinstance(c, str) and c.strip())
    if not members:
        return Universe(degraded=("universe_stale",))

    degraded: List[str] = []
    try:
        # 导出产物必须不早于其数据源，否则视为"成员表已变更但未重跑导出"
        if asset_classes_path.stat().st_mtime > universe_path.stat().st_mtime + 1:
            degraded.append("universe_stale")
    except OSError:
        degraded.append("universe_stale")

    return Universe(
        members=members,
        generated_at=raw.get("generated_at") if isinstance(raw.get("generated_at"), str) else None,
        source_sha256=(
            raw.get("source_sha256") if isinstance(raw.get("source_sha256"), str) else None
        ),
        source_mtime=(
            datetime.fromtimestamp(universe_path.stat().st_mtime, tz=timezone.utc).isoformat(
                timespec="seconds"
            )
            if universe_path.exists()
            else None
        ),
        degraded=tuple(degraded),
    )


# ── T2.2 R1：交易所支持 ∩ 马丁风控 ─────────────────────────────────────
def apply_r1(
    members: Sequence[str],
    supported_fn: Optional[Callable[[str], bool]] = None,
    safe_fn: Optional[Callable[[str], bool]] = None,
) -> Tuple[Tuple[str, ...], Dict[str, str]]:
    """R1：剔除非 OKX 支持与非马丁安全币，逐项记剔除原因。"""
    if supported_fn is None or safe_fn is None:
        sm = _load_lib("symbol_mapper")
        supported_fn = supported_fn or (lambda c: sm.is_supported(c, "okx"))
        safe_fn = safe_fn or (lambda c: sm.is_martin_safe(c))

    kept: List[str] = []
    dropped: Dict[str, str] = {}
    for coin in members:
        if not supported_fn(coin):
            dropped[coin] = "not_supported_okx"
            continue
        if not safe_fn(coin):
            dropped[coin] = "not_martin_safe"
            continue
        kept.append(coin)
    return tuple(kept), dropped


# ── T2.3 R2：估值门槛（全空不施加，P3）──────────────────────────────────
def apply_r2(
    coins: Sequence[str],
    view,
    min_v: float = DEFAULT_MIN_V,
) -> Tuple[Tuple[str, ...], Dict[str, str], Tuple[str, ...]]:
    """R2：tier ∈ {L1, L0.5} 且 V ≥ ``min_v``；上游全不可用则整层不施加。

    上游"不可用"含四种码 + 中性兜底占位（``neutral_all`` / ``coverage_ratio=0``）：
    后者的 ``V=0.0`` 是占位值而非真实估值，若照常施加会把池切空。
    """
    degraded = tuple(view.degraded)
    if any(code in degraded for code in VAL_UNAVAILABLE_CODES):
        return tuple(coins), {}, degraded

    health = getattr(view, "upstream_health", None)
    if isinstance(health, dict) and health:
        try:
            coverage = float(health.get("coverage_ratio") or 0.0)
        except (TypeError, ValueError):
            coverage = 0.0
        if health.get("neutral_all") is True or coverage <= 0.0:
            return tuple(coins), {}, tuple(dict.fromkeys(degraded + ("val_neutral_all",)))

    kept: List[str] = []
    dropped: Dict[str, str] = {}
    for coin in coins:
        cv = view.coins.get(coin)
        tier = getattr(cv, "tier", None)
        v = getattr(cv, "v", None)
        if tier not in ALLOWED_TIERS:
            dropped[coin] = "tier_not_allowed"
            continue
        if v is None:
            dropped[coin] = "no_value"
            continue
        if float(v) < float(min_v):
            dropped[coin] = "v_below_min"
            continue
        kept.append(coin)
    return tuple(kept), dropped, degraded


# ── T2.4 R3：技术层阶段化（N2 / P17）────────────────────────────────────
def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0


def apply_r3(
    coins: Sequence[str],
    shadow_dir: Optional[Path] = None,
    min_conf: float = DEFAULT_MIN_CONF,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> Tuple[Tuple[str, ...], Dict[str, object]]:
    """R3：影子 <``window_days`` 交易日不施加；否则按中位数**只否决不排序**。"""
    shadow_dir = Path(shadow_dir or DEFAULT_SHADOW_DIR)
    files = sorted(shadow_dir.glob("select_*.jsonl"))[-window_days:] if shadow_dir.exists() else []

    if len(files) < window_days:
        return tuple(coins), {
            "phase": "A_skip",
            "days": len(files),
            "degraded": ("tech_unavailable",),
            "vetoed": {},
        }

    samples: Dict[str, List[float]] = {}
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            for item in rec.get("coins") or []:
                if not isinstance(item, dict):
                    continue
                conf = item.get("tech_conf")
                coin = item.get("c")
                if isinstance(coin, str) and isinstance(conf, (int, float)):
                    samples.setdefault(coin.upper(), []).append(float(conf))

    kept: List[str] = []
    vetoed: Dict[str, str] = {}
    for coin in coins:
        values = samples.get(coin)
        if values and _median(values) < float(min_conf):
            vetoed[coin] = "tech_conf_below_min"
            continue
        kept.append(coin)
    return tuple(kept), {"phase": "B", "days": len(files), "degraded": (), "vetoed": vetoed}


# ── T2.5 R4：容量与名次（rank 只写不用）────────────────────────────────
def apply_r4(
    entries: Sequence[dict],
    max_size: int = DEFAULT_POOL_MAX_SIZE,
    by_tier: bool = True,
) -> List[dict]:
    """R4：L1 组先、组内 V 降序，截断到 ``max_size`` 并写 ``rank``。

    ``by_tier=False``（估值不可用）时不做估值排序——否则中性兜底的 ``tier=L1/V=0``
    占位值会决定末尾名额归属（N6），改按传入序（= members 声明序）截断。
    """
    if not by_tier:
        return [{**e, "rank": i + 1} for i, e in enumerate(list(entries)[:max_size])]
    ordered = sorted(
        entries,
        key=lambda e: (TIER_ORDER.get(e.get("tier"), len(TIER_ORDER)), -float(e.get("V") or 0.0)),
    )[:max_size]
    return [{**e, "rank": i + 1} for i, e in enumerate(ordered)]


# ── T2.6 R5：持仓并入 + 稳定序（P4 / P16）───────────────────────────────
def apply_r5(
    selected: Sequence[str],
    carried_over: Sequence[str],
    members: Sequence[str],
) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """R5：``pool = 稳定序(selected ∪ carried_over)``；持仓币永不被剔除。"""
    members = tuple(members)
    index = {c: i for i, c in enumerate(members)}
    union = list(dict.fromkeys(list(selected) + list(carried_over)))

    inside = sorted((c for c in union if c in index), key=lambda c: index[c])
    # 不在 members 的持仓币（如新上的 ZEC）追加尾部：先 carried_over 序，再 selected 序
    rest: List[str] = []
    for c in list(carried_over) + list(selected):
        if c not in index and c not in rest:
            rest.append(c)

    degraded: List[str] = []
    if any(c not in index for c in carried_over):
        degraded.append("carried_over_unverified")
    return tuple(inside + rest), tuple(degraded)


# ── T2.7 dry-run 差异 ───────────────────────────────────────────────────
def build_diff(
    previous: Sequence[str],
    pool: Sequence[str],
    carried_over: Sequence[str],
) -> Dict[str, List[str]]:
    """三段差异：新增 / 剔除 / 持仓保护（保护项不进"剔除"）。"""
    prev = set(previous)
    new = set(pool)
    carried = set(carried_over)
    return {
        "added": [c for c in pool if c not in prev and c not in carried],
        "removed": [c for c in previous if c not in new],
        "protected": [c for c in pool if c in carried],
    }


def read_positions(state_path: Optional[Path] = None) -> Tuple[str, ...]:
    """读 ``data/v15_state.json`` 的持仓币（只读，缺失即空）。"""
    state_path = Path(state_path or DEFAULT_STATE_PATH)
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return ()
    positions = raw.get("positions") if isinstance(raw, dict) else None
    if not isinstance(positions, dict):
        return ()
    return tuple(str(c).strip().upper() for c in positions if isinstance(c, str) and c.strip())


# ── T3 写盘闸门 ─────────────────────────────────────────────────────────
EXIT_OK = 0
EXIT_GATE = 3
DEFAULT_CLOUD_HOSTS = ("VM-0-5-ubuntu",)
# 上游"无值"类降级：R2 整层不施加，绝不因上游空清空池
VAL_UNAVAILABLE_CODES = ("val_all_disabled", "val_no_snapshot", "val_stale", "val_bad_json")


def _hostname() -> str:
    import socket

    return socket.gethostname()


def _git_email() -> str:
    try:
        out = subprocess.run(
            ["git", "config", "user.email"], capture_output=True, text=True, check=False
        )
        return out.stdout.strip()
    except OSError:
        return ""


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
        )
        return out.stdout.strip()
    except OSError:
        return ""


def _cloud_hosts() -> Tuple[str, ...]:
    raw = os.environ.get("V15_POOL_CLOUD_HOSTS", "").strip()
    return tuple(h.strip() for h in raw.split(",") if h.strip()) if raw else DEFAULT_CLOUD_HOSTS


def quarter_of(now: Optional[datetime] = None) -> str:
    now = now or datetime.now()
    return f"{now.year}Q{(now.month - 1) // 3 + 1}"


def build_pool_payload(
    *,
    quarter: str,
    universe_block: dict,
    filters: dict,
    selected: Sequence[dict],
    carried_over: Sequence[str],
    pool: Sequence[str],
    previous_pool: Sequence[str],
    degraded: Sequence[str],
    approved_by: Optional[str],
    approved_commit: Optional[str],
    environment: dict,
    now: Optional[datetime] = None,
) -> dict:
    now = now or datetime.now(timezone.utc).astimezone()
    return {
        "schema": POOL_SCHEMA,
        "as_of_quarter": quarter,
        "generated_at": now.isoformat(timespec="seconds"),
        "approved_by": approved_by,
        "approved_commit": approved_commit,
        "universe": universe_block,
        "filters": filters,
        "selected": list(selected),
        "carried_over": list(carried_over),
        "pool": list(pool),
        "previous_pool": list(previous_pool),
        "degraded": list(dict.fromkeys(degraded)),
        "environment": environment,
    }


def _read_previous_pool(pool_path: Path) -> Optional[dict]:
    try:
        raw = json.loads(pool_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _archive(history_dir: Path, quarter: Optional[str], payload: dict) -> None:
    """按季度归档池快照；已存在则不覆盖（同季度重跑保留第一份）。"""
    if not quarter:
        return
    target = history_dir / f"{quarter}.json"
    if target.exists():
        return
    _write_json(target, payload)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="V15 动态币池季度刷新（默认 dry-run）")
    p.add_argument("--dry-run", action="store_true", help="只打印差异，不写盘（默认行为）")
    p.add_argument(
        "--apply", action="store_true", help="真正写盘（须 --approved-by/--expect-host）"
    )
    p.add_argument("--approved-by", default=None, help="人工确认人（须等于 git config user.email）")
    p.add_argument("--expect-host", default=None, help="期望主机名（云端）")
    p.add_argument("--rollback", default=None, metavar="QUARTER", help="从 pool_history 回滚")
    p.add_argument("--universe-path", default=None)
    p.add_argument("--asset-classes-path", default=None)
    p.add_argument("--pool-path", default=None)
    p.add_argument("--history-dir", default=None)
    p.add_argument("--state-path", default=None)
    p.add_argument("--shadow-dir", default=None)
    p.add_argument("--snapshot-dir", default=None)
    p.add_argument("--min-v", type=float, default=DEFAULT_MIN_V)
    p.add_argument("--min-conf", type=float, default=DEFAULT_MIN_CONF)
    p.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS)
    p.add_argument("--pool-max-size", type=int, default=DEFAULT_POOL_MAX_SIZE)
    p.add_argument("--min-pool-size", type=int, default=MIN_POOL_SIZE)
    p.add_argument("--json", action="store_true", help="以 JSON 打印摘要")
    return p.parse_args(list(argv) if argv is not None else None)


def _emit(summary: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return
    print(f"[币池] 季度={summary['as_of_quarter']} pool={','.join(summary['pool'])}")
    diff = summary["diff"]
    print(f"[币池] 新增={diff['added']} 剔除={diff['removed']} 持仓保护={diff['protected']}")
    if summary["degraded"]:
        print(f"[币池] 降级={','.join(summary['degraded'])}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    pool_path = Path(args.pool_path or DEFAULT_POOL_PATH)
    history_dir = Path(args.history_dir or DEFAULT_HISTORY_DIR)

    # 回滚：只恢复归档，不做筛选重算（P12）
    if args.rollback:
        archived = history_dir / f"{args.rollback}.json"
        if not archived.exists():
            print(f"[币池] 回滚失败：归档不存在 {archived}", file=sys.stderr)
            return EXIT_GATE
        pool_path.parent.mkdir(parents=True, exist_ok=True)
        pool_path.write_text(archived.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"[币池] 已回滚到 {args.rollback}：{pool_path}")
        return EXIT_OK

    universe = load_universe(args.universe_path, args.asset_classes_path)
    if not universe.members:
        print("[币池] 宽池不可用（asset_universe.json 缺失/损坏/过期）", file=sys.stderr)
        return EXIT_GATE

    r1_kept, r1_dropped = apply_r1(universe.members)

    val = _load_lib("valuation_reader").read_valuation(
        args.snapshot_dir or DEFAULT_SNAPSHOT_DIR, list(r1_kept)
    )
    r2_kept, r2_dropped, val_degraded = apply_r2(r1_kept, val, min_v=args.min_v)
    r3_kept, tech_info = apply_r3(
        r2_kept, args.shadow_dir, min_conf=args.min_conf, window_days=args.window_days
    )

    entries = []
    for coin in r3_kept:
        cv = val.coins.get(coin)
        entries.append(
            {
                "coin": coin,
                "tier": getattr(cv, "tier", None),
                "V": None if getattr(cv, "v", None) is None else round(float(cv.v), 6),
            }
        )
    # 估值不可用（含中性兜底占位）时，不做估值排序：占位值不得决定名额归属（N6）
    val_unavailable = any(
        code in val_degraded for code in VAL_UNAVAILABLE_CODES + ("val_neutral_all",)
    )
    selected_entries = apply_r4(entries, max_size=args.pool_max_size, by_tier=not val_unavailable)
    selected = [e["coin"] for e in selected_entries]

    held = read_positions(args.state_path)
    carried_over = tuple(c for c in held if c not in set(selected))
    pool, r5_degraded = apply_r5(selected, carried_over, universe.members)

    previous = _read_previous_pool(pool_path) or {}
    previous_pool = tuple(
        str(c).upper() for c in (previous.get("pool") or []) if isinstance(c, str) and c.strip()
    )
    diff = build_diff(previous_pool, pool, carried_over)
    degraded = (
        tuple(universe.degraded) + tuple(val_degraded) + tuple(tech_info["degraded"]) + r5_degraded
    )
    host = _hostname()
    quarter = quarter_of()

    summary = {
        "as_of_quarter": quarter,
        "pool": list(pool),
        "selected": selected_entries,
        "carried_over": list(carried_over),
        "diff": diff,
        "degraded": list(dict.fromkeys(degraded)),
        "r1_dropped": r1_dropped,
        "r2_dropped": r2_dropped,
        "tech": {"phase": tech_info["phase"], "vetoed": tech_info["vetoed"]},
        "environment": {
            "capital_mode": os.environ.get("V15_CAPITAL_MODE", "dynamic"),
            "host": host,
        },
        "dry_run": not args.apply,
    }

    # ── 写盘闸门（任一不满足即 exit=3，旧文件不动）─────────────────────
    if not args.apply:
        _emit(summary, args.json)
        return EXIT_OK

    if not args.approved_by:
        print("[币池] 拒绝写盘：缺少 --approved-by", file=sys.stderr)
        return EXIT_GATE
    git_email = _git_email()
    if not git_email or args.approved_by.strip() != git_email:
        print(f"[币池] 拒绝写盘：--approved-by 与 git email 不符（{git_email}）", file=sys.stderr)
        return EXIT_GATE
    if not args.expect_host or host != args.expect_host.strip():
        print(f"[币池] 拒绝写盘：主机不符（当前 {host}）", file=sys.stderr)
        return EXIT_GATE
    if host not in _cloud_hosts():
        print(f"[币池] 拒绝写盘：{host} 不是云端主机，写池只能在云端执行", file=sys.stderr)
        return EXIT_GATE
    if "universe_stale" in universe.degraded:
        print("[币池] 拒绝写盘：universe_stale（asset_classes.py 晚于导出产物）", file=sys.stderr)
        return EXIT_GATE
    prev_env = previous.get("environment") if isinstance(previous.get("environment"), dict) else {}
    if prev_env.get("host") and prev_env["host"] != host:
        print(f"[币池] 拒绝写盘：env_mismatch（旧池 host={prev_env['host']}）", file=sys.stderr)
        return EXIT_GATE
    if len(pool) < args.min_pool_size:
        print(f"[币池] 拒绝写盘：池规模 {len(pool)} < {args.min_pool_size}", file=sys.stderr)
        return EXIT_GATE

    # 同季度重跑沿用旧文件记录的 previous_pool，保证 P5 幂等（除 generated_at 外逐字节相同）
    if previous.get("as_of_quarter") == quarter and isinstance(previous.get("previous_pool"), list):
        recorded_previous = previous["previous_pool"]
    else:
        recorded_previous = list(previous_pool)

    payload = build_pool_payload(
        quarter=quarter,
        universe_block={
            "source": str(args.universe_path or DEFAULT_UNIVERSE_PATH),
            "source_sha256": universe.source_sha256,
            "generated_at": universe.generated_at,
            "source_mtime": universe.source_mtime,
            "declared": len(universe.members),
            "tradable": list(r1_kept),
            "dropped": r1_dropped,
        },
        filters={
            "valuation": {
                "min_v": args.min_v,
                "tiers_allowed": list(ALLOWED_TIERS),
                "degraded": list(val_degraded),
            },
            "technical": {
                "min_conf": args.min_conf,
                "window_days": args.window_days,
                "role": "veto_only",
                "phase": "B" if tech_info["phase"] == "B" else "A_skip",
            },
        },
        selected=selected_entries,
        carried_over=carried_over,
        pool=pool,
        previous_pool=recorded_previous,
        degraded=degraded,
        approved_by=args.approved_by,
        approved_commit=_git_commit(),
        environment=summary["environment"],
    )

    if previous:
        _archive(history_dir, previous.get("as_of_quarter"), previous)
    _write_json(pool_path, payload)
    _archive(history_dir, quarter, payload)

    _emit(summary, args.json)
    print(f"[币池] 已写入 {pool_path}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "Universe",
    "apply_r1",
    "apply_r2",
    "apply_r3",
    "apply_r4",
    "apply_r5",
    "build_diff",
    "load_universe",
    "read_positions",
]
