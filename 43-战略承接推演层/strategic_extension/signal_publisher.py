# -*- coding: utf-8 -*-
"""43 层信号发布适配器（P4 正式接入，43 侧先行落地）。

按 42 层 SPEC §二 统一 SignalSchema 规范，将 43 层五维评分 + 四档决策 +
war_state 转换为 strategic_extension 信号，落盘为 JSON 产出物。

接入规范（42 层 SPEC §21.1/21.4）：
- source: strategic_extension（主网络侧路径，与 11 系统 bcrm 路径互不叠加权重）
- horizon: days/weeks（long 档，战略评估）
- 影子期标记 shadow: true（42 层 SignalBus 落地前不参与矛盾裁决权重）
- fail-open：任何异常返回保守默认信号（direction=neutral, confidence=0.0）

红线：只产建议不产交易信号；不绕过 13 系统风控。
"""

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from strategic_extension.domain_semantics import (
    semantic_descriptions,
    semantic_total,
    to_semantic_scores,
)
from strategic_extension.five_domain_feature_computer import (
    ASSET_CLASSES,
    FiveDomainFeatureComputer,
)
from strategic_extension.per_token_data import PerTokenDataBuilder
from strategic_extension.sentiment_channel import compute_market_sentiment_score
from strategic_extension.strategic_elements_deriver import element_comparison
from strategic_extension.token_universe import get_universe

# 信号产出物路径（43 模块 runtime 目录）
_SIGNAL_OUTPUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "runtime",
    "strategic_extension_signal.json",
)

# 四要素推演历史记录路径（JSONL，训练数据积累，SPEC §13.3 长期闭环）
_ELEMENTS_HISTORY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "runtime",
    "strategic_elements_history.jsonl",
)

# 五维权重（SPEC §二 预注册固定值）
_DOMAIN_WEIGHTS = {"dao": 0.30, "tian": 0.15, "di": 0.25, "jiang": 0.15, "fa": 0.15}

# ── P1-4 逐币信号发布（shadow）──
# 与 11 BCRM2.0 共用币种池，逐币一条 JSONL；旧单文件 strategic_extension_signal.json 保留兼容
_PER_TOKEN_OUTPUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "runtime",
    "strategic_extension_signals.jsonl",
)
_PER_TOKEN_SKIPPED_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "runtime",
    "strategic_extension_signals_skipped.jsonl",
)
# 40 全局宏观约束（只读；缺失时 constraint_ref 标注 unavailable，不阻断逐币计算）
_MACRO_CONSTRAINT_PATH = os.environ.get("MACRO_CONSTRAINT_PATH") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "40-周期神经网络系统",
    "macro_constraint.json",
)
# 默认值占比上限（SPEC §6.2 P0 冻结，禁止为凑信号放宽）
STRATEGIC_DEFAULT_RATIO_MAX = 0.40
# 发布闸门：可发布率下限（对准 BCRM2 共享池，SPEC §9.3 P1）
_MIN_PUBLISH_RATE = 0.80

# 四档决策阈值（SPEC §三）
_TIER_ATTACK = 75
_TIER_DEFEND = 60
_TIER_LIGHT = 50

# 方向倾斜阈值：五维是分位型评分（50=中性），历史总分长期贴 50
# （2026-10-29~11-13 共 721 次发布，100% total=51 → 原 65/45 永远 neutral）。
# 方向只表达"相对 50 的倾斜幅度"，与四档仓位分级解耦；±3 为最小可分辨倾斜。
_DIR_LONG = 53
_DIR_SHORT = 47


def _tier_of(total: int) -> Dict[str, Any]:
    """总分 → 四档决策（SPEC §三）。"""
    if total >= _TIER_ATTACK:
        return {"tier": "attack", "position_band": "80-100%", "war_state": "ACTIVE"}
    if total >= _TIER_DEFEND:
        return {"tier": "defend", "position_band": "20-50%", "war_state": "ACTIVE"}
    if total >= _TIER_LIGHT:
        return {"tier": "light_defense", "position_band": "0-20%", "war_state": "FREEZE"}
    return {"tier": "full_freeze", "position_band": "0%", "war_state": "FREEZE"}


