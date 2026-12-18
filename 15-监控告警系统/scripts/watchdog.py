#!/usr/bin/env python3
"""2 周 alert_only 期间的轻量 watchdog：只告警，不干预交易。

检查项：
  1. dreambuddy-entry23 / dreambuddy-exit23 是否 active
  2. entry23 / exit23 日志是否 10min 内有更新
  3. 22 账本 position_ledger.db 是否 24h 内有写入（仅 exit23 active 时）
  4. execution_decisions.jsonl 是否 24h 内有写入（仅提示）
  5. 磁盘根分区使用率 <90%，且可用空间足够下一次 DAL 全量备份（主库 ×1.2）
  6. 新闻链路：datacenter-scheduler 是否 active、hot_news.json 是否 1h 内刷新、
     news_digest.json / events.jsonl 是否 26h 内有产出（2026-11-30 停摆事故补齐）
  7. exit23 自愈：inactive/failed 且已停机 >10min → 自动 systemctl start
     （2026-12-16 人工 stop 后忘记 start，平仓停摆 79min 触发 Exit23Down P0）
异常经本机 receiver 发飞书；同一检查项 30min 内只发一次。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/home/luke/dreambuddy")
LOG = Path("/home/luke/logs/yijing/entry23.log")
EXIT_LOG = Path("/home/luke/logs/yijing/exit23.log")
DECISIONS = REPO / "23-四层闭环自进化交易架构/runtime/execution_decisions.jsonl"
LEDGER = REPO / "22-执行引擎中心/runtime/position_ledger.db"
DAL_DB = REPO / "19-数据访问层/data/dreambuddy_core.db"
DAL_BACKUP_REQUIRED_FREE_RATIO = 1.2
STATE = Path.home() / ".cache/dreambuddy-watchdog.json"
RECEIVER = "http://127.0.0.1:9098/notify"
COOLDOWN = 1800

# 新闻链路（18 事件流 → 39 语义蒸馏 → 前端新闻 tab）
NEWS_SCHEDULER_UNIT = "datacenter-scheduler"
HOT_NEWS = REPO / "39-金融语义蒸馏系统/hot_news.json"
NEWS_DIGEST = REPO / "39-金融语义蒸馏系统/news_digest.json"
EVENTS_SRC = REPO / "18-数据获取中心/data_center/events/events.jsonl"
HOT_NEWS_TTL = 3600  # 30min 生成节奏，超 1h 未刷新即异常
NEWS_DIGEST_TTL = 93600  # 26h
EVENTS_SRC_TTL = 93600  # 26h

# ---- exit23 自愈：inactive 超过 10min 自动 start ----
# 只允许 start，不含 stop/restart；sudo 白名单见 deploy/ops/sudoers-dreambuddy-watchdog
AUTOSTART_UNITS = ("dreambuddy-exit23",)
AUTOSTART_MIN_DOWNTIME_SEC = 600
AUTOSTART_DISABLE_ENV = "DREAMBUDDY_WATCHDOG_AUTOSTART"
# 计划内长时间停机（人工排查/演练）先 touch 该文件，避免 watchdog 抢着拉起
AUTOSTART_SKIP_FILE = Path.home() / ".cache/dreambuddy-watchdog-autostart.skip"


def _age(path: Path) -> float:
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return 10**9


def _parse_iso(value) -> float:
    if not isinstance(value, str) or not value.strip():
        return 0.0
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _json_age(path: Path, field: str) -> float:
    """按 JSON 内时间戳字段计算年龄；缺失/非法/文件不存在返回 10^9（视为陈旧）。"""
    try:
        stamp = json.loads(path.read_text(encoding="utf-8")).get(field)
    except (OSError, ValueError):
        return 10**9
    ts = _parse_iso(stamp)
    return 10**9 if not ts else max(0.0, time.time() - ts)


def _active(unit: str) -> bool:
    out = subprocess.run(
        ["systemctl", "is-active", unit], capture_output=True, text=True, check=False
    ).stdout.strip()
    return out == "active"


def _unit_props(unit: str) -> dict:
    """读取 ActiveState 与状态变更时间（unix epoch，`@<ts>` 格式）。"""
    out = subprocess.run(
        [
            "systemctl",
            "show",
            unit,
            "-p",
            "ActiveState",
            "-p",
            "StateChangeTimestamp",
            "--timestamp=unix",
        ],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    props: dict[str, str] = {}
    for line in out.splitlines():
        key, _, value = line.partition("=")
        if key:
            props[key.strip()] = value.strip()
    return props


def _epoch(value: str) -> float:
    """systemctl `@<epoch>` / ISO → 秒；无法解析返回 0。"""
    text = str(value or "").strip()
    if not text:
        return 0.0
    if text.startswith("@"):
        try:
            return float(text[1:])
        except ValueError:
            return 0.0
    return _parse_iso(text)


def autostart(unit: str, now: float | None = None) -> dict | None:
    """单元非 active 且停机超过阈值 → `sudo -n systemctl start` 拉起。

    返回待通知条目（成功/失败各一条）；未触发返回 None。
    只做 start：不 stop、不 restart，避免与人工排查互相打断。
    """
    if str(os.getenv(AUTOSTART_DISABLE_ENV, "")).strip().lower() in (
        "0",
        "off",
        "false",
        "no",
    ):
        return None
    if AUTOSTART_SKIP_FILE.exists():
        print(f"[watchdog] autostart skipped by {AUTOSTART_SKIP_FILE}", flush=True)
        return None

    current = time.time() if now is None else now
    props = _unit_props(unit)
    state = str(props.get("ActiveState") or "")
    if state in ("active", "activating", "reloading"):
        return None
    changed = _epoch(str(props.get("StateChangeTimestamp") or ""))
    down = max(0.0, current - changed) if 0 < changed <= current else 0.0
    if down < AUTOSTART_MIN_DOWNTIME_SEC:
        return None

    result = subprocess.run(
        ["sudo", "-n", "systemctl", "start", unit],
        capture_output=True,
        text=True,
        check=False,
    )
    minutes = int(down / 60)
    if result.returncode == 0 and _active(unit):
        print(f"[watchdog] autostart {unit} ok after {minutes}min down", flush=True)
        return {
            "key": f"autostart:{unit}",
            "level": "P1",
            "text": (
                f"**已自动拉起**: `{unit}` 停机 {minutes}min"
                f"（阈值 {AUTOSTART_MIN_DOWNTIME_SEC // 60}min），watchdog 已 systemctl start，"
                "平仓与账本对账恢复"
            ),
        }

    detail = (result.stderr or result.stdout or "").strip().splitlines()
    print(f"[watchdog] autostart {unit} FAILED rc={result.returncode}", flush=True)
    return {
        "key": f"autostart:{unit}",
        "level": "P1",
        "text": (
            f"**自动拉起失败**: `{unit}` 停机 {minutes}min，"
            f"systemctl start 返回 {result.returncode}"
            + (f": {detail[0][:200]}" if detail else "")
            + "（需人工处理）"
        ),
    }


def autostart_units(now: float | None = None) -> list[dict]:
    items: list[dict] = []
    for unit in AUTOSTART_UNITS:
        try:
            item = autostart(unit, now=now)
        except Exception as exc:  # noqa: BLE001 — 自愈失败不能拖垮其余检查
            print(f"[watchdog] autostart {unit} error: {exc}", flush=True)
            continue
        if item is not None:
            items.append(item)
    return items


def check() -> list[dict]:
    problems: list[dict] = []
    for unit in ("dreambuddy-entry23", "dreambuddy-exit23"):
        if not _active(unit):
            problems.append(
                {"key": unit, "level": "P1", "text": f"**服务停止**: `{unit}` 不是 active"}
            )

    log_age = _age(LOG)
    if log_age > 600:
        problems.append(
            {
                "key": "entry23_log",
                "level": "P1",
                "text": f"**日志静默**: `entry23.log` 已 {int(log_age/60)}min 无更新",
            }
        )

    exit_log_age = _age(EXIT_LOG)
    if exit_log_age > 600:
        problems.append(
            {
                "key": "exit23_log",
                "level": "P1",
                "text": f"**日志静默**: `exit23.log` 已 {int(exit_log_age/60)}min 无更新",
            }
        )

    # 账本 24h 无任何写入（无成交、无对账变更）才提示；稳定持仓不写账本属正常
    if _active("dreambuddy-exit23") and _age(LEDGER) > 86400:
        problems.append(
            {
                "key": "ledger_db",
                "level": "P2",
                "text": "**账本异常**: `position_ledger.db` 24h 无写入或缺失",
            }
        )

    # 决策审计仅在真实 submit 时追加（WAIT/去重拦截不写），不承担存活/沉默信号；
    # 长期零下单兜底，与 monitoring.yaml execution_decisions_23 对齐 48h/P2。
    # 决策链路健康度由 chain_events 的 pipeline.decision 心跳判定（decision_flow_23）。
    dec_age = _age(DECISIONS)
    if dec_age > 172800:
        problems.append(
            {
                "key": "decisions_file",
                "level": "P2",
                "text": f"**长期零下单**: `execution_decisions.jsonl` 已 {int(dec_age/3600)}h 无真实 submit（WAIT/去重拦截不写此文件；决策链路健康度看 decision_flow_23，异常应为 P1）",
            }
        )

    usage = shutil.disk_usage("/")
    pct = usage.used / usage.total * 100
    if pct >= 90:
        problems.append(
            {"key": "disk", "level": "P2", "text": f"**磁盘告警**: 根分区使用率 {pct:.0f}%"}
        )

    # 与 dal-backup 的 VACUUM INTO 预检保持同一口径：即使使用率未到 90%，
    # 可用空间不足主库 120% 也会导致下一次全量备份失败，需提前清理。
    try:
        db_size = DAL_DB.stat().st_size
    except OSError:
        pass
    else:
        required = db_size * DAL_BACKUP_REQUIRED_FREE_RATIO
        if usage.free < required:
            gb = 1024**3
            problems.append(
                {
                    "key": "disk_backup_headroom",
                    "level": "P1",
                    "text": (
                        "**备份余量不足**: 根分区可用 "
                        f"{usage.free / gb:.1f}G，低于 DAL 主库 ×1.2 所需 "
                        f"{required / gb:.1f}G；请先执行 backup-retention 清理"
                    ),
                }
            )

    # ---- 新闻链路（2026-11-30 scheduler TimeoutStartSec 自杀循环停摆 2 天事故）----
    if not _active(NEWS_SCHEDULER_UNIT):
        problems.append(
            {
                "key": "news_scheduler",
                "level": "P1",
                "text": f"**新闻链路停摆**: `{NEWS_SCHEDULER_UNIT}` 不是 active，hot_news 将停止刷新",
            }
        )

    hot_age = _json_age(HOT_NEWS, "generated_at")
    if hot_age > HOT_NEWS_TTL:
        problems.append(
            {
                "key": "news_hot_stale",
                "level": "P1",
                "text": f"**新闻榜陈旧**: `hot_news.json` 已 {hot_age / 60:.0f}min 未刷新（阈值 60min）",
            }
        )

    digest_age = _json_age(NEWS_DIGEST, "generated_at")
    if digest_age > NEWS_DIGEST_TTL:
        problems.append(
            {
                "key": "news_digest_stale",
                "level": "P2",
                "text": f"**新闻检索库陈旧**: `news_digest.json` 已 {digest_age / 3600:.0f}h 未刷新",
            }
        )

    if _age(EVENTS_SRC) > EVENTS_SRC_TTL:
        problems.append(
            {
                "key": "events_src_stale",
                "level": "P2",
                "text": "**新闻输入源陈旧**: `events.jsonl` 26h 无更新（本地采集中断？）",
            }
        )
    return problems


def _load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))


def _notify(text: str, level: str = "P1") -> bool:
    payload = json.dumps({"level": level, "text": text}).encode()
    req = urllib.request.Request(
        RECEIVER, data=payload, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status == 200
    except OSError:
        return False


def main() -> int:
    state = _load_state()
    now = time.time()
    sent = 0
    # 先自愈再检查：拉起成功后 check() 不再报「服务停止」，避免同一事件双报
    for item in autostart_units(now=now) + check():
        if now - float(state.get(item["key"], 0)) < COOLDOWN:
            continue
        if _notify(item["text"], item.get("level", "P1")):
            state[item["key"]] = now
            sent += 1
    _save_state({k: v for k, v in state.items() if now - float(v) < 86400})
    print(f"[watchdog] sent={sent}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
