#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""50 live 决策调度入口（灰度单标的）。

读取 42 总线 → 过滤过期 evidence → 按标的调用 make_decision(mode="live")
→ 落盘 runtime/live/outbox.jsonl 供 22 执行层消费。

硬约束：
- 仅 allowlist 内标的产出 live 决策（默认 BTC-USDT-SWAP）
- 必须同时满足 execution_rights=live:50-bypass + Mandate + kill-switch 关闭
- 过期 evidence 一律丢弃，禁止拿陈旧信号下传
- 无新鲜 evidence：记录 skipped 后正常退出，不产出决策

用法：
  python3 tools/run_live.py [--bus-state PATH] [--symbols BTC-USDT-SWAP]
                            [--mandate ID] [--out-dir PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_50_ROOT = _REPO_ROOT / "50-NN主矛盾评估器"
_42_ROOT = _REPO_ROOT / "42-神经网络交易协调层"
for _p in (str(_50_ROOT), str(_42_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.bus_reader import load_evidences  # noqa: E402
from adapters.constraint_loader import load_constraints  # noqa: E402
from adapters.direction_gate import evaluate as evaluate_direction_gate  # noqa: E402
from adapters.direction_gate import load_envelope, load_open_positions  # noqa: E402
from adapters.execution_writer import (  # noqa: E402
    is_kill_switch_on,
    load_rights,
)
from adapters.factor_priors_provider import (  # noqa: E402
    COEF_CANDIDATES,
    COEF_DEFAULT,
    COEF_ENV,
    ENABLE_ENV,
    is_overlay_enabled,
    resolve_coef,
)
from adapters.veto_constraint import match as match_veto  # noqa: E402
from adapters.volatility_adapter import atr_pct_for  # noqa: E402
from chain_events import emit_stage, new_trace_id  # noqa: E402
from core.decision import make_decision  # noqa: E402
from core.resonance_propagator import propagate as propagate_resonance  # noqa: E402
from core.volatility import resolve_sl_tp_pct  # noqa: E402

_RUNTIME = _50_ROOT / "runtime"
DEFAULT_BUS_STATE = _42_ROOT / "runtime" / "bus_state.json"
DEFAULT_OUT_DIR = _50_ROOT / "runtime" / "live"
DEFAULT_MANDATE = os.environ.get("50_LIVE_MANDATE", "mandate-20261114-50-live-multi")
# 动态 allowlist：总线里置信度 ≥ 阈值的 long/short 且注册表内可交易标的
MIN_CONFIDENCE = float(os.environ.get("50_LIVE_MIN_CONFIDENCE", "0.8"))
# M4-4 小额验证：50 侧声明单笔名义上限（22 执行层只降不升）。
# 默认 300 USDT（与 22 min_margin_usdt 40U × 3x 门槛兼容，2026-12-12 方案A）
DEFAULT_NOTIONAL_USDT = float(os.environ.get("50_LIVE_NOTIONAL_USDT", "300"))
# 单笔声明名义硬上限：对齐 22 注册表 max_notional_default（勿硬编码，2026-12-12 方案A）
MAX_DECLARED_NOTIONAL_USDT = float(os.environ.get("50_LIVE_MAX_NOTIONAL_USDT", "0") or 0)
# M4-4：live 通道默认开启因子先验 overlay（shadow 通道仍默认关闭）
DEFAULT_FACTOR_PRIORS = os.environ.get("50_LIVE_FACTOR_PRIORS", "on")
_SYMBOL_REGISTRY = _REPO_ROOT / "22-执行引擎中心" / "config" / "live_symbols.json"


def _registry_max_notional() -> float:
    """22 注册表单笔名义上限（50 声明不得越过执行层上限）。"""
    try:
        data = json.loads(_SYMBOL_REGISTRY.read_text(encoding="utf-8"))
        value = float(data.get("max_notional_default") or 0)
        return value if value > 0 else 300.0
    except (OSError, ValueError, TypeError):
        return 300.0


def _load_registry() -> dict[str, dict[str, str]]:
    """读取 22 域 live 标的注册表（base -> {inst_id, asset_class}）。"""
    try:
        data = json.loads(_SYMBOL_REGISTRY.read_text(encoding="utf-8"))
        return {
            str(k).upper(): {
                "inst_id": str(v.get("inst_id") or "").upper(),
                "asset_class": str(v.get("asset_class") or "crypto_usdt"),
            }
            for k, v in (data.get("symbols") or {}).items()
        }
    except (OSError, json.JSONDecodeError):
        return {"BTC": {"inst_id": "BTC-USDT-SWAP", "asset_class": "crypto_usdt"}}


_REGISTRY = _load_registry()
if MAX_DECLARED_NOTIONAL_USDT <= 0:
    MAX_DECLARED_NOTIONAL_USDT = _registry_max_notional()
# inst_id → asset_class，供方向敞口闸门按资产类统计本域持仓
_INST_TO_CLASS = {
    entry["inst_id"]: entry["asset_class"] for entry in _REGISTRY.values() if entry.get("inst_id")
}

# 42 总线符号 → OKX 合约 instId
_SYMBOL_MAP = {
    "BTC": "BTC-USDT-SWAP",
    "BTC-USDT": "BTC-USDT-SWAP",
    "BTC/USDT": "BTC-USDT-SWAP",
    "BTCUSDT": "BTC-USDT-SWAP",
    "BTC-USDT-SWAP": "BTC-USDT-SWAP",
    "ETH": "ETH-USDT-SWAP",
    "ETH-USDT": "ETH-USDT-SWAP",
    "ETH/USDT": "ETH-USDT-SWAP",
    "ETHUSDT": "ETH-USDT-SWAP",
    "ETH-USDT-SWAP": "ETH-USDT-SWAP",
}

# 宏观/资产类别级证据：不绑定单一标的，per-symbol 决策时作为上下文并入
_MACRO_SYMBOLS = {"", "MACRO", "MULTI", "CRYPTO", "CRYPTO_USDT"}
_MACRO_SOURCES = {"40-cycle", "40-divergence", "40-resonance", "43-strategic"}


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o664)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _is_fresh(ev: dict[str, Any], now: datetime) -> bool:
    expires = _parse_ts(ev.get("expires_at"))
    if expires is None:
        return False
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires > now


def _to_inst_id(symbol: str) -> str | None:
    """符号 → instId：优先 22 域注册表，其次兼容旧映射表。"""
    raw = (symbol or "").strip().upper()
    base = raw.replace("/", "-").split("-")[0]
    entry = _REGISTRY.get(base)
    if entry and entry.get("inst_id"):
        return entry["inst_id"]
    return _SYMBOL_MAP.get(raw)


def _asset_class_of(inst_id: str) -> str:
    for entry in _REGISTRY.values():
        if entry.get("inst_id") == inst_id:
            return entry.get("asset_class") or "crypto_usdt"
    return "crypto_usdt"


def _dynamic_allowlist(fresh: list[dict[str, Any]]) -> set[str]:
    """从新鲜证据中挑选置信度 ≥MIN_CONFIDENCE 的 long/short 可交易标的。"""
    allow: set[str] = set()
    for ev in fresh:
        if str(ev.get("direction") or "").lower() not in ("long", "short"):
            continue
        try:
            conf = float(ev.get("confidence") or 0)
        except (TypeError, ValueError):
            continue
        if conf < MIN_CONFIDENCE:
            continue
        inst_id = _to_inst_id(str(ev.get("symbol") or ""))
        if inst_id:
            allow.add(inst_id)
    return allow


def _evidence_key(ev: dict[str, Any]) -> str:
    """证据稳定身份：优先 signal_id，缺失时用来源字段拼接。"""
    sid = str(ev.get("signal_id") or "").strip()
    if sid:
        return sid
    return "|".join(
        str(ev.get(k) or "") for k in ("source", "symbol", "ts", "direction", "confidence")
    )


def stable_decision_id(inst_id: str, group: list[dict[str, Any]]) -> str:
    """按证据批次生成稳定 decision_id。

    同一批证据（42 总线未刷新）重复调度必须得到同一 id，22 的 processed 幂等才生效；
    证据集变化 → 新 id（视为新信号）。
    """
    keys = sorted({_evidence_key(ev) for ev in group})
    digest = hashlib.sha1("\n".join([inst_id, *keys]).encode("utf-8")).hexdigest()[:16]
    return f"50-nn|{digest}"


def run(
    bus_state: Path,
    out_dir: Path,
    symbols: tuple[str, ...],
    mandate: str,
    notional_usdt: float = DEFAULT_NOTIONAL_USDT,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    overlay_enabled = is_overlay_enabled()
    coef, coef_source = resolve_coef()
    result: dict[str, Any] = {
        "run_ts": now.isoformat().replace("+00:00", "Z"),
        "status": "ok",
        "reason": None,
        "decisions": [],
        "skipped": [],
        "vetoed": [],
        # M4-4：灰度参数随每次运行留档（归因/复现的唯一入口）
        "overlay": {
            "enabled": overlay_enabled,
            "coef": coef if overlay_enabled else 0.0,
            "coef_source": coef_source if overlay_enabled else "disabled",
        },
        "notional_usdt": round(float(notional_usdt), 2),
    }

    if is_kill_switch_on():
        result["status"] = "skipped"
        result["reason"] = "50_KILL_SWITCH=1（kill switch 开启）"
        emit_stage(
            "M6",
            "bus_reader.load_evidences",
            "MACRO",
            "skip",
            reason_category="wait_constraint_freeze",
            mode="live",
            runtime=_RUNTIME,
            ts=now,
        )
        return result

    evidences = load_evidences(str(bus_state), live=True)
    fresh = [ev for ev in evidences if _is_fresh(ev, now)]
    result["evidence_count"] = len(evidences)
    result["fresh_evidence_count"] = len(fresh)
    if not fresh:
        result["status"] = "skipped"
        result["reason"] = "no_fresh_evidences（42 总线无可用的未过期信号）"
        emit_stage(
            "M6",
            "bus_reader.load_evidences",
            "MACRO",
            "skip",
            reason_category="wait_evidence_missing",
            mode="live",
            data={"evidence_count": len(evidences), "fresh_evidence_count": 0},
            runtime=_RUNTIME,
            ts=now,
        )
        return result
    emit_stage(
        "M6",
        "bus_reader.load_evidences",
        "MACRO",
        "pass",
        mode="live",
        data={"evidence_count": len(evidences), "fresh_evidence_count": len(fresh)},
        runtime=_RUNTIME,
        ts=now,
    )

    # 显式 --symbols 时按指定清单；否则按总线高置信度动态选取
    allow = {s.strip().upper() for s in symbols if s.strip()} or _dynamic_allowlist(fresh)
    result["allowlist"] = sorted(allow)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for inst_id in allow:
        group: list[dict[str, Any]] = []
        for ev in fresh:
            raw_symbol = str(ev.get("symbol") or "")
            source = str(ev.get("source") or "")
            if (
                _to_inst_id(raw_symbol) == inst_id
                or raw_symbol.strip().upper() in _MACRO_SYMBOLS
                or source in _MACRO_SOURCES
            ):
                group.append(ev)
        if group:
            grouped[inst_id] = group

    rights = load_rights()
    constraints = load_constraints()
    # 方向敞口闸门：每轮只读一次 22 账本，43 包络按资产类缓存
    open_positions = load_open_positions()
    envelope_cache: dict[str, dict[str, Any] | None] = {}

    for inst_id, group in sorted(grouped.items()):
        if inst_id not in allow:
            result["skipped"].append({"symbol": inst_id, "reason": "not_in_allowlist"})
            continue
        did = stable_decision_id(inst_id, group)
        # 链路键必须在本标的 M6 处生成并贯穿 M6→M13（M12/M13 同用该 trace，
        # 否则链路口径各段各生成 id，完整率永远为 0）
        trace = new_trace_id(inst_id, now)
        emit_stage(
            "M6",
            "bus_reader.load_evidences",
            inst_id,
            "pass",
            trace_id=trace,
            decision_id=did,
            mode="live",
            data={"evidence_count": len(group)},
            runtime=_RUNTIME,
            ts=now,
        )
        asset_class = _asset_class_of(inst_id)
        decision = make_decision(
            group,
            symbol=inst_id,
            asset_class=asset_class,
            constraints=constraints,
            rights=rights,
            mandate=mandate,
            decision_id=did,
            trace_id=trace,
            kill_switch=False,
            now=now,
            mode="live",
        )
        # 龙头共振传导：只调 confidence，不改 direction；矩阵不可用时原样返回
        propagate_resonance(decision, fresh, asset_class)
        outcome = (decision.get("execution") or {}).get("outcome")
        if outcome != "live:50-bypass" or decision.get("direction") not in ("long", "short"):
            result["skipped"].append(
                {
                    "symbol": inst_id,
                    "reason": f"not_executable:{outcome}:{decision.get('direction')}",
                }
            )
            emit_stage(
                "M11",
                "decision.make_decision",
                inst_id,
                "skip",
                trace_id=trace,
                decision_id=did,
                mode="live",
                reason_category="wait_constraint_freeze",
                data={"outcome": outcome, "direction": decision.get("direction")},
                runtime=_RUNTIME,
                ts=now,
            )
            continue
        # 29 事件门禁（第一层）：反向 live 单不生成；shadow 落账不受影响
        veto = match_veto(inst_id, str(decision.get("direction") or ""))
        if veto:
            decision["vetoed"] = True
            result["skipped"].append(
                {
                    "symbol": inst_id,
                    "reason": veto.get("reason_code") or "EVENT_VETO_29",
                    "layer": veto.get("layer") or "class",
                }
            )
            result["vetoed"].append(
                {
                    "symbol": inst_id,
                    "direction": decision.get("direction"),
                    "veto_direction": veto.get("direction"),
                    "asset_class": veto.get("asset_class"),
                    "sector_id": veto.get("sector_id"),
                    "layer": veto.get("layer"),
                    "strength": veto.get("strength"),
                    "audit_id": veto.get("audit_id"),
                }
            )
            emit_stage(
                "M11",
                "run_live.veto",
                inst_id,
                "skip",
                trace_id=trace,
                decision_id=did,
                mode="live",
                reason_category="wait_constraint_freeze",
                data={"reason": "EVENT_VETO_29", **result["vetoed"][-1]},
                runtime=_RUNTIME,
                ts=now,
            )
            continue
        # 方向敞口闸门（止血）：读 43 包络 short/long/asset 计数上限 + net_bias，
        # 结合 22 账本本域持仓，拦截超限方向；只拦新增，不翻转、不平仓。
        if asset_class not in envelope_cache:
            # 方案 A：43 shadow / role=constraint / 过期信号不得作为实盘约束源（与 13 同口径）
            envelope_cache[asset_class] = load_envelope(asset_class, return_reason=True)
        envelope, envelope_reason = envelope_cache[asset_class]
        gate = evaluate_direction_gate(
            inst_id,
            asset_class,
            str(decision.get("direction") or ""),
            envelope,
            open_positions,
            inst_to_class=_INST_TO_CLASS,
            envelope_reason=envelope_reason,
        )
        if not gate["allowed"]:
            result["skipped"].append(
                {
                    "symbol": inst_id,
                    "reason": f"direction_gate:{gate['reason']}",
                    "direction": decision.get("direction"),
                }
            )
            emit_stage(
                "M11",
                "run_live.direction_gate",
                inst_id,
                "skip",
                trace_id=trace,
                decision_id=did,
                mode="live",
                reason_category="wait_constraint_freeze",
                data={"reason": gate["reason"], **gate["stats"]},
                runtime=_RUNTIME,
                ts=now,
            )
            continue
        if isinstance(decision.get("payload"), dict):
            decision["payload"]["direction_gate"] = gate
        decision["decision_id"] = did
        decision["mandate_id"] = mandate
        # SL/TP：50 按自身波动率（4H ATR%）声明，22 执行器优先级最高覆盖固定间距；
        # 取数失败时退回类别下限，保证决策始终携带合法 sl_pct/tp_pct
        sltp = resolve_sl_tp_pct(asset_class, atr_pct_for(inst_id))
        decision["sl_pct"] = sltp["sl_pct"]
        decision["tp_pct"] = sltp["tp_pct"]
        if isinstance(decision.get("payload"), dict):
            decision["payload"]["trace_id"] = trace
            decision["payload"]["sl_tp"] = sltp
        emit_stage(
            "M11",
            "decision.make_decision",
            inst_id,
            "pass",
            trace_id=trace,
            decision_id=decision["decision_id"],
            mode="live",
            data={
                "direction": decision.get("direction"),
                "confidence": decision.get("confidence"),
                "execution_rights": outcome,
                "mandate_id": mandate,
                "sl_pct": sltp["sl_pct"],
                "tp_pct": sltp["tp_pct"],
                "atr_pct": sltp["atr_pct"],
            },
            runtime=_RUNTIME,
            ts=now,
        )
        # M4-4：50 侧声明单笔名义上限，22 执行层取 min(13 定容, 本值)
        decision["notional_usdt"] = result["notional_usdt"]
        if isinstance(decision.get("payload"), dict):
            decision["payload"]["notional_usdt"] = result["notional_usdt"]
        result["decisions"].append(decision)

    if not result["decisions"]:
        result["status"] = "skipped"
        result["reason"] = "no_live_decisions（无满足执行权与方向的标的）"
        return result

    _atomic_write_text(
        out_dir / "latest.json",
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
    )
    lines: list[str] = []
    outbox = out_dir / "outbox.jsonl"
    if outbox.exists():
        lines = [ln for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for decision in result["decisions"]:
        lines.append(json.dumps(decision, ensure_ascii=False))
    _atomic_write_text(outbox, "\n".join(lines[-500:]) + "\n")
    for decision in result["decisions"]:
        payload = decision.get("payload") if isinstance(decision.get("payload"), dict) else {}
        emit_stage(
            "M12",
            "run_live.outbox",
            str(decision.get("symbol") or "?"),
            "pass",
            trace_id=str(payload.get("trace_id") or ""),
            decision_id=str(decision.get("decision_id") or ""),
            mode="live",
            data={"outbox": str(outbox.name)},
            runtime=_RUNTIME,
            ts=now,
        )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="50 live 决策调度入口")
    parser.add_argument("--bus-state", default=str(DEFAULT_BUS_STATE))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument(
        "--symbols",
        default="",
        help="显式标的清单（逗号分隔）；留空则按总线置信度动态选取",
    )
    parser.add_argument("--mandate", default=DEFAULT_MANDATE)
    parser.add_argument(
        "--factor-priors",
        choices=("on", "off"),
        default=DEFAULT_FACTOR_PRIORS,
        help="M4-4 因子先验 overlay 开关（live 默认 on；off 等价回滚）",
    )
    parser.add_argument(
        "--coef",
        type=float,
        default=None,
        help=f"预注册系数，候选 {sorted(COEF_CANDIDATES)}；缺省 {COEF_DEFAULT}",
    )
    parser.add_argument(
        "--notional-usdt",
        type=float,
        default=DEFAULT_NOTIONAL_USDT,
        help="M4-4 小额验证：单笔名义上限（USDT）",
    )
    args = parser.parse_args()

    # 把灰度参数显式落到进程环境，供 adapters 层读取（与 shadow 通道隔离）
    os.environ[ENABLE_ENV] = "1" if args.factor_priors == "on" else "0"
    if args.coef is not None:
        if args.coef not in COEF_CANDIDATES:
            parser.error(f"--coef 必须属于预注册候选集 {sorted(COEF_CANDIDATES)}")
        os.environ[COEF_ENV] = str(args.coef)
    if not (0 < args.notional_usdt <= MAX_DECLARED_NOTIONAL_USDT):
        parser.error(
            f"--notional-usdt 必须落在 (0, {MAX_DECLARED_NOTIONAL_USDT:.0f}] USDT（22 执行层："
            "单笔保证金下限 100U × 3x 杠杆 = 名义 300 起；指数类由 22 按类别抬到 150–450）"
        )

    symbols = tuple(s for s in args.symbols.split(",") if s.strip())
    result = run(
        Path(args.bus_state),
        Path(args.out_dir),
        symbols,
        args.mandate,
        notional_usdt=args.notional_usdt,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