def _direction_of(total: int, dao: int) -> str:
    """方向判定：总分倾斜 + 道维一票否决（dao<40 → neutral）。"""
    if dao < 40:
        return "neutral"
    if total >= _DIR_LONG:
        return "long"
    if total <= _DIR_SHORT:
        return "short"
    return "neutral"


def _confidence_of(total: int) -> float:
    """置信度：总分偏离 50 的程度归一（0.5 基准，±25 分打满）。"""
    return round(max(0.0, min(1.0, 0.5 + (total - 50) / 50.0)), 4)


def _risk_exposure_hint(tier: str) -> float:
    """风险敞口提示：四档 → [0,1]（仅建议，13 系统门禁兜底）。"""
    return {
        "attack": 0.8,
        "defend": 0.35,
        "light_defense": 0.1,
        "full_freeze": 0.0,
    }.get(tier, 0.0)


# ── R0-3 shadow 解除门禁（PLAN-NN闭环链施工 WP-R0；预注册条件，禁止临时放宽）──
_RUNTIME_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runtime")
_GATE_STATE_PATH = os.path.join(_RUNTIME_DIR, "shadow_gate_state.json")
_GATE_AUDIT_PATH = os.path.join(_RUNTIME_DIR, "shadow_gate_audit.jsonl")
_GATE_REQUIRED_DAYS = 7  # 连续 7 天五维非默认
_GATE_P3_MIN_RATE = 0.95  # P3 一致性 ≥95%


def _evaluate_p3_consistency() -> Dict[str, Any]:
    """P3 一致性：现场复算黄金向量（11 原实现已删除，不再依赖历史报告文件）。"""
    from strategic_extension.p3_gate import evaluate_golden

    return evaluate_golden(min_rate=_GATE_P3_MIN_RATE)


