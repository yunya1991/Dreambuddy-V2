#!/usr/bin/env python3
"""参数生效哨兵（只读）。

核对三件事：
1. 云端进程 env 是否真的加载了 stage1.env（防 systemd 静默丢弃）；
2. 交易链路行为是否符合参数预期（杠杆档位、拒单原因、名义分布）；
3. 结果落文件，异常时经 Feishu webhook 告警（未配置则只落文件）。

不修改任何交易状态，不重启服务。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import statistics
import subprocess
import sys
import urllib.request
from collections import Counter
from pathlib import Path

BASE = Path(os.environ.get("PARAM_SENTINEL_BASE", "/home/luke/dreambuddy"))
STAGE1_ENV = BASE / "23-四层闭环自进化交易架构/deploy/stage1.env"
GATEWAY_LOG = BASE / "22-执行引擎中心/audit/gateway.jsonl"
LIVE_AUDIT = BASE / "22-执行引擎中心/runtime/live_order_audit.jsonl"
REPORT_DIR = Path(os.environ.get("PARAM_SENTINEL_OUT", "/home/luke/logs/param_sentinel"))
ENTRY23_UNIT = "dreambuddy-entry23.service"

# 阈值：超出即 WARN
LEVER7_RATIO_WARN = 0.30
REJECT_RATE_WARN = 0.20


def run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception:
        return ""


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def process_env(unit: str) -> dict[str, str]:
    pid = run(["systemctl", "show", "-p", "MainPID", "--value", unit])
    if not pid or pid == "0":
        return {}
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return {}
    out: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            out[k.decode()] = v.decode(errors="replace")
    return out


def check_env(expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    problems: list[str] = []
    if not actual:
        return ["无法读取 entry23 进程环境（服务未运行或无权限）"]
    for k, want in expected.items():
        got = actual.get(k)
        if got is None:
            problems.append(f"未生效：`{k}` 期望 {want}，进程内缺失（systemd 是否丢弃？）")
        elif got != want:
            problems.append(f"不一致：`{k}` 期望 {want}，实际 {got}")
    return problems


def iter_jsonl(path: Path, days: int):
    if not path.exists():
        return
    now = dt.datetime.now(dt.timezone.utc)
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = d.get("ts") or d.get("timestamp") or ""
            try:
                t = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            except ValueError:
                t = None
            if t is not None and (now - t).days > days:
                continue
            yield d


def quantiles(values: list[float]) -> str:
    if not values:
        return "无样本"
    values = sorted(values)
    p50 = statistics.median(values)
    p90 = values[int(len(values) * 0.9) - 1] if len(values) > 1 else values[0]
    return f"p50={p50:.0f} p90={p90:.0f} max={values[-1]:.0f} n={len(values)}"


def collect_metrics(days: int, actual_env: dict[str, str]) -> tuple[dict, list[str]]:
    warns: list[str] = []
    lever = Counter()
    reasons = Counter()
    open_codes = Counter()
    opens_23: list[float] = []
    opens_23_24h = 0
    lever_rows = 0
    now = dt.datetime.now(dt.timezone.utc)
    for d in iter_jsonl(GATEWAY_LOG, days):
        if d.get("type") == "set_leverage":
            lever_rows += 1
            lever[str(d.get("target_lever"))] += 1
        code = d.get("reason_code")
        if code:
            reasons[str(code)] += 1
        if d.get("action") == "open":
            open_codes[str(code or "UNKNOWN")] += 1
            if d.get("notional_usdt"):
                try:
                    opens_23.append(float(d["notional_usdt"]))
                except (TypeError, ValueError):
                    pass
            try:
                t = dt.datetime.fromisoformat(str(d.get("ts", "")).replace("Z", "+00:00"))
                if (now - t).days == 0:
                    opens_23_24h += 1
            except ValueError:
                pass

    events = Counter()
    rejects: Counter[str] = Counter()
    for d in iter_jsonl(LIVE_AUDIT, days):
        events[str(d.get("event"))] += 1
        if d.get("event") == "reject":
            code = d.get("reason_code") or d.get("reason") or "unknown"
            rejects[str(code)[:60]] += 1

    bad_sltp = sum(v for k, v in reasons.items() if "SLTP" in k.upper())
    if bad_sltp:
        warns.append(f"7 天内 SL/TP 拒单 {bad_sltp} 笔（检查 22 的 `<10/<20` 边界）")

    total_lever = sum(lever.values())
    ratio7 = (lever.get("7.0", 0) + lever.get("7", 0)) / total_lever if total_lever else 0.0
    if total_lever and ratio7 > LEVER7_RATIO_WARN:
        warns.append(f"7x 占比 {ratio7:.0%} > 阈值 {LEVER7_RATIO_WARN:.0%}，建议上调 p75")

    enable = actual_env.get("EVOLUTION_SET_LEVERAGE", "0")
    if enable == "1" and lever_rows == 0 and opens_23_24h >= 3:
        warns.append(
            f"开关已开且 24h 内 {opens_23_24h} 笔开仓，但无 set_leverage 记录，杠杆可能未下发"
        )

    # 只看开仓的拒单率：13 的 reduce 低于最小手数（SZ_BELOW_LOT_SIZE）不算交易失败
    open_total = sum(open_codes.values())
    open_fail = sum(v for k, v in open_codes.items() if k not in ("PASS", "SZ_BELOW_LOT_SIZE"))
    reject_rate = open_fail / open_total if open_total else 0.0
    if open_total and reject_rate > REJECT_RATE_WARN:
        warns.append(
            f"开仓非 PASS 占比 {reject_rate:.0%} > {REJECT_RATE_WARN:.0%}（{dict(open_codes.most_common(5))}）"
        )

    metrics = {
        "window_days": days,
        "leverage_set_rows": lever_rows,
        "leverage_target_dist": dict(lever.most_common()),
        "lever7_ratio": round(ratio7, 3),
        "gateway_reason_top": reasons.most_common(6),
        "open_reason_top": open_codes.most_common(6),
        "opens_23_notional": quantiles(opens_23),
        "opens_23_24h": opens_23_24h,
        "chain50_events": dict(events),
        "chain50_rejects": rejects.most_common(5),
        "git_head": run(["git", "-C", str(BASE), "rev-parse", "--short", "HEAD"]),
    }
    return metrics, warns


def notify(webhook: str, title: str, lines: list[str]) -> bool:
    if not webhook:
        return False
    body = json.dumps(
        {"msg_type": "text", "content": {"text": f"{title}\n" + "\n".join(lines)}}
    ).encode()
    req = urllib.request.Request(webhook, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status == 200
    except Exception:
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--no-notify", action="store_true")
    args = ap.parse_args()

    expected = parse_env_file(STAGE1_ENV)
    actual = process_env(ENTRY23_UNIT)
    env_problems = check_env(expected, actual)
    metrics, warns = collect_metrics(args.days, actual)

    today = dt.date.today().isoformat()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = REPORT_DIR / f"{today}.md"
    status = "FAIL" if env_problems else ("WARN" if warns else "OK")

    env_lines = [f"- {p}" for p in env_problems] if env_problems else ["- 全部生效"]
    warn_lines = [f"- {w}" for w in warns] if warns else ["- 无"]
    lines = [
        f"# 参数生效哨兵 {today}",
        "",
        f"- 结论：**{status}**",
        f"- 云端 HEAD：`{metrics['git_head']}`",
        f"- 环境核对：{len(expected)} 项，问题 {len(env_problems)} 项",
        "",
        "## 环境问题" if env_problems else "## 环境核对",
        *env_lines,
        "",
        "## 行为指标（近 %d 天）" % args.days,
        f"- set_leverage 记录：{metrics['leverage_set_rows']} 条，分布 {metrics['leverage_target_dist']}，7x 占比 {metrics['lever7_ratio']:.1%}",
        f"- 23 开仓名义：{metrics['opens_23_notional']}（24h 开仓 {metrics['opens_23_24h']} 笔）",
        f"- 开仓 reason_code Top：{metrics['open_reason_top']}",
        f"- 网关 reason_code Top（含平仓）：{metrics['gateway_reason_top']}",
        f"- 50 链事件：{metrics['chain50_events']}",
        f"- 50 链拒单 Top：{metrics['chain50_rejects']}",
        "",
        "## 告警",
        *warn_lines,
    ]
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n".join(lines))
    if status != "OK" and not args.no_notify:
        hook = os.environ.get("PARAM_SENTINEL_FEISHU_WEBHOOK", "")
        notify(
            hook,
            f"【参数哨兵 {status}】{today}",
            [f"- {x}" for x in env_problems] + [f"- {w}" for w in warns],
        )
    # WARN 不算失败（否则每日 timer 都会显示 failed）；只有 env 未生效才返回非 0
    return 1 if env_problems else 0


if __name__ == "__main__":
    sys.exit(main())
