"""方向敞口闸门（止血）：43 约束包络 + 22 账本持仓 → 50 出单前拦截。

背景：50 走 `live:50-bypass` 直连 22，绕过了 13/16 的约束包络计数钳位，
导致 43 发布的 `short_count_cap / asset_count_cap / net_bias` 不生效（云端曾出现
同类资产 5 个空单、而 43 只允许 1 个空）。

口径（以 43 为准，只拦截、不翻转、不强制平仓）：
- `direction`：43 的宏观权威方向，用于判定“逆向”敞口；
- `short_count_cap` / `long_count_cap`：同类资产某方向已开标的数 ≥ 上限时，禁止再开该方向；
- `asset_count_cap`：同类资产已开标的数 ≥ 上限时，禁止再开新标的；
- `net_bias`：逆向敞口占比上限 = max(0, -net_bias)（逆向为 short）或 max(0, net_bias)
  （逆向为 long）。该占比是「收敛目标」而非首单禁令：先允许建立首个逆向仓（数量仍
  受 `*_count_cap` 约束），之后靠加同向仓把占比压回上限内；仅当已存在逆向仓且占比
  仍超限时才拦截逆向新增；
- 只统计 `source` 归属本域的持仓（默认 50-nn），不接管其他域账本；
- 43 文件或账本不可用 → fail-open（放行）并标记 degraded，避免误伤实盘。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adapters.constraint_loader import _record_degraded

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SIGNAL_PATH = (
    REPO_ROOT / "43-战略承接推演层" / "runtime" / "strategic_extension_signal.json"
)
DEFAULT_BUS_PATH = REPO_ROOT / "42-神经网络交易协调层" / "runtime" / "bus_state.json"
DEFAULT_LEDGER_PATH = REPO_ROOT / "22-执行引擎中心" / "runtime" / "position_ledger.db"

# 42 总线里 43 信号的 source（新旧命名都要认）
_BUS_SOURCES = ("43-strategic", "strategic_extension")

# 资产类别别名：22 注册表用 `crypto`，43 包络用 `crypto_usdt`，必须归一否则 fail-open
_CLASS_ALIASES = {"crypto": "crypto_usdt"}

_CAP_FIELDS = ("short_count_cap", "long_count_cap", "asset_count_cap")


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _signal_ignore_reason(data: dict[str, Any]) -> str:
    """43 信号准入校验（与 13 constraint_envelope 同口径）。

    shadow=true → 影子信号不具备实盘约束权；role=constraint → 非方向源；
    已过期 → 不得继续钳位。返回空串表示可用。
    """
    if data.get("shadow") is True:
        return "strategic_shadow_ignored"
    if data.get("role") == "constraint":
        return "strategic_role_constraint_ignored"
    expires = _parse_ts(data.get("expires_at"))
    if expires is not None and datetime.now(timezone.utc) > expires:
        return "strategic_expired"
    return ""


def _canonical_class(asset_class: object) -> str:
    name = str(asset_class or "")
    return _CLASS_ALIASES.get(name, name)


def _as_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _extract_envelope(group: object) -> dict[str, Any] | None:
    """从一个 per_asset_class 组提取方向 + 三个计数上限 + net_bias。

    缺少任一计数字段则视为不可用（返回 None），避免半套约束误判。
    """
    if not isinstance(group, dict):
        return None
    envelope: dict[str, Any] = {}
    for field in _CAP_FIELDS:
        num = _as_number(group.get(field))
        if num is None:
            return None
        envelope[field] = int(num)
    bias = _as_number(group.get("net_bias"))
    envelope["net_bias"] = bias
    direction = str(group.get("direction") or "").strip().lower()
    envelope["direction"] = direction if direction in ("long", "short") else None
    envelope["tier"] = group.get("tier")
    return envelope


def _read_signal_file(path: Path, asset_class: str) -> tuple[dict[str, Any] | None, str]:
    try:
        if not path.exists():
            return None, ""
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, ""
    if not isinstance(data, dict):
        return None, ""
    reason = _signal_ignore_reason(data)
    if reason:
        return None, reason
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    per_class = payload.get("per_asset_class") or data.get("per_asset_class") or {}
    return _extract_envelope(per_class.get(asset_class)), ""


def _read_bus_envelope(path: Path, asset_class: str) -> tuple[dict[str, Any] | None, str]:
    try:
        if not path.exists():
            return None, ""
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, ""
    signals = data.get("signals") if isinstance(data, dict) else None
    if not isinstance(signals, list):
        return None, ""
    reason = ""
    for sig in signals:
        if not isinstance(sig, dict) or sig.get("source") not in _BUS_SOURCES:
            continue
        ignore = _signal_ignore_reason(sig)
        if ignore:
            reason = reason or ignore
            continue
        payload = sig.get("payload") if isinstance(sig.get("payload"), dict) else {}
        per_class = payload.get("per_asset_class") or sig.get("per_asset_class") or {}
        envelope = _extract_envelope(per_class.get(asset_class))
        if envelope is not None:
            return envelope, ""
    return None, reason


def load_envelope(
    asset_class: str,
    signal_path: str | Path | None = None,
    bus_path: str | Path | None = None,
    return_reason: bool = False,
) -> dict[str, Any] | None | tuple[dict[str, Any] | None, str]:
    """读取 43 约束包络；文件损坏/缺失时回退 42 总线；均不可用返回 None。

    43 信号准入校验与 13 域 constraint_envelope 同口径：shadow=true、role=constraint、
    已过期的一律不作为约束来源（40 才是唯一宏观权威）。return_reason=True 时返回
    (envelope, reason)，供上层把“为什么忽略”写进审计。
    """
    signal = Path(signal_path) if signal_path else DEFAULT_SIGNAL_PATH
    bus = Path(bus_path) if bus_path else DEFAULT_BUS_PATH
    candidates = [asset_class]
    canonical = _canonical_class(asset_class)
    if canonical != asset_class:
        candidates.insert(0, canonical)
    reason = ""
    for name in candidates:
        envelope, why = _read_signal_file(signal, name)
        if envelope is not None:
            return (envelope, "") if return_reason else envelope
        reason = reason or why
    for name in candidates:
        envelope, why = _read_bus_envelope(bus, name)
        if envelope is not None:
            return (envelope, "") if return_reason else envelope
        reason = reason or why
    if reason:
        _record_degraded(
            "50", "direction_gate", reason, f"asset_class={asset_class} signal ignored"
        )
    return (None, reason) if return_reason else None


def load_open_positions(
    db_path: str | Path | None = None,
    source: str = "50-nn",
) -> list[dict[str, Any]] | None:
    """只读打开 22 账本，返回本域**有效**持仓；库/表不可用返回 None（fail-open）。

    优先查 `v_effective_positions` 视图：该视图已校验 qty>0、status=open 且
    `verified_at` 在 effective_ttl（默认 2h）内新鲜，天然排除「交易所已平但账本
    残留」的幽灵仓——幽灵仓会污染 *_count_cap 计数，导致 50 域误拦截（2026-12-06
    实盘事故：BNB/UNI/HYPE 幽灵多仓占满 crypto long_count_cap，50 域 18h 无法开新仓）。
    视图缺失（旧账本/测试库）时回退 positions 原表，保持 fail-open 不退化。
    """
    path = Path(db_path) if db_path else DEFAULT_LEDGER_PATH
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3.0)
    except sqlite3.Error:
        return None
    try:
        try:
            rows = conn.execute(
                "SELECT inst_id, pos_side FROM v_effective_positions WHERE source=?",
                (source,),
            ).fetchall()
        except sqlite3.Error:
            # 视图不存在 → 回退原表（兼容旧账本/单测简易库），fail-open 放行
            rows = conn.execute(
                "SELECT inst_id, pos_side FROM positions WHERE status='open' AND source=?",
                (source,),
            ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return [{"inst_id": str(inst).upper(), "pos_side": str(side).lower()} for inst, side in rows]


def evaluate(
    symbol: str,
    asset_class: str,
    direction: str,
    envelope: dict[str, Any] | None,
    positions: list[dict[str, Any]] | None,
    inst_to_class: dict[str, str] | None = None,
    envelope_reason: str = "",
) -> dict[str, Any]:
    """判断该标的当前方向能否新增。

    Returns:
        {"allowed": bool, "reason": str, "degraded": str, "stats": {...}}
    """
    target_class = _canonical_class(asset_class)
    stats: dict[str, Any] = {
        "asset_class": target_class,
        "direction": direction,
        "short_cap": None,
        "long_cap": None,
        "asset_cap": None,
        "net_bias": None,
        "class_symbols": 0,
        "class_shorts": 0,
        "class_longs": 0,
    }
    target = str(symbol).upper()
    side = str(direction or "").lower()
    if side not in ("long", "short"):
        return {"allowed": True, "reason": "not_directional", "degraded": "", "stats": stats}
    if envelope is None or positions is None:
        if envelope is None:
            missing = envelope_reason or "envelope_missing"
        else:
            missing = "ledger_unavailable"
        return {"allowed": True, "reason": "fail_open", "degraded": missing, "stats": stats}

    stats.update(
        {
            "short_cap": envelope.get("short_count_cap"),
            "long_cap": envelope.get("long_count_cap"),
            "asset_cap": envelope.get("asset_count_cap"),
            "net_bias": envelope.get("net_bias"),
        }
    )

    class_of = {str(k).upper(): _canonical_class(v) for k, v in (inst_to_class or {}).items()}
    class_positions = [
        p
        for p in positions
        if class_of.get(str(p.get("inst_id") or "").upper(), target_class) == target_class
    ]
    symbols = {str(p["inst_id"]).upper() for p in class_positions}
    shorts = {str(p["inst_id"]).upper() for p in class_positions if p.get("pos_side") == "short"}
    longs = {str(p["inst_id"]).upper() for p in class_positions if p.get("pos_side") == "long"}
    stats.update(
        {"class_symbols": len(symbols), "class_shorts": len(shorts), "class_longs": len(longs)}
    )

    short_cap = envelope.get("short_count_cap")
    long_cap = envelope.get("long_count_cap")
    asset_cap = envelope.get("asset_count_cap")

    # 1) 方向数量上限（已开标的数达到上限即禁止再开/加该方向）
    if side == "short" and short_cap is not None and len(shorts) >= short_cap:
        return _blocked("short_count_cap", stats)
    if side == "long" and long_cap is not None and len(longs) >= long_cap:
        return _blocked("long_count_cap", stats)

    # 2) 同类资产标的数上限（仅拦新标的；已在册标的不重复占位）
    if asset_cap is not None and target not in symbols and len(symbols) >= asset_cap:
        return _blocked("asset_count_cap", stats)

    # 3) net_bias：逆向敞口占比上限（以 43.direction 为权威方向）
    macro_dir = envelope.get("direction")
    net_bias = envelope.get("net_bias")
    if macro_dir in ("long", "short") and net_bias is not None:
        disfavored = "short" if macro_dir == "long" else "long"
        allowed_frac = max(0.0, -net_bias) if disfavored == "short" else max(0.0, net_bias)
        disfavored_set = shorts if disfavored == "short" else longs
        prospective_symbols = symbols | {target}
        prospective_disfavored = set(disfavored_set)
        if side == disfavored and target not in disfavored_set:
            prospective_disfavored.add(target)
        total = len(prospective_symbols)
        # net_bias 是收敛目标而非首单禁令：当前无逆向仓时放行第 1 个逆向仓
        # （数量由 *_count_cap 兜底），之后再靠加同向仓把占比压回上限内；
        # 仅当已存在逆向仓且占比仍超限时，才拦截逆向新增。
        has_disfavored = len(disfavored_set) >= 1
        if side == disfavored and total > 0 and has_disfavored:
            frac = len(prospective_disfavored) / total
            stats["disfavored_frac"] = round(frac, 4)
            stats["allowed_frac"] = round(allowed_frac, 4)
            if frac > allowed_frac:
                return _blocked("net_bias", stats)

    return {"allowed": True, "reason": "within_limits", "degraded": "", "stats": stats}


def _blocked(reason: str, stats: dict[str, Any]) -> dict[str, Any]:
    return {"allowed": False, "reason": reason, "degraded": "", "stats": stats}
