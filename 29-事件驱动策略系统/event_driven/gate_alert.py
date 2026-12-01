"""gate_alert — 把 VetoState 压成飞书预警载荷（影子模式也发，明确“未执行”）。

定位：29 事件门禁的**只读**告警渲染层。输入 ``runtime/event_veto_state.json``
的 state dict，输出 ``feishu_alert.send_alert`` 所需参数；不读外部行情、不改状态。

口径：
    * 影子模式：标题带「影子预警」，详情明确“未拦截、未平仓，仅供预警参考”；
    * 实盘模式：标题为「事件门禁激活」，平仓档触发时级别升为 error；
    * 触发原因、方向、强度、阈值、赛道目标、M1 影子概率/意图全部写清，
      方便不执行时人工判断“这次该不该拦/该不该平”。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

__all__ = ["build_gate_alert"]

_MAX_ITEMS = 6
_INTENT_LABELS = {
    "block_long": "拦多",
    "block_short": "拦空",
    "close_long": "平多",
    "close_short": "平空",
}


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _target_lines(
    targets: Iterable[Mapping[str, Any]], *, close_on: float
) -> tuple[list[str], list[str]]:
    lines: list[str] = []
    closes: list[str] = []
    items = [item for item in targets or [] if isinstance(item, Mapping)]
    for item in items[:_MAX_ITEMS]:
        asset = str(item.get("asset_class") or item.get("sector_id") or "-")
        direction = str(item.get("direction") or "-")
        strength = _to_float(item.get("strength"))
        symbols = [str(s) for s in (item.get("symbols") or []) if s][:3]
        symbol_text = f"({','.join(symbols)})" if symbols else ""
        marker = " [平仓档]" if strength >= close_on else ""
        lines.append(f"{asset}:{direction}@{strength:.2f}{symbol_text}{marker}")
        if strength >= close_on:
            closes.append(f"{asset}:{direction}@{strength:.2f}")
    if len(items) > _MAX_ITEMS:
        lines.append(f"…等 {len(items)} 个")
    return lines, closes


def _news_lines(component: Any, *, limit: int = 3) -> tuple[list[str], int]:
    """真实新闻条目 → 可读行（带方向与重要度）；按重要度倒序。"""
    if not isinstance(component, Mapping):
        return [], 0
    events = [item for item in (component.get("events") or []) if isinstance(item, Mapping)]
    events = [item for item in events if item.get("title")]
    events.sort(key=lambda item: _to_float(item.get("importance")), reverse=True)
    lines: list[str] = []
    for item in events[:limit]:
        signs = item.get("signs") if isinstance(item.get("signs"), Mapping) else {}
        dirs = "/".join(
            f"{bucket}{'多' if _to_float(value) > 0 else '空'}"
            for bucket, value in list(signs.items())[:2]
        )
        title = str(item.get("title") or "").strip()
        if len(title) > 38:
            title = title[:36] + "…"
        importance = _to_float(item.get("importance"))
        prefix = f"{dirs} " if dirs else ""
        lines.append(f"{prefix}{title}（imp {importance:.0f}）")
    return lines, len(events)


def _m1_lines(component: Any) -> tuple[str, str, str]:
    if not isinstance(component, Mapping) or not component:
        return ("未启用", "-", "-")
    status = (
        f"available={bool(component.get('available'))} "
        f"shadow_allowed={bool(component.get('shadow_allowed'))} "
        f"live_allowed={bool(component.get('live_allowed'))}"
    )
    probabilities = (
        component.get("probabilities")
        if isinstance(component.get("probabilities"), Mapping)
        else {}
    )
    probs = ", ".join(
        f"{bucket}={_to_float(value):.2f}"
        for bucket, value in list(probabilities.items())[:_MAX_ITEMS]
    )
    shadow = (
        component.get("shadow_veto") if isinstance(component.get("shadow_veto"), Mapping) else {}
    )
    intents: list[str] = []
    for bucket, item in list(shadow.items())[:_MAX_ITEMS]:
        if not isinstance(item, Mapping):
            continue
        rule = item.get("rule") if isinstance(item.get("rule"), Mapping) else {}
        model = item.get("model") if isinstance(item.get("model"), Mapping) else {}
        rule_on = [_INTENT_LABELS.get(key, key) for key, value in rule.items() if value]
        model_on = [_INTENT_LABELS.get(key, key) for key, value in model.items() if value]
        intents.append(
            f"{bucket}:rule[{','.join(rule_on) or '-'}] model[{','.join(model_on) or '-'}]"
        )
    return (status, probs or "-", "; ".join(intents) or "-")


def build_gate_alert(state: Mapping[str, Any]) -> dict:
    """state → ``send_alert`` kwargs；所有字段均为只读渲染。"""
    state = state if isinstance(state, Mapping) else {}
    mode = str(state.get("mode") or "shadow")
    shadow = mode != "live"

    thresholds = state.get("thresholds") if isinstance(state.get("thresholds"), Mapping) else {}
    on = _to_float(thresholds.get("on"), 0.75)
    off = _to_float(thresholds.get("off"), 0.55)
    close_on = _to_float(thresholds.get("close"), 0.85)

    target_lines, close_lines = _target_lines(state.get("targets") or [], close_on=close_on)
    sector_lines, sector_closes = _target_lines(
        state.get("sector_targets") or [], close_on=close_on
    )
    would_close = close_lines + sector_closes

    if would_close:
        risk = "高·平仓档"
    elif target_lines or sector_lines:
        risk = "中·拦截档"
    else:
        risk = "提示"

    reason = str(state.get("reason") or "-")
    targets_summary = ", ".join(target_lines) or "-"
    sector_summary = ", ".join(sector_lines) or "-"
    components = state.get("components") if isinstance(state.get("components"), Mapping) else {}
    m1_status, m1_probs, m1_intents = _m1_lines(components.get("m1") if components else None)
    news_lines, news_count = _news_lines(components.get("news") if components else None)
    news_text = "；".join(news_lines) or "-"

    head = "【影子预警·未执行】" if shadow else "【实盘】"
    message = (
        f"{head}29 风险信号触发（{risk}）\n"
        f"目标：{targets_summary if targets_summary != '-' else sector_summary}\n"
        f"原因：{reason}"
    )
    if news_lines:
        message += f"\n新闻：{news_lines[0]}"

    details = {
        "模式": "影子（只预警，不拦截/不平仓）" if shadow else "实盘",
        "风险等级": risk,
        "触发原因": reason,
        "触发时间": str(state.get("updated_at") or "-"),
        "活跃方向": str(state.get("active_direction") or "-"),
        "阈值": f"on={on:.2f} off={off:.2f} close={close_on:.2f}",
        "类别目标": targets_summary,
        "赛道目标": sector_summary,
        "平仓档": ", ".join(would_close) or "未触发",
        "新闻条数": str(news_count),
        "关键新闻": news_text,
        "M1状态": m1_status,
        "M1概率": m1_probs,
        "M1影子意图": m1_intents,
        "审计ID": str(state.get("audit_id") or "-"),
        "说明": (
            "影子模式：未拦截开仓、未执行平仓；本条仅供预警参考"
            if shadow
            else "实盘模式：按状态机执行拦截/平仓"
        ),
    }

    level = "warning"
    if not shadow and would_close:
        level = "error"

    return {
        "alert_type": "trading",
        "level": level,
        "message": message,
        "details": details,
        "system": "event-gate-shadow" if shadow else "event-gate",
    }
