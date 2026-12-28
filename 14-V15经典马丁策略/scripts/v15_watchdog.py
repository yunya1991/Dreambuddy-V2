#!/usr/bin/env python3
"""V15 外部看门狗：心跳停滞 + 关键错误码巡检（由 systemd timer 每 15 分钟拉起）。

为什么需要它：进程 `active` 但内部 poll 卡死（API 超时/死锁）时，进程内自检同样卡住，
必须由外部进程按「心跳文件 mtime」判定。

检查项：
1. `data/v15_state.json` mtime 超过 `2×poll + 10min` → 心跳停滞
2. 近 2 小时日志 `51008`（余额不足）≥2 次 → 保证金/资金异常
3. 近 2 小时日志「撤单异常/下单失败」≥10 次 → 交易链路异常

退出码：0 正常；2 有告警（便于 systemd 记录告警发生）。
"""

from __future__ import annotations

import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

V15_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(V15_ROOT / "core"), str(V15_ROOT / "lib")):
    if _p not in sys.path:
        # 理由：14-V15 子目录非合法包名（中文编号），脚本需按路径导入
        sys.path.insert(0, _p)  # noqa: guard-sys-path

DEFAULT_STATE = V15_ROOT / "data" / "v15_state.json"
DEFAULT_LOG = V15_ROOT / "logs" / "v15" / "trader_systemd.log"
_TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")


def heartbeat_age(state_path=DEFAULT_STATE, now: float | None = None) -> float | None:
    """心跳文件年龄（秒）；文件不存在返回 None。"""
    p = Path(state_path)
    if not p.exists():
        return None
    return (now if now is not None else time.time()) - p.stat().st_mtime


def heartbeat_max_age(poll_interval: int = 3600) -> float:
    """心跳容忍上限：2 个轮询周期 + 10 分钟余量。"""
    return float(poll_interval) * 2 + 600.0


def count_recent(
    log_path=DEFAULT_LOG,
    needles=(),
    since_min: int = 120,
    now: float | None = None,
    tail_bytes: int = 2_000_000,
) -> dict:
    """统计日志近 ``since_min`` 分钟内各关键字命中次数（按行首 `[时间戳]` 过滤）。"""
    counts = dict.fromkeys(needles, 0)
    p = Path(log_path)
    if not p.exists() or not needles:
        return counts
    cutoff = (now if now is not None else time.time()) - since_min * 60
    try:
        size = p.stat().st_size
        with open(p, "rb") as f:
            if size > tail_bytes:
                f.seek(size - tail_bytes)
            chunk = f.read().decode("utf-8", errors="ignore")
    except OSError:
        return counts
    for line in chunk.splitlines():
        m = _TS_RE.match(line)
        if not m:
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            continue
        if ts < cutoff:
            continue
        for n in needles:
            if n in line:
                counts[n] += 1
    return counts


def _alert(level: str, message: str, details: dict) -> None:
    """走 V15 飞书告警；不可用时降级 stdout（进 journal）。"""
    try:
        import v15_trader

        v15_trader._feishu_alert_v15("monitor", level, message, details)
    except Exception as e:  # pragma: no cover - 降级路径
        print(f"[watchdog][{level}] {message} | {details} | 告警失败: {e}")


def main() -> int:
    poll_interval = int(os.environ.get("V15_POLL_INTERVAL", "3600") or 3600)
    state_path = os.environ.get("V15_STATE_FILE", str(DEFAULT_STATE))
    log_path = os.environ.get("V15_TRADER_LOG", str(DEFAULT_LOG))
    alerts = 0

    age = heartbeat_age(state_path)
    max_age = heartbeat_max_age(poll_interval)
    if age is None:
        alerts += 1
        _alert("critical", "V15 心跳文件缺失（trader 可能从未成功轮询）", {"state": state_path})
    elif age > max_age:
        alerts += 1
        _alert(
            "critical",
            f"V15 心跳停滞 {age / 60:.0f} 分钟（阈值 {max_age / 60:.0f} 分钟）",
            {"state": state_path, "age_sec": round(age), "poll_interval": poll_interval},
        )

    counts = count_recent(log_path, needles=("51008", "撤单异常", "下单失败"), since_min=120)
    if counts.get("51008", 0) >= 2:
        alerts += 1
        _alert("warning", "V15 近2小时余额不足(51008) 多次", {"次数": counts["51008"]})
    chain_err = counts.get("撤单异常", 0) + counts.get("下单失败", 0)
    if chain_err >= 10:
        alerts += 1
        _alert("warning", "V15 近2小时撤单/下单异常高频", {"次数": chain_err})

    print(
        f"[watchdog] age={None if age is None else round(age)}s "
        f"max={round(max_age)}s counts={counts} alerts={alerts}"
    )
    return 2 if alerts else 0


if __name__ == "__main__":
    sys.exit(main())