def _shadow_gate_decision(
    now: datetime, crypto_scores: Dict[str, Any], bridge_on: bool
) -> "tuple[bool, Dict[str, Any]]":
    """shadow 解除条件（预注册，两条件同时满足才解除）：

    1) 连续 7 天五维非默认：CYCLE_STATE_BRIDGE 开启且 crypto_usdt 的
       天/地/将/法四维任一 ≠ 50（50 为 fail-open 默认值，≠50 证明 40→43 承接生效）
    2) P3 迁移一致性 ≥95%：现场复算 `tests/golden/` 黄金向量一致率 ≥ 0.95
       （11 原实现已删除，改用可重复的向量比对，不再依赖外部报告文件）

    fail-open：任何异常/向量漂移 → shadow 保持 True。解除瞬间写 released 审计事件。
    """
    audit: Dict[str, Any] = {
        "ts": now.isoformat(),
        "bridge_on": bool(bridge_on),
        "qualifying_today": False,
        "consecutive_days": 0,
        "p3_rate": None,
        "p3_ok": False,
        "shadow": True,
        "released": False,
    }
    try:
        # 条件 1：当日是否达标
        non_default = any(
            (crypto_scores or {}).get(d, 50) != 50 for d in ("tian", "di", "jiang", "fa")
        )
        qualifying = bool(bridge_on) and non_default
        audit["qualifying_today"] = qualifying

        state: Dict[str, Any] = {}
        if os.path.exists(_GATE_STATE_PATH):
            with open(_GATE_STATE_PATH, encoding="utf-8") as f:
                state = json.load(f)
        days = int(state.get("consecutive_days") or 0)
        today = now.date().isoformat()
        yesterday = (now.date() - timedelta(days=1)).isoformat()
        if qualifying:
            last = state.get("last_qualifying_date")
            if last == today:
                pass  # 当日重复发布不累加
            elif last == yesterday:
                days += 1
            else:
                days = 1
            state = {"consecutive_days": days, "last_qualifying_date": today}
        elif state.get("last_qualifying_date") == today:
            # 同一发布周期内可能先由单信号、再由逐币入口调用门禁；
            # 当日已达标时，后续默认输入的调用不得把计数清零。
            days = int(state.get("consecutive_days") or 0)
            state = {"consecutive_days": days, "last_qualifying_date": today}
        else:
            state = {"consecutive_days": 0, "last_qualifying_date": None}
            days = 0
        audit["consecutive_days"] = days
        os.makedirs(_RUNTIME_DIR, exist_ok=True)
        with open(_GATE_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

        # 条件 2：P3 迁移一致性（现场复算黄金向量，可重复、无时效依赖）
        report = _evaluate_p3_consistency()
        rate = float(report.get("consistency_rate") or 0.0)
        audit["p3_rate"] = rate
        audit["p3_source"] = report.get("source") or "golden-vectors"
        audit["p3_matches"] = report.get("matches")
        audit["p3_total"] = report.get("total")
        audit["p3_ok"] = bool(rate >= _GATE_P3_MIN_RATE)

        released = bool(days >= _GATE_REQUIRED_DAYS and audit["p3_ok"])
        audit["shadow"] = not released
        audit["released"] = released
        with open(_GATE_AUDIT_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(audit, ensure_ascii=False, sort_keys=True) + "\n")
        return audit["shadow"], audit
    except Exception as exc:  # noqa: BLE001  fail-open：门禁故障不解除 shadow
        audit["shadow"] = True
        audit["error"] = str(exc)
        try:
            with open(_GATE_AUDIT_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(audit, ensure_ascii=False, sort_keys=True) + "\n")
        except Exception:  # noqa: BLE001
            pass
        return True, audit


def build_signal(
    coin_data: Optional[Dict[str, Any]] = None,
    system_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构建 strategic_extension 信号（统一 SignalSchema）。"""
    now = datetime.now(timezone.utc)
    try:
        computer = FiveDomainFeatureComputer()
        scores = computer.compute(coin_data, system_state)

        # P5 四要素推演 + 分支对比（fail-open：异常时 payload 中该字段缺失）
        strategic_elements = None
        try:
            strategic_elements = element_comparison(coin_data, system_state)
        except Exception:  # noqa: BLE001
            strategic_elements = None
            try:
                import sys as _sys

                _repo_root = os.path.dirname(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                )
                _sys.path.insert(0, os.path.join(_repo_root, "42-神经网络交易协调层"))
                from degraded_events import record_degraded_event

                record_degraded_event(
                    "43",
                    "element_comparison",
                    "bridge_closed_using_defaults",
                    "element_comparison raised, strategic_elements=None",
                )
            except Exception:  # noqa: BLE001
                pass

        # v1.2 语义五维（交易市场语义命名 + 新权重总分）+ 自建情绪通道（fail-open）
        semantic_view = None
        try:
            main_scores = scores.get("crypto_usdt") or {}
            semantic_view = {
                "scores": to_semantic_scores(main_scores),
                "total": semantic_total(main_scores),
                "weights": {
                    "macro_policy": 0.20,
                    "technical": 0.25,
                    "capital_flow": 0.20,
                    "market_sentiment": 0.15,
                    "fundamental": 0.20,
                },
                "descriptions": semantic_descriptions(),
                "sentiment_channel": compute_market_sentiment_score(),
            }
        except Exception:  # noqa: BLE001
            semantic_view = None

        # R1a：四档约束包络（tier → 杠杆/资产数量/多空数量/净偏置）
        _TIER_CONSTRAINTS = {
            "attack": {
                "leverage_cap": 5,
                "asset_count_cap": 8,
                "long_count_cap": 6,
                "short_count_cap": 4,
                "net_bias": 0.2,
            },
            "defend": {
                "leverage_cap": 3,
                "asset_count_cap": 5,
                "long_count_cap": 4,
                "short_count_cap": 3,
                "net_bias": 0.0,
            },
            "light_defense": {
                "leverage_cap": 2,
                "asset_count_cap": 3,
                "long_count_cap": 2,
                "short_count_cap": 1,
                "net_bias": -0.2,
            },
            "full_freeze": {
                "leverage_cap": 1,
                "asset_count_cap": 0,
                "long_count_cap": 0,
                "short_count_cap": 0,
                "net_bias": 0.0,
            },
        }
        per_class = {}
        for cls in ASSET_CLASSES:
            s = scores.get(cls) or {}
            total = int(round(sum(s.get(d, 50) * w for d, w in _DOMAIN_WEIGHTS.items())))
            tier_info = _tier_of(total)
            _tc = _TIER_CONSTRAINTS.get(tier_info["tier"], _TIER_CONSTRAINTS["full_freeze"])
            per_class[cls] = {
                "five_scores": s,
                "total": total,
                "tier": tier_info["tier"],
                "position_band": tier_info["position_band"],
                "war_state": tier_info["war_state"],
                "direction": _direction_of(total, s.get("dao", 50)),
                "confidence": _confidence_of(total),
                "risk_exposure_hint": _risk_exposure_hint(tier_info["tier"]),
                "leverage_cap": _tc["leverage_cap"],
                "asset_count_cap": _tc["asset_count_cap"],
                "long_count_cap": _tc["long_count_cap"],
                "short_count_cap": _tc["short_count_cap"],
                "net_bias": _tc["net_bias"],
            }

        # 主信号取 crypto_usdt 类（当前白名单仅 BTC）
        main = per_class.get("crypto_usdt") or {}
        # R0-3：shadow 解除门禁（预注册条件，fail-open 保持 shadow=True）
        bridge_on = bool(getattr(computer, "enable_cycle_state_bridge", False))
        shadow, gate_audit = _shadow_gate_decision(now, scores.get("crypto_usdt") or {}, bridge_on)
        signal = {
            "signal_id": "sig_{}_{}".format(now.strftime("%Y%m%d"), uuid.uuid4().hex[:8]),
            "source": "strategic_extension",
            "ts": now.isoformat(),
            "symbol": "BTC/USDT",
            "direction": main.get("direction", "neutral"),
            "confidence": main.get("confidence", 0.0),
            "horizon": "days",
            "risk_exposure_hint": main.get("risk_exposure_hint", 0.0),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "shadow": shadow,
            "payload": {
                "per_asset_class": per_class,
                "asset_groups": {cls: [cls] for cls in ASSET_CLASSES},
                "strategic_elements": strategic_elements,
                "semantic_view": semantic_view,
                "bridge_switch": bridge_on,
                "shadow_gate": {
                    "qualifying_today": gate_audit.get("qualifying_today"),
                    "consecutive_days": gate_audit.get("consecutive_days"),
                    "p3_rate": gate_audit.get("p3_rate"),
                    "p3_ok": gate_audit.get("p3_ok"),
                    "p3_source": gate_audit.get("p3_source"),
                },
                "disclaimer": "战略建议非交易信号；13 系统风控门禁兜底",
            },
        }
        return signal
    except Exception:  # noqa: BLE001  fail-open：保守默认信号
        return {
            "signal_id": "sig_{}_{}".format(now.strftime("%Y%m%d"), uuid.uuid4().hex[:8]),
            "source": "strategic_extension",
            "ts": now.isoformat(),
            "symbol": "BTC/USDT",
            "direction": "neutral",
            "confidence": 0.0,
            "horizon": "days",
            "risk_exposure_hint": 0.0,
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "shadow": True,
            "payload": {"fail_open": True},
        }


def _load_macro_constraint(path: Optional[str] = None) -> Dict[str, Any]:
    """只读加载 40 约束（fail-open 返回空 dict；缺字段不猜）。"""
    p = path or os.environ.get("MACRO_CONSTRAINT_PATH") or _MACRO_CONSTRAINT_PATH
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(data, dict) or data.get("schema") != "macro_constraint.v1":
        return {}
    if not isinstance(data.get("caps"), dict):
        return {}
    return data


def _constraint_ref(constraint: Optional[Dict[str, Any]]) -> str:
    gen = (constraint or {}).get("generated_at")
    return "macro_constraint.v1@{}".format(gen) if gen else "macro_constraint.v1@unavailable"


def _constraint_status(path: Optional[str] = None) -> str:
    """40 宏观约束可观测状态：ok / missing / invalid_json / schema_mismatch / caps_missing。

    仅用于诊断（本地缺失属预期；云端可用它区分“未产出”和“产出但不合格”）。
    """
    p = path or os.environ.get("MACRO_CONSTRAINT_PATH") or _MACRO_CONSTRAINT_PATH
    if not os.path.exists(p):
        return "missing"
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:  # noqa: BLE001
        return "invalid_json"
    if not isinstance(data, dict) or data.get("schema") != "macro_constraint.v1":
        return "schema_mismatch"
    if not isinstance(data.get("caps"), dict):
        return "caps_missing"
    return "ok"


def build_per_token_signal(
    data: Dict[str, Any],
    system_state: Optional[Dict[str, Any]] = None,
    constraint: Optional[Dict[str, Any]] = None,
    computer: Optional[Any] = None,
    now: Optional[datetime] = None,
    shadow: bool = True,
) -> "tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]":
    """逐币信号构建：返回 (signal, skipped_record)，两者恰一为 None。

    准入（SPEC §6.2）：上游数据无 skipped_reason；MA200/washout 至少一项有效；
    default_ratio ≤ STRATEGIC_DEFAULT_RATIO_MAX。不满足只写 skipped_reason，不发信号。

    `shadow` 由发布层统一门禁结果传入；直接调用默认保持 shadow=True（安全默认）。
    """
    now = now or datetime.now(timezone.utc)
    symbol = str(data.get("symbol") or "").strip().upper()
    pair = data.get("pair") or (f"{symbol}/USDT" if symbol else "")
    asset_class = data.get("asset_class")

    def _skip(reason, default_ratio=None, scores=None):
        return None, {
            "ts": now.isoformat(),
            "symbol": pair or symbol,
            "asset_class": asset_class,
            "skipped_reason": reason,
            "default_ratio": default_ratio,
            "five_scores": scores,
            "inputs": data.get("inputs") or {},
        }

    if data.get("skipped_reason"):
        return _skip(data["skipped_reason"])
    inputs = data.get("inputs") or {}
    ma200 = inputs.get("ma200") or {}
    washout = inputs.get("washout") or {}
    if not (ma200.get("available") or washout.get("available")):
        return _skip("no_macro_inputs")
    if not isinstance(data.get("coin_data"), dict):
        return _skip("no_coin_data")

    comp = computer or FiveDomainFeatureComputer()
    try:
        out = comp.compute_for_symbol(
            data["coin_data"], asset_class, system_state=system_state, symbol=symbol or None
        )
    except Exception:  # noqa: BLE001  单币失败不阻断其他币
        return _skip("compute_failed")

    scores = out.get("scores") or {}
    default_ratio = float(out.get("default_ratio") or 0.0)
    if default_ratio > STRATEGIC_DEFAULT_RATIO_MAX:
        return _skip("default_ratio_exceeded", default_ratio=default_ratio, scores=scores)

    total = int(round(sum(scores.get(d, 50) * w for d, w in _DOMAIN_WEIGHTS.items())))
    direction = _direction_of(total, scores.get("dao", 50))
    confidence = round(_confidence_of(total) * (1 - default_ratio), 4)
    # direction_bias 消费点已统一收在 13 执行 envelope（硬约束 VM-1796204891652），
    # 43 不再裁剪逐币方向幅度；constraint_clip 恒为 None，保留字段兼容下游审计。
    constraint_clip = None

    inputs_used = []
    if constraint:
        inputs_used.append("macro_constraint")
    if washout.get("available"):
        inputs_used.append("washout")
    if ma200.get("available"):
        inputs_used.append("ma200")
    if (inputs.get("kline") or {}).get("available"):
        inputs_used.append("kline")

    signal = {
        "signal_id": "sig_{}_{}_{}".format(
            now.strftime("%Y%m%d"), symbol or "NA", uuid.uuid4().hex[:8]
        ),
        "source": "43-strategic",
        "role": "macro_factor",
        "family": "40-family",
        "parent": "40",
        "constraint_ref": _constraint_ref(constraint),
        "ts": now.isoformat(),
        "symbol": pair or symbol,
        "direction": direction,
        "confidence": confidence,
        "horizon": "days",
        "risk_exposure_hint": confidence,
        "expires_at": (now + timedelta(hours=24)).isoformat(),
        "shadow": bool(shadow),
        "payload": {
            "asset_class": asset_class,
            "five_scores": scores,
            "inputs_used": inputs_used,
            "default_ratio": default_ratio,
            "defaulted_submetrics": out.get("defaulted_submetrics") or [],
            "constraint_clip": constraint_clip,
        },
    }
    return signal, None


def _write_jsonl(path: str, records: list) -> bool:
    """原子重写 JSONL（临时文件 + replace）；失败 fail-open 返回 False。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        os.replace(tmp, path)
        return True
    except Exception:  # noqa: BLE001
        return False


def publish_per_token(
    symbols: Optional[list] = None,
    datas: Optional[list] = None,
    system_state: Optional[Dict[str, Any]] = None,
    system_states: Optional[list] = None,
    output_path: Optional[str] = None,
    skipped_output_path: Optional[str] = None,
    now: Optional[datetime] = None,
    builder: Optional[Any] = None,
    computer: Optional[Any] = None,
    constraint: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """逐币发布：默认读 11 共享池 → 装配逐币输入 → 每条信号/跳过落 JSONL。"""
    now = now or datetime.now(timezone.utc)
    constraint = _load_macro_constraint() if constraint is None else constraint
    if datas is None:
        if symbols is None:
            symbols = get_universe().get("symbols") or []
        data_builder = builder or PerTokenDataBuilder()
        datas = [data_builder.build(s) for s in symbols]

    comp = computer or FiveDomainFeatureComputer()
    signals, skipped = [], []
    for idx, data in enumerate(datas):
        state = (
            system_states[idx]
            if system_states is not None and idx < len(system_states)
            else system_state
        )
        signal, skip = build_per_token_signal(
            data, system_state=state, constraint=constraint, computer=comp, now=now
        )
        if signal is not None:
            signals.append(signal)
        elif skip is not None:
            skipped.append(skip)

    # 统一 shadow 门禁：逐币信号与 BTC 单信号共用同一状态机/审计（同日不重复计数）
    shadow = True
    gate_audit: Dict[str, Any] = {}
    if signals:
        bridge_on = bool(getattr(comp, "enable_cycle_state_bridge", False))
        crypto_scores = next(
            (
                (s.get("payload") or {}).get("five_scores") or {}
                for s in signals
                if (s.get("payload") or {}).get("asset_class") == "crypto_usdt"
            ),
            {},
        )
        shadow, gate_audit = _shadow_gate_decision(now, crypto_scores, bridge_on)
        gate_payload = {
            "qualifying_today": gate_audit.get("qualifying_today"),
            "consecutive_days": gate_audit.get("consecutive_days"),
            "p3_rate": gate_audit.get("p3_rate"),
            "p3_ok": gate_audit.get("p3_ok"),
            "p3_source": gate_audit.get("p3_source"),
        }
        for signal in signals:
            signal["shadow"] = shadow
            signal.setdefault("payload", {})["shadow_gate"] = gate_payload

    out_path = output_path or _PER_TOKEN_OUTPUT_PATH
    skip_path = skipped_output_path or _PER_TOKEN_SKIPPED_PATH
    written = _write_jsonl(out_path, signals)
    skipped_written = _write_jsonl(skip_path, skipped)

    by_reason: Dict[str, int] = {}
    for record in skipped:
        reason = record.get("skipped_reason") or "unknown"
        by_reason[reason] = by_reason.get(reason, 0) + 1

    default_ratios = [float((s.get("payload") or {}).get("default_ratio") or 0.0) for s in signals]
    publish_rate = round(len(signals) / len(datas), 4) if datas else 0.0
    summary = {
        "ts": now.isoformat(),
        "constraint_ref": _constraint_ref(constraint),
        "constraint_status": _constraint_status(),
        "shadow": shadow,
        "total": len(datas),
        "published": len(signals),
        "skipped": len(skipped),
        "by_reason": by_reason,
        "output_path": out_path,
        "skipped_output_path": skip_path,
        "output_written": written,
        "skipped_written": skipped_written,
        "publish_rate": publish_rate,
        "max_published_default_ratio": round(max(default_ratios), 4) if default_ratios else None,
        "gate": {
            "min_publish_rate": _MIN_PUBLISH_RATE,
            "publish_rate_ok": bool(publish_rate >= _MIN_PUBLISH_RATE),
            "max_default_ratio": STRATEGIC_DEFAULT_RATIO_MAX,
            "default_ratio_ok": bool(
                default_ratios and max(default_ratios) <= STRATEGIC_DEFAULT_RATIO_MAX
            ),
        },
    }
    try:  # M4 逐币发布观测（FAIL-OPEN）
        from strategic_extension.chain_emit import emit as _emit_mnn

        _emit_mnn(
            "M4",
            "signal_publisher.publish_per_token",
            "pass",
            data={
                "published": summary["published"],
                "skipped": summary["skipped"],
                "by_reason": by_reason,
                "publish_rate": summary["publish_rate"],
            },
        )
    except Exception:  # noqa: BLE001
        pass
    return summary


def _append_elements_history(signal: Dict[str, Any]) -> None:
    """四要素推演历史记录追加落盘（JSONL，fail-open 不阻断发布）。

    记录字段：时间戳/信号ID/四要素推演结果/分支对比/分歧触发标记。
    用途：训练数据积累（SPEC §13.3 长期闭环：推演→执行→反馈→再训练）。
    """
    try:
        elements = (signal.get("payload") or {}).get("strategic_elements")
        if not elements:
            return
        record = {
            "ts": signal.get("ts"),
            "signal_id": signal.get("signal_id"),
            "direction": signal.get("direction"),
            "confidence": signal.get("confidence"),
            "strategic_elements": elements,
        }
        os.makedirs(os.path.dirname(_ELEMENTS_HISTORY_PATH), exist_ok=True)
        with open(_ELEMENTS_HISTORY_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001  历史记录失败不阻断发布
        pass


def publish(
    coin_data: Optional[Dict[str, Any]] = None,
    system_state: Optional[Dict[str, Any]] = None,
    output_path: Optional[str] = None,
) -> Dict[str, Any]:
    """构建信号并原子落盘（写临时文件后 rename）。"""
    signal = build_signal(coin_data, system_state)
    path = output_path or _SIGNAL_OUTPUT_PATH
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(signal, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001  落盘失败不阻断信号返回
        pass
    _append_elements_history(signal)
    # M4 战略发布事件（15 TD §14，FAIL-OPEN）
    try:
        from strategic_extension.chain_emit import emit as _emit_mnn

        payload = signal.get("payload") if isinstance(signal.get("payload"), dict) else {}
        per = (
            payload.get("per_asset_class")
            if isinstance(payload.get("per_asset_class"), dict)
            else {}
        )
        _emit_mnn(
            "M4",
            "signal_publisher.publish",
            "pass",
            data={
                "shadow": bool(signal.get("shadow")),
                "bridge_switch": bool(payload.get("bridge_switch")),
                "per_asset_class": {
                    str(k): {
                        "total": (v or {}).get("total"),
                        "war_state": (v or {}).get("war_state"),
                    }
                    for k, v in per.items()
                    if isinstance(v, dict)
                },
            },
        )
    except Exception:  # noqa: BLE001  观测失败不影响发布
        pass
    return signal


if __name__ == "__main__":
    signal = publish()
    # P1-4 逐币 shadow 发布（默认关闭；部署/验证时显式 STRATEGIC_PER_TOKEN_ENABLED=1）
    if os.environ.get("STRATEGIC_PER_TOKEN_ENABLED", "0") == "1":
        try:
            from strategic_extension.per_token_pipeline import (
                publish_per_token_with_evidence,
            )

            signal["per_token_publish"] = publish_per_token_with_evidence()
        except Exception as exc:  # noqa: BLE001  fail-open：逐币失败不阻断旧单文件发布
            signal["per_token_publish"] = {"error": str(exc)}
    print(json.dumps(signal, ensure_ascii=False, indent=2))
