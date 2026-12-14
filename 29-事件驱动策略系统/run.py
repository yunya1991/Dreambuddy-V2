#!/usr/bin/env python3
"""
29-事件驱动策略系统 — 统一入口脚本

定位：与 BCRM2.0、BDSM 平级的独立子交易系统。
核心逻辑：买预期，卖事实（离散宏观事件冲击响应，脉冲衰减离场）。

用法:
  python3 run.py signal                 用 mock 数据评估一次事件驱动信号
  python3 run.py signal --event fomc    指定事件类型 (fomc/nfp/cpi/ppi/fed_speech/...)
  python3 run.py trader                 启动事件驱动独立交易器（mock K 线循环）
  python3 run.py test                   运行事件驱动策略全部测试
  python3 run.py config                 查看当前策略配置（权重/阈值/半衰期）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from event_driven.event_driven_strategy import (  # noqa: E402
    EVENT_IMPULSE_TAU,
    EventDrivenStrategy,
    EventDrivenTrader,
)


def _mock_kline(event_type: str = "fomc") -> dict[str, Any]:
    """构造 mock K 线数据（含 event_context），用于本地信号验证。"""
    return {
        "symbol": "BTCUSDT",
        "timestamp": int(time.time() * 1000),
        "open": 67000.0,
        "high": 67500.0,
        "low": 66800.0,
        "close": 67200.0,
        "volume": 1234.5,
        "event_context": {
            "event_type": event_type,
            "event_window": "post_event",
            "in_fomc_cycle": True,
            "cycle_phase": "expansion",
            "days_since_event": 0.5,
            "actual_rate": 0.045,
            "expected_rate": 0.0425,
            "surprise": 0.0025,
        },
        "cesi": 1.8,
        "lower_shadow_pct": 0.006,
        "cross_asset_divergence": 0.3,
    }


def cmd_signal(args) -> None:
    """评估一次事件驱动信号。"""
    from event_driven.news_writeback import get_news_sentiment_writer

    strategy = EventDrivenStrategy()
    kline = get_news_sentiment_writer().apply(_mock_kline(args.event))
    signal = strategy.evaluate(kline)

    print("=" * 70)
    print(f"事件驱动策略信号评估 (event_type={args.event})")
    print("=" * 70)
    d = signal.to_dict()
    d["strength"] = round(d["strength"], 4)
    d["confidence"] = round(d["confidence"], 4)
    d["elasticity"] = round(d["elasticity"], 4)
    print(json.dumps(d, ensure_ascii=False, indent=2))


def cmd_gate(args) -> None:
    """29 二层门禁：新闻聚合 → 滞回状态机 → 落盘 VetoState（影子/实盘）。

    SPEC §7.2 灰度：shadow 只算、只写状态、只审计，不拦不平；
    live 才开启 22 拦截与自动平仓（P1 接线后生效）。
    shadow 激活默认也推飞书预警（明确「未执行」），``EVENT_GATE_SHADOW_NOTIFY=0`` 可关。
    kill-switch：env ``29_EVENT_GATE_KILL=1`` 或 ``runtime/EVENT_GATE_KILL`` 文件存在 → 不评估。
    M1 影子推理：``EVENT_GATE_M1=1`` 开启，只写 ``components.m1``；模型目录可用
    ``EVENT_GATE_M1_DIR`` / ``EVENT_GATE_M1_HORIZON``（24h|4h）覆盖。
    """
    from event_driven.event_gate_runner import DEFAULT_CLOSE_ON, EventGateRunner
    from event_driven.event_signal_publisher import publish_event_signal_state
    from event_driven.news_event_source import NewsEventSource
    from event_driven.sector_map import load_thresholds

    # 开关：env EVENT_GATE_MODE 优先于 --mode，便于云端用 drop-in 切 shadow→live（不改 unit）。
    mode = os.environ.get("EVENT_GATE_MODE") or args.mode
    if mode not in {"shadow", "live"}:
        mode = "shadow"
    shadow_notify = str(os.environ.get("EVENT_GATE_SHADOW_NOTIFY", "1")).lower() not in {
        "0",
        "false",
        "off",
        "no",
    }

    def _notify(state: dict) -> None:
        """激活通知（SPEC §7.4）：影子模式也发，明确“未执行”，便于人工参考。

        影子开关：``EVENT_GATE_SHADOW_NOTIFY=0`` 可关；默认开。
        """
        try:
            sys.path.insert(0, str(BASE_DIR.parent / "15-监控告警系统"))
            import feishu_alert  # noqa: PLC0415
            from event_driven.gate_alert import build_gate_alert  # noqa: PLC0415

            feishu_alert.send_alert(**build_gate_alert(state))
        except Exception:  # noqa: BLE001 — 通知失败不影响门禁
            pass

    regime_provider = None
    if str(os.environ.get("EVENT_GATE_REGIME", "0")).lower() in {"1", "on", "true", "yes"}:
        from event_driven.regime_context import make_default_provider  # noqa: PLC0415

        regime_provider = make_default_provider()

    tech_provider = None
    if str(os.environ.get("EVENT_GATE_TIMING", "0")).lower() in {"1", "on", "true", "yes"}:
        from event_driven.timing_vol_gate import make_default_tech_provider  # noqa: PLC0415

        tech_provider = make_default_tech_provider()

    # M1 影子推理（P2-1）：默认关；EVENT_GATE_M1=1 才加载模型并写 components.m1。
    # 只审计不改方向，模型缺失/未过门禁均 FAIL-OPEN；特征优先读低频预热快照。
    m1_provider = None
    if str(os.environ.get("EVENT_GATE_M1", "0")).lower() in {"1", "on", "true", "yes"}:
        from event_driven.light_model import make_default_provider  # noqa: PLC0415

        horizon = str(os.environ.get("EVENT_GATE_M1_HORIZON") or "24h")
        snapshot = os.environ.get("EVENT_GATE_M1_SNAPSHOT")
        if not snapshot:
            suffix = "" if horizon == "24h" else f"_{horizon}"
            snapshot = str(BASE_DIR / "runtime" / f"m1_features{suffix}.json")
        m1_provider = make_default_provider(
            os.environ.get("EVENT_GATE_M1_DIR") or None,
            horizon=horizon,
            snapshot_path=snapshot,
        )

    # 宏观日历轨（SPEC-29宏观日历预期门禁 v0.2）：默认关；EVENT_GATE_MACRO=1 启用。
    # 读 19 DAL mm_events（前端「经济日历」同源日程）→ 事前窗口 → 方向预测 + 置信度。
    # 利率预期数据（FedWatch prob_change_7d / DFII10）未接入前保持低置信：
    # 只 open_block 双向禁开、不定向、绝不平仓（A7 数据补齐后再定向）。
    macro_provider = None
    if str(os.environ.get("EVENT_GATE_MACRO", "0")).lower() in {"1", "on", "true", "yes"}:
        from event_driven.macro_calendar_source import MacroCalendarSource
        from event_driven.macro_dal_context import MacroDalContext
        from event_driven.macro_event_source import MacroEventSource

        def _env_on(name: str) -> bool:
            return str(os.environ.get(name, "0")).lower() in {"1", "on", "true", "yes"}

        # PM 事前兜底（用户口径 2026-12-05）：expected 缺失时用预测市场隐含值定方向；
        # PM_PRE_EVENT_MODE ∈ off/shadow/enforce，默认 shadow（只审计）；
        # enforce 需 PM_PRE_EVENT_ALLOW_ENFORCE=1，否则降回 shadow。
        from event_driven.pm_pre_event import make_pm_pre_event_provider  # noqa: PLC0415

        _calendar = MacroCalendarSource()
        _pm_pre_mode = str(os.environ.get("PM_PRE_EVENT_MODE", "shadow")).lower()
        pm_pre_event_provider = None
        if _pm_pre_mode in ("shadow", "enforce"):
            pm_pre_event_provider = make_pm_pre_event_provider(
                mode=_pm_pre_mode,
                allow_enforce=_env_on("PM_PRE_EVENT_ALLOW_ENFORCE"),
                db_path=os.environ.get("PM_DAL_DB") or None,
                calendar=_calendar,
            )

        macro_source = MacroEventSource(
            calendar=_calendar,
            regime=str(os.environ.get("EVENT_MACRO_REGIME") or "policy_dominant"),
            context_provider=MacroDalContext(),  # FedWatch Δprob + DFII10（只读 DAL）
            pm_pre_event_provider=pm_pre_event_provider,
        )
        raw_macro_provider = macro_source.evaluate_gate_view
        # 武装档位（仅 live 生效）：
        #   EVENT_GATE_MACRO_LIVE=1            → 方向 + open_block 全生效（保留旧语义）
        #   EVENT_GATE_MACRO_OPEN_BLOCK_LIVE=1 → 仅 open_block 真实拦截，方向只审计（先拒绝开仓）
        #   都未设（默认）                      → 只审计，不拦不平
        # 原因：A7 数据未补齐前会持续低置信，直接全量 live 会常态化双向禁开。
        from event_driven.macro_arming import resolve_macro_provider  # noqa: PLC0415

        macro_provider = resolve_macro_provider(
            raw_macro_provider,
            mode=mode,
            macro_live=_env_on("EVENT_GATE_MACRO_LIVE"),
            open_block_live=_env_on("EVENT_GATE_MACRO_OPEN_BLOCK_LIVE"),
        )

    # jev AI 审核员（Phase C，shadow-only）：EVENT_GATE_JEV_SHADOW=1 启用。
    # 在基础链路输出之后追问 DeepSeek，只写 components.jev 审计；失败一律回退基础链路。
    jev_provider = None
    if (
        str(os.environ.get("EVENT_GATE_JEV_SHADOW", "0")).lower() in {"1", "on", "true", "yes"}
        and macro_provider is not None
    ):
        from event_driven.jev_adjudicator import (  # noqa: PLC0415
            JevAdjudicator,
            default_deepseek_llm,
            run_shadow,
        )

        _jev_timeout = float(os.environ.get("EVENT_GATE_JEV_TIMEOUT") or 8.0)
        _jev = JevAdjudicator(
            llm_fn=lambda prompt: default_deepseek_llm(prompt, timeout_s=_jev_timeout),
            timeout_s=_jev_timeout,
        )

        def jev_provider(macro_component: dict, evidence: dict) -> dict:
            return run_shadow(_jev, macro_component, evidence)["jev"]

    # PM 冲突否决 overlay（SPEC-29 PM 接入事件风控 v0.1）：
    # PM_OVERLAY_MODE ∈ off/shadow/enforce，默认 off；enforce 需 PM_OVERLAY_ALLOW_ENFORCE=1
    # （当前门禁 G-PMV-1/2/3 未过，保持 0 → enforce 被挡回 shadow）。仅 macro 启用时才有
    # dir_sys 可比；缺 PM / 缺 DAL 表 → provider 自动 insufficient，不拦截（FAIL-OPEN）。
    pm_overlay_provider = None
    _pm_mode = str(os.environ.get("PM_OVERLAY_MODE", "off")).lower()
    if _pm_mode in ("shadow", "enforce") and macro_provider is not None:
        from event_driven.pm_overlay_runtime import make_pm_overlay_provider  # noqa: PLC0415

        _pm_allow_enforce = str(os.environ.get("PM_OVERLAY_ALLOW_ENFORCE", "0")).lower() in {
            "1",
            "on",
            "true",
            "yes",
        }
        pm_overlay_provider = make_pm_overlay_provider(
            mode=_pm_mode,
            allow_enforce=_pm_allow_enforce,
        )

    sector_enabled = str(os.environ.get("EVENT_SECTOR_VETO", "1")).lower() not in {
        "0",
        "false",
        "off",
        "no",
    }
    sector_on, sector_off, _ = load_thresholds(os.environ.get("EVENT_SECTOR_THRESHOLDS"))

    # §5.8 历史周期相似度调节器：默认关；EVENT_GATE_HISTORY=1 启用。
    # 读 nightly cycle_forecasts.json（as-of analog）→ (event_type,bucket) 查表 provider；
    # 缺失/未命中 → FAIL-OPEN（乘数 1.0，旧门禁行为不变）。
    history_provider = None
    if str(os.environ.get("EVENT_GATE_HISTORY", "0")).lower() in {"1", "on", "true", "yes"}:
        from event_driven.history_regulator_source import (  # noqa: PLC0415
            load_history_index,
            make_history_provider,
        )

        _index_path = os.environ.get("EVENT_GATE_HISTORY_INDEX") or str(
            BASE_DIR / "runtime" / "cycle_forecasts.json"
        )
        history_provider = make_history_provider(load_history_index(_index_path))

    try:
        close_on = float(os.environ.get("EVENT_GATE_CLOSE_ON") or DEFAULT_CLOSE_ON)
    except ValueError:
        close_on = DEFAULT_CLOSE_ON

    runner = EventGateRunner(
        mode=mode,
        close_on=close_on,
        notifier=(_notify if (mode == "live" or shadow_notify) else None),
        regime_provider=regime_provider,
        tech_provider=tech_provider,
        m1_provider=m1_provider,
        macro_provider=macro_provider,
        jev_provider=jev_provider,
        pm_overlay_provider=pm_overlay_provider,
        sector_enabled=sector_enabled,
        sector_on=sector_on,
        sector_off=sector_off,
        history_provider=history_provider,
        history_log_path=os.environ.get("EVENT_GATE_HISTORY_LOG") or None,
    )
    source = NewsEventSource(hot_news_path=args.hot_news or None, regime_provider=regime_provider)
    kill_file = BASE_DIR / "runtime" / "EVENT_GATE_KILL"

    def _tick() -> dict:
        killed = os.environ.get("29_EVENT_GATE_KILL") == "1" or kill_file.exists()
        track = None if killed else source.load()
        state = runner.update(track)
        # P1（SPEC-20261202 §P1）：每轮把 VetoState 投影成 event_signal.v1，供 42 优先消费。
        # FAIL-OPEN：发布失败不影响门禁主流程。
        try:
            publish_event_signal_state(state)
        except Exception:  # noqa: BLE001
            pass
        return state

    def _summary(state: dict) -> None:
        targets = state.get("targets") or []
        print(
            f"[{state.get('mode')}] state={state.get('state')} "
            f"degraded={state.get('degraded')} targets={len(targets)} "
            f"reason={state.get('reason')}"
        )
        for t in targets:
            print(
                f"  - {t['asset_class']:>14} {t['direction']:>5} " f"strength={t['strength']:.3f}"
            )

    if args.loop:
        print(f"event gate loop: mode={args.mode} interval={args.interval}s (Ctrl+C 退出)")
        try:
            while True:
                _summary(_tick())
                time.sleep(args.interval)
        except KeyboardInterrupt:
            print("\nevent gate stopped")
    else:
        _summary(_tick())


def cmd_trader(args) -> None:
    """启动事件驱动独立交易器（mock K 线循环，每 5 秒一次）。

    ⚠️ DEPRECATED（v2.0 / P0-4）：29 已永久失去开仓权，本入口仅保留用于
    v1 信号评估回归，不会产生任何开仓。生产门禁请用 ``run.py gate``。
    """
    print(
        "⚠ DEPRECATED: run.py trader 已废弃（29 无开仓权），仅用于 v1 信号回归。生产请用 run.py gate"
    )
    strategy = EventDrivenStrategy()
    trader = EventDrivenTrader(strategy, config={"base_position": 250.0})

    print("=" * 70)
    print("事件驱动独立交易器启动 (mock 循环, Ctrl+C 退出)")
    print("=" * 70)
    try:
        while True:
            kline = _mock_kline()
            signal = trader.on_kline_close(kline)
            print(
                f"[{time.strftime('%H:%M:%S')}] signal={signal.signal} "
                f"strength={signal.strength:.3f} confidence={signal.confidence:.3f}"
            )
            time.sleep(5)
    except KeyboardInterrupt:
        print("\n交易器已停止")


def cmd_config(args) -> None:
    """查看策略配置。"""
    s = EventDrivenStrategy()
    print("=" * 70)
    print("事件驱动策略配置")
    print("=" * 70)
    print("  5 维权重:")
    print(f"    priced_in     = {s.W_PRICED_IN}")
    print(f"    real_rate     = {s.W_REAL_RATE}")
    print(f"    resilience    = {s.W_RESILIENCE}")
    print(f"    lower_shadow  = {s.W_LOWER_SHADOW}")
    print(f"    cross_asset   = {s.W_CROSS_ASSET}")
    print(f"  信号阈值: LONG≥{s.LONG_THRESHOLD}, SHORT≤{s.SHORT_THRESHOLD}")
    print(f"  事件脉冲 e-folding τ: {EVENT_IMPULSE_TAU} 天")
    print(f"  CESI 触发阈值: ±{s.CESI_TRIGGER_THRESHOLD}σ")
    print(f"  宏观事件类型: {s.MACRO_EVENT_TYPES}")
    print(f"  非宏观事件类型: {s.NON_MACRO_EVENT_TYPES}")


def cmd_news_insights(args) -> None:
    """前端 News 只读画像：stdin 接收 items，stdout 输出标注；不写任何状态。"""
    from event_driven.news_insights import build_insights

    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"invalid_json: {exc}"}, ensure_ascii=False))
        raise SystemExit(2) from exc
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        print(json.dumps({"error": "items must be a list"}, ensure_ascii=False))
        raise SystemExit(2)
    result = build_insights(
        [item for item in items if isinstance(item, dict)],
        include_track=bool(args.include_track or payload.get("include_track")),
    )
    print(json.dumps(result, ensure_ascii=False))


def cmd_test(args) -> None:
    """运行事件驱动策略测试套件。"""
    import subprocess

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "-v", "--tb=short"],
        cwd=str(BASE_DIR),
    )
    sys.exit(result.returncode)


def main() -> None:
    parser = argparse.ArgumentParser(description="29-事件驱动策略系统")
    sub = parser.add_subparsers(dest="command", required=True)

    p_signal = sub.add_parser("signal", help="评估一次事件驱动信号")
    p_signal.add_argument(
        "--event", default="fomc", help="事件类型: fomc/nfp/cpi/ppi/fed_speech/tech_upgrade/..."
    )
    p_signal.set_defaults(func=cmd_signal)

    p_trader = sub.add_parser("trader", help="[已废弃] 启动事件驱动独立交易器（仅 v1 回归）")
    p_trader.set_defaults(func=cmd_trader)

    p_gate = sub.add_parser("gate", help="运行 29 二层门禁（聚合新闻 → 落盘 VetoState）")
    p_gate.add_argument(
        "--mode",
        choices=["shadow", "live"],
        default="shadow",
        help="运行模式：shadow 只算不拦不平（默认）；live 开启拦截/平仓（P1 接线后生效）",
    )
    p_gate.add_argument("--once", dest="loop", action="store_false", help="单次评估后退出（默认）")
    p_gate.add_argument("--loop", action="store_true", help="循环运行（默认单次评估后退出）")
    p_gate.add_argument("--interval", type=int, default=60, help="循环间隔秒（默认 60）")
    p_gate.add_argument("--hot-news", default=None, help="覆盖 hot_news.json 路径")
    p_gate.set_defaults(func=cmd_gate)

    p_news = sub.add_parser("news-insights", help="逐新闻29只读画像（stdin JSON → stdout JSON）")
    p_news.add_argument("--include-track", action="store_true", help="同时返回按门禁同口径聚合")
    p_news.set_defaults(func=cmd_news_insights)

    p_config = sub.add_parser("config", help="查看策略配置")
    p_config.set_defaults(func=cmd_config)

    p_test = sub.add_parser("test", help="运行测试套件")
    p_test.set_defaults(func=cmd_test)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
