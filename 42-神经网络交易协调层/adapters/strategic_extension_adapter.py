#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""43 层 Publisher 适配器（42 层 registry.yaml 声明的接入点）。

职责（42 层 SPEC §2.3/§21.1）：
- 只读 43 层信号产出物 runtime/strategic_extension_signal.json，不侵入 43 系统
- 将信号发布到 SignalBus；F1（SPEC-M1 M1）：canonical source=43-strategic，
  SOURCE_ALIAS_MODE=1 时 canonical(43-strategic) 与旧别名(strategic_extension) 双写，
  默认仅旧别名（回滚路径，对齐 bdsm P1-05 先例）
- shadow 信号原样透传（shadow 标记由总线消费方处理，不参与矛盾裁决权重）
- fail-open：43 信号文件缺失/损坏 → 返回 unavailable，不阻断总线

用法：python3 strategic_extension_adapter.py（独立运行时打印发布结果）
"""

import json
import os
import sys

# R-42-04/P1-03：DREAMBUDDY_ROOT 环境变量统一模块根路径；未设置时按 __file__ 推导（仓库内模块同级布局）
_DREAMBUDDY_ROOT = os.environ.get("DREAMBUDDY_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

# 43 层信号产出物路径
_43_SIGNAL_PATH = os.path.join(
    os.path.join(_DREAMBUDDY_ROOT, "43-战略承接推演层"),
    "runtime",
    "strategic_extension_signal.json",
)
# P1-5：逐币信号 JSONL（优先读取；不存在时回退旧单文件）
_43_SIGNALS_JSONL_PATH = os.path.join(
    os.path.join(_DREAMBUDDY_ROOT, "43-战略承接推演层"),
    "runtime",
    "strategic_extension_signals.jsonl",
)
# 逐币信号可接受的 source（canonical 43-strategic / 旧别名 strategic_extension）
_VALID_43_SOURCES = {"43-strategic", "strategic_extension"}

# 42 层 SignalBus 模块路径
_42_ROOT = os.path.join(_DREAMBUDDY_ROOT, "42-神经网络交易协调层")

# F1（SPEC-M1 M1）：canonical source 与旧别名
CANONICAL_SOURCE = "43-strategic"
ALIAS_SOURCE = "strategic_extension"


def alias_mode_enabled() -> bool:
    """F1 开关：SOURCE_ALIAS_MODE=1 时 canonical(43-strategic)/旧别名双写（默认关=回滚路径）。"""
    return os.environ.get("SOURCE_ALIAS_MODE") == "1"


def _with_source(signal: dict, source: str) -> dict:
    """生成指定 source 名的信号副本（signal_id 附加 source 后缀，避免总线按 id 去重合并）。"""
    out = dict(signal)
    out["source"] = source
    base_id = signal.get("signal_id") or "sig"
    out["signal_id"] = f"{base_id}:{source}"
    return out


def load_43_signal(path: str = None) -> dict:
    """只读加载 43 层信号（fail-open 返回 {available: False}）。"""
    path = path or _43_SIGNAL_PATH
    try:
        if not os.path.exists(path):
            return {"available": False, "note": "43 信号文件不存在（fail-open）"}
        with open(path, encoding="utf-8") as f:
            sig = json.load(f)
        if not isinstance(sig, dict) or sig.get("source") != "strategic_extension":
            return {"available": False, "note": "43 信号格式非法（fail-open）"}
        return sig
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "note": "加载失败（fail-open）: {}".format(exc)}


def load_43_signals(path: str = None) -> list:
    """只读加载 43 逐币 JSONL（fail-open：缺失/坏行/非 43 source 跳过）。"""
    path = path or _43_SIGNALS_JSONL_PATH
    if not os.path.exists(path):
        return []
    signals = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    sig = json.loads(line)
                except ValueError:
                    continue
                if (
                    isinstance(sig, dict)
                    and sig.get("source") in _VALID_43_SOURCES
                    and sig.get("symbol")
                ):
                    signals.append(sig)
    except Exception:  # noqa: BLE001
        return []
    return signals


def publish_to_bus(bus, signal: dict) -> dict:
    """将 43 信号发布到总线实例（F1 双写：alias 模式发 canonical+旧名两条）。"""
    if not signal.get("source"):
        return {"status": "unavailable", "reason": signal.get("note", "信号不可用")}
    results = []
    if alias_mode_enabled():
        signals = [
            _with_source(signal, CANONICAL_SOURCE),
            _with_source(signal, ALIAS_SOURCE),
        ]
    else:
        signals = [_with_source(signal, ALIAS_SOURCE)]
    last = None
    for sig in signals:
        last = bus.publish(sig)
        results.append({"source": sig.get("source"), "status": last.get("status")})
    out = dict(last or {"status": "error"})
    out["published"] = results
    return out


def publish_signals_to_bus(bus, signals: list) -> dict:
    """逐币发布到总线（P1-5）：每条各自走 source 别名策略，返回聚合结果。"""
    results = []
    published_count = 0
    for signal in signals:
        result = publish_to_bus(bus, signal)
        for item in result.get("published") or []:
            if item.get("status") == "accepted":
                published_count += 1
        results.append(
            {
                "symbol": signal.get("symbol"),
                "status": result.get("status"),
                "reason": result.get("reason"),
            }
        )
    statuses = {r["status"] for r in results}
    if not results:
        overall = "unavailable"
    elif "accepted" in statuses:
        overall = "accepted"
    else:
        overall = "rejected"
    return {"status": overall, "published_count": published_count, "signals": results}


def main() -> int:
    # 导入 42 层 SignalBus
    if _42_ROOT not in sys.path:
        sys.path.insert(0, _42_ROOT)
    from signal_bus import SignalBus  # noqa: E402

    # P1-5：优先读逐币 JSONL（多 symbol）；无内容时回退旧单文件（兼容/回滚）
    signals = load_43_signals()
    if signals:
        bus = SignalBus()
        result = publish_signals_to_bus(bus, signals)
        state = bus.flush()
        print(
            json.dumps(
                {
                    "mode": "jsonl",
                    "publish_result": result.get("status"),
                    "published_count": result["published_count"],
                    "signals": len(signals),
                    "symbols": [s.get("symbol") for s in signals],
                    "bus_signal_count": state["signal_count"],
                    "bus_sources": state["sources"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        if result["published_count"] > 0:
            return 0
        # 逐币产物全部过期或被拒时，继续走既有的新鲜单文件回退。

    signal = load_43_signal()
    if not signal.get("source"):
        print(
            json.dumps({"status": "unavailable", "reason": signal.get("note")}, ensure_ascii=False)
        )
        return 1

    bus = SignalBus()
    result = publish_to_bus(bus, signal)
    state = bus.flush()
    print(
        json.dumps(
            {
                "mode": "single",
                "publish_result": result.get("status"),
                "reason": result.get("reason"),
                "bus_signal_count": state["signal_count"],
                "bus_sources": state["sources"],
                "signal_id": signal.get("signal_id"),
                "source": signal.get("source"),
                "shadow": signal.get("shadow"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result.get("status") == "accepted" else 1


if __name__ == "__main__":
    sys.exit(main())
