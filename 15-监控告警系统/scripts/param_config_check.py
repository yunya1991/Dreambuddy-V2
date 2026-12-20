#!/usr/bin/env python3
"""参数生效巡检：核对云端进程 env 与配置基线是否一致，并检查放量后的链路行为。

为什么需要：systemd 会静默丢弃非法环境变量（如数字开头的 `22_MAX_LEVERAGE`），
代码不报错、日志不告警，只有成交结果异常时才发现。本巡检把「配置是否真的生效」
变成每日可判定的检查项。

检查项：
  1. entry23 进程 env vs stage1.env 逐项一致（缺失/不一致 → P1）
  2. 杠杆开关已开但无 set_leverage 记录（→ P2）
  3. 7x 档位占比过高（→ P2，建议上调 p75）
  4. SL/TP 拒单（撞 22 的 <10/<20 边界）（→ P2）
  5. 开仓非 PASS 占比过高（→ P2）
  6. 23/50 链名义分布与事件量（信息项，落盘）

只读，不修改交易状态。告警复用 15/feishu_alert（未配置凭证则只落文件）。

用法：
  python3 scripts/param_config_check.py --dry-run
  python3 scripts/param_config_check.py --push
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import statistics
import subprocess
import sys
from collections import Counter
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent.parent
BASE = Path(os.environ.get("DREAMBUDDY_REPO_ROOT", MODULE_DIR.parent))
CONFIG_PATH = MODULE_DIR / "config/param_check.json"


def push_feishu(alert_type: str, level: str, message: str, details: dict) -> None:
    """按文件路径加载 15 域 feishu_alert，避免往 sys.path 注入脚本目录（B-003）。"""
    path = MODULE_DIR / "feishu_alert.py"
    spec = importlib.util.spec_from_file_location("feishu_alert_15", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载告警模块: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.send_alert(alert_type, level, message, details, "参数巡检")


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"配置读取失败: {CONFIG_PATH}: {exc}") from exc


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
            try:
                t = dt.datetime.fromisoformat(str(d.get("ts", "")).replace("Z", "+00:00"))
            except ValueError:
                continue
            if (now - t).days <= days:
                yield d, t


def quantiles(values: list[float]) -> str:
    if not values:
        return "无样本"
    values = sorted(values)
    p50 = statistics.median(values)
    p90 = values[int(len(values) * 0.9) - 1] if len(values) > 1 else values[0]
    return f"p50={p50:.0f} p90={p90:.0f} max={values[-1]:.0f} n={len(values)}"


def check(cfg: dict) -> tuple[list[dict], dict]:
    days = int(cfg.get("window_days", 7))
    thresholds = cfg.get("thresholds", {})
    findings: list[dict] = []

    expected = parse_env_file(BASE / cfg["stage1_env"])
    actual = process_env(cfg["entry_unit"])
    if not expected:
        findings.append({"level": "P1", "item": "stage1.env", "detail": "基线文件缺失或为空"})
    if not actual:
        findings.append(
            {
                "level": "P1",
                "item": "进程环境",
                "detail": f"无法读取 {cfg['entry_unit']} 进程环境（服务未运行或无权限）",
            }
        )
    for k, want in expected.items():
        got = actual.get(k)
        if got is None:
            findings.append(
                {
                    "level": "P1",
                    "item": k,
                    "detail": f"进程内缺失（期望 {want}）——systemd 可能已丢弃",
                }
            )
        elif got != want:
            findings.append({"level": "P1", "item": k, "detail": f"期望 {want}，实际 {got}"})

    lever = Counter()
    lever_rows = 0
    reasons = Counter()
    open_codes = Counter()
    opens: list[float] = []
    opens_24h = 0
    now = dt.datetime.now(dt.timezone.utc)
    for d, t in iter_jsonl(BASE / cfg["gateway_log"], days):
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
                    opens.append(float(d["notional_usdt"]))
                except (TypeError, ValueError):
                    pass
            if (now - t).days == 0:
                opens_24h += 1

    total_lever = sum(lever.values())
    ratio7 = (lever.get("7.0", 0) + lever.get("7", 0)) / total_lever if total_lever else 0.0
    if total_lever and ratio7 > float(thresholds.get("lever7_ratio_warn", 0.30)):
        findings.append(
            {"level": "P2", "item": "杠杆档位", "detail": f"7x 占比 {ratio7:.0%}，建议上调 p75"}
        )

    if actual.get("EVOLUTION_SET_LEVERAGE") == "1" and lever_rows == 0:
        if opens_24h >= int(thresholds.get("opens_24h_min_for_leverage", 3)):
            findings.append(
                {
                    "level": "P2",
                    "item": "杠杆下发",
                    "detail": f"24h 内 {opens_24h} 笔开仓但无 set_leverage 记录",
                }
            )

    bad_sltp = sum(v for k, v in reasons.items() if "SLTP" in k.upper())
    if bad_sltp:
        findings.append(
            {
                "level": "P2",
                "item": "SL/TP 拒单",
                "detail": f"7 天 {bad_sltp} 笔，撞 22 <10/<20 边界",
            }
        )

    open_total = sum(open_codes.values())
    open_fail = sum(v for k, v in open_codes.items() if k not in ("PASS", "SZ_BELOW_LOT_SIZE"))
    reject_rate = open_fail / open_total if open_total else 0.0
    if open_total and reject_rate > float(thresholds.get("open_reject_warn", 0.20)):
        findings.append(
            {
                "level": "P2",
                "item": "开仓拒单率",
                "detail": f"{reject_rate:.0%}（{dict(open_codes.most_common(5))}）",
            }
        )

    events = Counter()
    rejects: Counter[str] = Counter()
    for d, _ in iter_jsonl(BASE / cfg["chain50_log"], days):
        events[str(d.get("event"))] += 1
        if d.get("event") == "reject":
            rejects[str(d.get("reason_code") or d.get("reason") or "unknown")[:60]] += 1

    metrics = {
        "git_head": run(["git", "-C", str(BASE), "rev-parse", "--short", "HEAD"]),
        "env_checked": len(expected),
        "leverage_set_rows": lever_rows,
        "leverage_target_dist": dict(lever.most_common()),
        "lever7_ratio": round(ratio7, 3),
        "opens_23_notional": quantiles(opens),
        "opens_23_24h": opens_24h,
        "open_reason_top": open_codes.most_common(6),
        "gateway_reason_top": reasons.most_common(6),
        "chain50_events": dict(events),
        "chain50_rejects": rejects.most_common(5),
        "window_days": days,
    }
    return findings, metrics


def render(findings: list[dict], metrics: dict) -> str:
    level = "P1" if any(f["level"] == "P1" for f in findings) else ("P2" if findings else "OK")
    lines = [
        f"# 参数生效巡检 {dt.date.today().isoformat()}",
        "",
        f"- 结论：**{level}**",
        f"- 云端 HEAD：`{metrics['git_head']}`",
        f"- 环境核对：{metrics['env_checked']} 项",
        "",
        "## 问题" if findings else "## 问题",
        *([f"- [{f['level']}] {f['item']}：{f['detail']}" for f in findings] or ["- 无"]),
        "",
        f"## 行为指标（近 {metrics['window_days']} 天）",
        f"- set_leverage：{metrics['leverage_set_rows']} 条，分布 {metrics['leverage_target_dist']}，7x 占比 {metrics['lever7_ratio']:.1%}",
        f"- 23 开仓名义：{metrics['opens_23_notional']}（24h {metrics['opens_23_24h']} 笔）",
        f"- 开仓 reason Top：{metrics['open_reason_top']}",
        f"- 网关 reason Top：{metrics['gateway_reason_top']}",
        f"- 50 链事件：{metrics['chain50_events']}",
        f"- 50 链拒单：{metrics['chain50_rejects']}",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="有问题时推飞书")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不落盘不推送")
    args = ap.parse_args()

    cfg = load_config()
    findings, metrics = check(cfg)
    report = render(findings, metrics)
    print(report)

    if args.dry_run:
        return 0

    out_dir = MODULE_DIR / cfg.get("output_dir", "logs/param-check")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{dt.date.today().isoformat()}.md").write_text(report, encoding="utf-8")
    (out_dir / f"{dt.date.today().isoformat()}.json").write_text(
        json.dumps({"findings": findings, "metrics": metrics}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if args.push and findings:
        try:
            level = "critical" if any(f["level"] == "P1" for f in findings) else "warning"
            push_feishu(
                "config",
                level,
                f"参数巡检发现 {len(findings)} 项问题",
                {"findings": findings, "head": metrics["git_head"]},
            )
        except Exception as exc:  # FAIL-OPEN：告警失败不影响巡检结果
            print(f"[WARN] 飞书推送失败: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
