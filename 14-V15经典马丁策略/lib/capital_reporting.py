"""V15 月度资金优化报告格式化与监控接收器通知。

当前阶段风险评估器尚未接入，优化结果只作为“策略参数提案”推送，不自动写回
实盘配置。通知走 15-监控告警系统的本机 receiver（``POST /notify``），由监控
系统统一路由飞书；本模块不直接持有飞书凭证。
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Dict, Optional

DEFAULT_MONITOR_NOTIFY_URL = "http://127.0.0.1:9098/notify"
MAX_TEXT_LEN = 3200

_PARAM_LABELS = {
    "trailing_atr_mult": "移动止盈ATR倍数",
    "trailing_start_ratio": "移动止盈启动比例",
    "elder_ray_floor": "Elder-Ray下限",
    "elder_ray_ceil": "Elder-Ray上限",
    "btc_windvane_confirm_days": "BTC风向标确认天数",
    "max_base_holding_hours": "底仓最大持仓(h)",
    "max_post_addon_hours": "加仓后最大持仓(h)",
    "golden_window_hours": "黄金窗口(h)",
    "base_position_pct": "底仓比例",
    "leverage": "杠杆",
    "addon1_pct": "加仓1比例",
    "addon2_pct": "加仓2比例",
    "addon3_pct": "加仓3比例",
    "max_concurrent_positions": "最大持仓数",
}


def _fmt_value(value: Any) -> str:
    if isinstance(value, float):
        if 0 < abs(value) < 1:
            return f"{value:.3f}".rstrip("0").rstrip(".")
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def _changed_params(current: Dict[str, Any], proposed: Dict[str, Any]) -> list[str]:
    lines = []
    for key, new_value in proposed.items():
        old_value = current.get(key)
        if old_value is None:
            continue
        try:
            changed = abs(float(old_value) - float(new_value)) > 1e-9
        except (TypeError, ValueError):
            changed = old_value != new_value
        if changed:
            label = _PARAM_LABELS.get(key, key)
            lines.append(f"{label}: {_fmt_value(old_value)} → **{_fmt_value(new_value)}**")
    return lines[:10]


def format_monthly_report(report: Dict[str, Any], report_file: Optional[str] = None) -> str:
    """把月度报告压缩成飞书卡片可展示的 Markdown 文本。"""
    applied = bool(report.get("config_applied", False))
    mode_text = "已写入配置（apply）" if applied else "仅报告，未写入配置"
    opt = report.get("optimization_result") or {}
    params = opt.get("best_params") or report.get("current_params") or {}
    current = report.get("current_params") or {}
    backtest = report.get("backtest_summary") or {}
    alloc = report.get("capital_allocation") or {}
    risk = report.get("risk_evaluator") or {}

    lines = [
        "**V15 月度资金优化报告**",
        f"**模式**: {mode_text}",
        f"**时间**: {report.get('report_date', '-')}",
    ]

    score = opt.get("best_score")
    if isinstance(score, (int, float)):
        lines.append(f"**最优评分**: {score:.2f}")

    lines.append(
        f"**回测**: {backtest.get('total_trades', 0)} 笔交易 | "
        f"币池 {len(backtest.get('coin_results') or {})} 个"
    )

    changed = _changed_params(current, params)
    if changed:
        lines.append("")
        lines.append("**参数变化（提案）**")
        lines.extend(f"- {item}" for item in changed)
    else:
        lines.append("")
        lines.append("**参数变化**: 无/优化器未返回完整参数")

    coin_results = backtest.get("coin_results") or {}
    if coin_results:
        ranked = sorted(
            coin_results.items(),
            key=lambda item: float((item[1] or {}).get("total_return_pct", 0) or 0),
            reverse=True,
        )[:5]
        lines.append("")
        lines.append("**币种表现 Top5（收益% / 回撤% / 交易数）**")
        for coin, metrics in ranked:
            metrics = metrics or {}
            lines.append(
                f"- {coin}: {metrics.get('total_return_pct', 0):.2f} / "
                f"{metrics.get('max_drawdown_pct', 0):.2f} / "
                f"{metrics.get('total_trades', 0)}"
            )

    if alloc:
        lines.append("")
        lines.append(
            "**资金口径**: "
            f"底仓 {_fmt_value(alloc.get('base_pct'))} | "
            f"杠杆 {_fmt_value(alloc.get('leverage'))}x | "
            f"最大持仓 {alloc.get('max_positions', '-')}"
        )

    risk_status = risk.get("status", "not_connected")
    risk_note = risk.get("note") or (
        "风险评估器尚未接入；当前结果是单策略参数寻优提案，不代表分策略配置，"
        "也不会自动改单或写回 .env。"
        if risk_status == "not_connected"
        else "寻优需在风险评估器给出的策略分层、约束与预算框架内执行。"
    )
    lines.append("")
    lines.append(f"**风险评估器**: {risk_status}")
    lines.append(risk_note)

    if opt.get("error"):
        lines.append("")
        lines.append(f"**优化器错误**: `{str(opt['error'])[:300]}`")

    if report_file:
        lines.append("")
        lines.append(f"报告文件: `{report_file}`")

    text = "\n".join(lines)
    if len(text) > MAX_TEXT_LEN:
        text = text[: MAX_TEXT_LEN - 20] + "\n...（完整内容见报告文件）"
    return text


def post_monitor_notification(
    text: str,
    level: str = "P3",
    endpoint: Optional[str] = None,
    timeout: float = 8.0,
) -> bool:
    """通过 15 域监控接收器发送文本；失败 fail-open，不阻断优化产物落盘。"""
    url = endpoint or os.environ.get("DREAMBUDDY_MONITOR_NOTIFY_URL") or DEFAULT_MONITOR_NOTIFY_URL
    payload = json.dumps({"level": level, "text": text}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= int(getattr(resp, "status", 200)) < 300
    except Exception:
        return False


def notify_monthly_report(report: Dict[str, Any], report_file: Optional[str] = None) -> bool:
    text = report.get("summary_text") or format_monthly_report(report, report_file)
    level = "P2" if (report.get("optimization_result") or {}).get("error") else "P3"
    return post_monitor_notification(text, level=level)
