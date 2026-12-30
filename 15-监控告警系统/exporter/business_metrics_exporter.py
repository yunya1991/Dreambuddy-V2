#!/usr/bin/env python3
"""DreamBuddy 业务指标导出器（只读，:9101）。

一期聚焦 23 推理信号链：
  - 信号产出/静默/置信度分布/契约完整率
  - 发件箱状态（SQLite 只读）
  - 产物新鲜度（monitoring.yaml artifacts）
  - entry23 期望模式 vs 实际模式
  - entry23/exit23 存活、22 账本与 SL/TP 补挂（TD §13.8）
  - 14-V15 每轮链路快照（保证金利用率 / 信号闸门结局 / 加仓网格缺口）
  - 3+3 单元格成熟度（domains.yaml）

不写任何业务文件，不触发交易动作。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config/monitoring.yaml"
DEFAULT_DOMAINS = Path(__file__).resolve().parent.parent / "config/domains.yaml"
METRIC_PREFIX = "dreambuddy_"
# 反射性指标新鲜度门槛：停更 symbol（含夜间无行情的股票）不再导出当前值/恒定序列，
# 否则 24h 窗口内残存的少量样本会触发恒 1 的假告警
_REFLEXIVITY_FRESH_SECONDS = 3 * 3600
MATURITY = {"M0": 0, "M1": 1, "M2": 2, "M3": 3, "M4": 4, "M5": 5}
_cache = {"text": "", "ts": 0.0, "lock": threading.Lock()}
_provider = None


def _now() -> float:
    return time.time()


def _iso_to_ts(value: str) -> float:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0.0


def _iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _last_field_ts(path: Path, field: str) -> float:
    """取 JSON/JSONL 中最后一条记录的指定时间戳字段（epoch 秒）。

    单 JSON 对象 → 解析整个文件；JSONL（多行）→ 从后向前取第一条含 ``field`` 的有效行。
    解析失败或字段缺失 → 返回 0.0（与 ``_iso_to_ts`` 失败语义一致，调用方按 falsy 回退 mtime）。

    修复 2026-12-05 误报：旧实现用 ``json.loads(整个文件)`` 解析 JSONL 多行必然 ValueError，
    被 except 吞掉后 age 恒回退 mtime——文件一旦被 touch/备份改 mtime，age 即失真。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return 0.0
    # 先尝试整体解析（单 JSON 文件，如 cycle_state.json）
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        return _iso_to_ts(str(data.get(field)))
    # JSONL：从后向前找第一条含 field 的有效行（如 event_gate_closes.jsonl / order_gate_audit.jsonl）
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and field in record:
            return _iso_to_ts(str(record.get(field)))
    return 0.0


# 42 双写过渡期总线仍可能用旧别名发布，告警判定前先归一到规范源名。
_BUS_SOURCE_ALIASES = {
    "strategic_extension": "43-strategic",
    "43-strategic-extension": "43-strategic",
    "bcrm": "11-bcrm",
    "bdsm": "11-bdsm",
    "washout": "11-washout",
    "event-arbitrage": "11-event-arbitrage",
    "event_arbitrage": "11-event-arbitrage",
    "bcrm-tactical": "11-bcrm-tactical",
    "bcrm_tactical": "11-bcrm-tactical",
    "contradiction": "23-contradiction",
}


def _canonical_source(name: object) -> str:
    value = str(name or "").strip()
    return _BUS_SOURCE_ALIASES.get(value, value)


def _read_event_source_mode(repo: Path) -> str:
    """读取事件源共享开关：legacy（默认）/ event29。"""
    data = _read_json(repo / "29-事件驱动策略系统/runtime/event_source_switch.json")
    mode = str((data or {}).get("mode") or "").strip().lower()
    return mode if mode in ("legacy", "event29") else "legacy"


# 14-V15 每轮链路日志（每小时一行，按本地日期分文件）
V15_CHAIN_DIR = "14-V15经典马丁策略/data/monitor"


def _v15_chain_path(repo: Path) -> Path | None:
    """取最新一天的 V15 链路日志 ``chain_<YYYYMMDD>.jsonl``（今天→昨天）。"""
    base = repo / V15_CHAIN_DIR
    for offset in (0, 1):
        day = (datetime.now() - timedelta(days=offset)).strftime("%Y%m%d")
        path = base / f"chain_{day}.jsonl"
        if path.exists():
            return path
    return None


def _tail_jsonl(path: Path, limit: int = 500) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            block = min(size, 512 * 1024)
            fh.seek(size - block)
            chunk = fh.read().decode("utf-8", errors="ignore")
        for line in chunk.splitlines()[-limit:]:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        return []
    return rows


def _last_node_ts(path: Path, node: str, max_bytes: int = 2 * 1024 * 1024) -> float:
    """从文件尾部向前扫描，返回匹配 node 的最新事件 ts（0 表示未找到）。"""
    if not path.exists():
        return 0.0
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            block = min(size, max_bytes)
            fh.seek(size - block)
            chunk = fh.read().decode("utf-8", errors="ignore")
    except OSError:
        return 0.0
    for line in reversed(chunk.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if str(rec.get("node") or "") != node:
            continue
        ts = _iso_to_ts(str(rec.get("ts") or ""))
        if ts:
            return ts
    return 0.0


def _iter_jsonl_since(path: Path, cutoff_ts: float, stages: tuple[str, ...] = ()) -> Iterator[dict]:
    """流式读取 JSONL 并按 ts 过滤（替代 _tail_jsonl 的 512KB 截断，覆盖完整窗口）。

    _tail_jsonl 只读文件尾部 512KB（≈3000 行），24h 指标会被压成几分钟窗口，
    导致 r_reflexivity_distinct_24h 恒为 1（ReflexivityConstant 误报）。
    """
    if not path.exists():
        return
    markers = tuple(f'"{s}"' for s in stages)
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if markers and not any(m in line for m in markers):
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if stages and str(rec.get("stage") or "") not in stages:
                    continue
                if _iso_to_ts(str(rec.get("ts") or "")) < cutoff_ts:
                    continue
                yield rec
    except OSError:
        return


def _signal_of(rec: dict) -> dict:
    for key in ("decision", "signal"):
        if isinstance(rec.get(key), dict):
            return rec[key]
    return rec


def _metric(name: str, value: float, **labels: str) -> str:
    tag = ",".join(f'{k}="{v}"' for k, v in labels.items())
    suffix = f"{{{tag}}}" if tag else ""
    return f"{METRIC_PREFIX}{name}{suffix} {value}"


# 大文件行数统计的 TTL 缓存：bodies.jsonl 已达 94MB，不能每 15s scrape 全量扫。
_COUNT_CACHE: dict[tuple[str, str], tuple[float, int]] = {}


def _count_jsonl_rows(path: Path, *, source: str | None = None, ttl: float = 300.0) -> int:
    """统计 JSONL 行数（可选按 `source` 字段过滤），带 TTL 缓存；读取失败返回 -1。

    只用于「源侧是否仍在产出」的活性判断（SPEC-WSCN-DEEP-CORPUS C3），
    不需要实时精度，TTL 与告警 `for: 30m` / `offset 3d` 粒度匹配。
    """
    key = (str(path), source or "")
    now = _now()
    hit = _COUNT_CACHE.get(key)
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    if not path.is_file():
        return -1
    n = 0
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            if source is None:
                for _ in fh:
                    n += 1
            else:
                needle = f'"source": "{source}"'
                compact = f'"source":"{source}"'
                for line in fh:
                    if needle in line or compact in line:
                        n += 1
    except OSError:
        return -1
    _COUNT_CACHE[key] = (now, n)
    return n


class Collector:
    def __init__(self, repo: Path, config_path: Path, domains_path: Path) -> None:
        self.repo = repo
        self.config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        self.domains = yaml.safe_load(domains_path.read_text(encoding="utf-8")) or {}
        self.signals = self.config.get("signals", {})
        self.workstream = self.config.get("workstream", {})
        self.gates = self.config.get("gates", {})

    # ---------- 23 信号 ----------
    def signal_metrics(self) -> list[str]:
        audit = self.repo / self.signals.get(
            "decision_audit", "23-四层闭环自进化交易架构/runtime/execution_decisions.jsonl"
        )
        rows = _tail_jsonl(audit)
        out = []
        if audit.exists():
            out.append(
                _metric(
                    "signal_last_timestamp_seconds", audit.stat().st_mtime, source="23-evolution"
                )
            )
        else:
            out.append(_metric("signal_last_timestamp_seconds", 0, source="23-evolution"))

        required = self.signals.get("required_top_level") or []
        required_payload = self.signals.get("required_payload_23") or []
        valid = 0
        missing: dict[str, int] = {}
        confidences: list[float] = []
        counts: dict[tuple[str, str], int] = {}
        cutoff = _now() - 86400
        recent = 0
        for rec in rows:
            # 只统计携带完整信号的审计记录；旧版仅摘要的记录无法参与契约校验
            if "signal" not in rec and "payload" not in rec:
                continue
            sig = _signal_of(rec)
            ts = _iso_to_ts(str(sig.get("ts") or rec.get("ts") or "")) or 0.0
            if ts and ts < cutoff:
                continue
            recent += 1
            gaps = [f for f in required if f not in sig]
            payload = sig.get("payload") if isinstance(sig.get("payload"), dict) else {}
            if str(sig.get("source") or "") == "23-evolution":
                gaps.extend(f"payload.{f}" for f in required_payload if f not in payload)
            if not gaps:
                valid += 1
            for f in gaps:
                missing[f] = missing.get(f, 0) + 1
            try:
                confidences.append(float(sig.get("confidence")))
            except (TypeError, ValueError):
                pass
            sym = str(sig.get("symbol") or rec.get("symbol") or "?")
            act = str(payload.get("action") or sig.get("action") or "?")
            counts[(sym, act)] = counts.get((sym, act), 0) + 1

        out.append(_metric("signal_samples_recent", recent, source="23-evolution"))
        if recent:
            out.append(
                _metric(
                    "signal_schema_valid_ratio", round(valid / recent, 4), source="23-evolution"
                )
            )
        out.append(
            _metric(
                "signal_confidence_stdev",
                round(statistics.pstdev(confidences), 4) if len(confidences) > 1 else 0,
            )
        )
        for (sym, act), n in sorted(counts.items()):
            out.append(
                _metric("signal_generated_total", n, source="23-evolution", symbol=sym, action=act)
            )
        for field, n in sorted(missing.items()):
            out.append(
                _metric("signal_missing_fields_total", n, source="23-evolution", field=field)
            )

        expected = str(self.signals.get("expected_mode", "live"))
        actual_dry = self._entry_dry_run()
        mismatch = 1 if (expected == "live" and actual_dry) else 0
        out.append(_metric("signal_mode_mismatch", mismatch, source="23-evolution"))
        out.append(_metric("entry23_active", 1 if self._active("dreambuddy-entry23") else 0))
        return out

    @staticmethod
    def _active(unit: str) -> bool:
        try:
            return (
                subprocess.run(
                    ["systemctl", "is-active", unit], capture_output=True, text=True, timeout=5
                ).stdout.strip()
                == "active"
            )
        except (OSError, subprocess.SubprocessError):
            return False

    @staticmethod
    def _entry_dry_run() -> bool:
        try:
            out = subprocess.run(
                ["systemctl", "show", "dreambuddy-entry23", "-p", "ExecStart"],
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout
            return "--dry-run" in out
        except (OSError, subprocess.SubprocessError):
            return False

    # ---------- 发件箱 ----------
    def outbox_metrics(self) -> list[str]:
        db = self.repo / self.signals.get(
            "outbox_db", "23-四层闭环自进化交易架构/runtime/execution_outbox.db"
        )
        if not db.exists():
            return [_metric("outbox_stuck", 0, state="unknown")]
        stuck_after = float(self.signals.get("outbox_stuck_seconds", 300))
        out: list[str] = []
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
            cur = conn.cursor()
            tables = [
                r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
            ]
            if not tables:
                return [_metric("outbox_stuck", 0, state="unknown")]
            table = "outbox" if "outbox" in tables else tables[0]
            cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})")]
            status_col = next((c for c in ("status", "state") if c in cols), None)
            ts_col = next(
                (c for c in ("updated_at", "created_at", "ts", "timestamp") if c in cols), None
            )
            if not status_col:
                return [_metric("outbox_stuck", 0, state="unknown")]
            if ts_col:
                sql = (
                    f"SELECT {status_col}, COUNT(*), "
                    f"SUM(CASE WHEN {status_col} NOT IN ('filled','failed','cancelled','canceled','done','submitted','archived') "
                    f"AND datetime(replace({ts_col}, 'T', ' ')) < datetime('now', '-{int(stuck_after)} seconds') "
                    f"THEN 1 ELSE 0 END) FROM {table} GROUP BY {status_col}"
                )
            else:
                sql = f"SELECT {status_col}, COUNT(*), 0 FROM {table} GROUP BY {status_col}"
            for status, total, stuck in cur.execute(sql):
                out.append(_metric("outbox_items", total, state=str(status)))
                out.append(_metric("outbox_stuck", stuck or 0, state=str(status)))
            # 可用保证金不足导致的拒单：区分「资金不足」与「参数/网关」类失败
            if "last_error" in cols:
                try:
                    n_insufficient = cur.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE {status_col}='failed' "
                        f"AND lower(last_error) LIKE '%insufficient%'"
                    ).fetchone()[0]
                    out.append(_metric("outbox_failed_insufficient_margin", n_insufficient or 0))
                except sqlite3.Error:
                    pass
            conn.close()
        except sqlite3.Error:
            return [_metric("outbox_stuck", 0, state="error")]
        return out

    # ---------- 23 全市场探索（币种池） ----------
    def universe_metrics(self) -> list[str]:
        """全市场探索快照指标（11 退役后默认关闭，避免永久误报）。"""
        cfg = self.config.get("universe", {}) or {}
        if not cfg.get("enabled", False):
            return []
        path = self.repo / str(
            cfg.get("path", "23-四层闭环自进化交易架构/runtime/universe_snapshot.json")
        )
        stale_age = 86400.0
        try:
            snap = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return [
                _metric("evolution_universe_snapshot_age_seconds", stale_age),
                _metric("evolution_scan_failed", 1),
            ]
        age = max(0.0, _now() - float(snap.get("ts") or 0.0))
        return [
            _metric("evolution_universe_snapshot_age_seconds", round(age, 1)),
            _metric("evolution_base_count", int(snap.get("base_count") or 0)),
            _metric("evolution_scan_candidates", int(snap.get("scan_candidates") or 0)),
            _metric("evolution_scan_new", int(snap.get("scan_new") or 0)),
            _metric("evolution_pool_size", int(snap.get("pool_size") or 0)),
            _metric("evolution_pool_truncated", int(snap.get("truncated") or 0)),
            _metric("evolution_scan_failed", 1 if snap.get("scan_failed") else 0),
        ]

    # ---------- 22 公共执行 / 23 进程（TD §13.8） ----------
    def execution_metrics(self) -> list[str]:
        ex = self.config.get("execution", {}) or {}
        out = [
            _metric(
                "exit23_active",
                1 if self._active(str(ex.get("exit23_unit", "dreambuddy-exit23"))) else 0,
            ),
        ]
        out.extend(self._ledger_metrics(ex))
        out.extend(self._sltp_metrics(ex))
        out.extend(self._cycle_metrics())
        return out

    def _cycle_metrics(self) -> list[str]:
        """40→23 周期上下文新鲜度（P2-5 trace 配套监控）。"""
        base = self.repo / "40-周期神经网络系统"

        def _age(name: str) -> float:
            try:
                return max(0.0, _now() - (base / name).stat().st_mtime)
            except OSError:
                return 86400.0

        cs_age = _age("cycle_state.json")
        sm_age = _age("strategy_mapping.json")
        return [
            _metric("cycle_state_age_seconds", round(cs_age, 1)),
            _metric("strategy_mapping_age_seconds", round(sm_age, 1)),
            _metric("cycle_context_available", 0 if cs_age > 72 * 3600 else 1),
        ]

    def _ledger_metrics(self, ex: dict) -> list[str]:
        db = self.repo / str(ex.get("ledger_db", "22-执行引擎中心/runtime/position_ledger.db"))
        if not db.exists():
            return [
                _metric("ledger_positions", 0),
                _metric("ledger_effective_positions", 0),
                _metric("ledger_stale_excluded", 0),
                _metric("ledger_last_write_age_seconds", 86400),
                _metric("ledger_reconcile_updated_1h", 0),
                _metric("ledger_ghost_closed_24h", 0),
                _metric("ledger_ghost_stale_24h", 0),
                _metric("ledger_ghost_exchange_flat_24h", 0),
                _metric("ledger_ghost_pending", 0),
                _metric("ledger_ghost_pending_max_age_seconds", 0),
                _metric("ledger_exchange_sltp_24h", 0),
                _metric("ledger_stale_positions", 0),
                _metric("ledger_breaks_open", 0),
                _metric("ledger_breaks_overdue", 0),
                _metric("ledger_miss_max", 0),
                _metric("ledger_reservations_held", 0),
                _metric("ledger_domain_qty_mismatch", 0),
                _metric("ledger_janitor_age_seconds", 86400),
                _metric("ledger_feed_state", 1),
            ]
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
            cur = conn.cursor()

            def _scalar(sql: str, params=()) -> float:
                try:
                    row = cur.execute(sql, params).fetchone()
                    return float(row[0]) if row and row[0] is not None else 0.0
                except sqlite3.Error:
                    return 0.0

            positions = cur.execute("SELECT COUNT(*) FROM positions WHERE qty > 1e-9").fetchone()[0]
            # 有效持仓口径（list_effective_positions 修复的观测面）：
            # 心跳过期回退也必须 status='open'，stale 仓位不得占用有效额度。
            # ledger_stale_excluded > 0 是「stale 被正确排除」的正向证据。
            try:
                effective = int(
                    cur.execute(
                        "SELECT COUNT(*) FROM positions WHERE qty > 1e-9 AND status='open'"
                    ).fetchone()[0]
                )
            except sqlite3.Error:
                effective = int(positions)  # 旧库无 status 列：等价于修复前口径
            stale_excluded = max(0, int(positions) - effective)
            last = cur.execute("SELECT MAX(ts) FROM fills").fetchone()[0]
            updated = cur.execute(
                "SELECT COUNT(*) FROM fills WHERE action='reconcile_update' AND ts >= ?",
                (_iso_utc(_now() - 3600),),
            ).fetchone()[0]
            _ghost_rows = cur.execute(
                "SELECT exit_reason, COUNT(*) FROM cooldowns WHERE exit_reason IN"
                " ('ghost_stale','ghost_exchange_flat','exchange_sltp') AND close_ts >= ?"
                " GROUP BY exit_reason",
                (_iso_utc(_now() - 86400),),
            ).fetchall()
            _ghost_map = {str(r[0]): int(r[1]) for r in _ghost_rows}
            ghost_stale = _ghost_map.get("ghost_stale", 0)
            ghost_flat = _ghost_map.get("ghost_exchange_flat", 0)
            exchange_sltp = _ghost_map.get("exchange_sltp", 0)
            ghost = ghost_stale + ghost_flat
            # P1/P2：域归因与巡检健康（旧库无新表时按 0/正常处理）
            stale_pos = int(_scalar("SELECT COUNT(*) FROM positions WHERE status='stale'"))
            breaks_open = int(_scalar("SELECT COUNT(*) FROM recon_breaks WHERE state='OPEN'"))
            breaks_overdue = int(
                _scalar(
                    "SELECT COUNT(*) FROM recon_breaks WHERE state IN ('OPEN','ACK')"
                    " AND sla_due_at IS NOT NULL AND sla_due_at < ?",
                    (_iso_utc(_now()),),
                )
            )
            miss_max = int(_scalar("SELECT COALESCE(MAX(miss_count),0) FROM positions"))
            resv_held = int(_scalar("SELECT COUNT(*) FROM reservations WHERE state='held'"))
            _pos_sum = _scalar("SELECT COALESCE(SUM(qty),0) FROM positions WHERE qty > 1e-9")
            _dom_sum = _scalar("SELECT COALESCE(SUM(qty),0) FROM domain_positions WHERE qty > 1e-9")
            mismatch = 1 if abs(_pos_sum - _dom_sum) > 1e-9 else 0
            _hb = _scalar("SELECT 1 FROM ledger_heartbeat WHERE id=1")
            _hb_ts = None
            if _hb:
                try:
                    _hb_ts = cur.execute("SELECT ts FROM ledger_heartbeat WHERE id=1").fetchone()[0]
                except sqlite3.Error:
                    _hb_ts = None
            _feed = "ok"
            try:
                _row = cur.execute(
                    "SELECT value FROM ledger_settings WHERE key='feed_state'"
                ).fetchone()
                _feed = str(_row[0]) if _row and _row[0] else "ok"
            except sqlite3.Error:
                _feed = "ok"
            # P0-A 状态式幽灵仓：verified_at 超过 close_after_seconds 仍未平掉，
            # 说明自动平仓未生效（如 exchange_fill_id 去重吞掉剩余量）。该口径
            # 不依赖 cooldowns（仅平仓成功时写入），跨 exit23 重启有效。
            _close_after = _scalar(
                "SELECT CAST(value AS REAL) FROM ledger_settings WHERE key='close_after_seconds'"
            )
            if _close_after <= 0:
                _close_after = 3600.0
            ghost_pending = 0
            ghost_pending_max_age = 0.0
            try:
                _verified_rows = cur.execute(
                    "SELECT verified_at FROM positions"
                    " WHERE qty > 1e-9 AND verified_at IS NOT NULL"
                ).fetchall()
            except sqlite3.Error:
                _verified_rows = []
            for (_verified_at,) in _verified_rows:
                try:
                    _dt = datetime.fromisoformat(str(_verified_at).replace("Z", "+00:00"))
                except (TypeError, ValueError):
                    continue
                if _dt.tzinfo is None:
                    _dt = _dt.replace(tzinfo=timezone.utc)
                _age = max(0.0, _now() - _dt.timestamp())
                if _age > _close_after:
                    ghost_pending += 1
                    ghost_pending_max_age = max(ghost_pending_max_age, _age)
            conn.close()
        except sqlite3.Error:
            return [_metric("ledger_error", 1)]
        age = max(0.0, _now() - _iso_to_ts(str(last))) if last else 86400.0
        janitor_age = max(0.0, _now() - _iso_to_ts(str(_hb_ts))) if _hb_ts else 86400.0
        feed_state = {"ok": 0, "degraded": 1, "stale": 2}.get(_feed, 1)
        return [
            _metric("ledger_positions", positions),
            _metric("ledger_effective_positions", effective),
            _metric("ledger_stale_excluded", stale_excluded),
            _metric("ledger_last_write_age_seconds", round(age, 1)),
            _metric("ledger_reconcile_updated_1h", updated),
            _metric("ledger_ghost_closed_24h", ghost),
            _metric("ledger_ghost_stale_24h", ghost_stale),
            _metric("ledger_ghost_exchange_flat_24h", ghost_flat),
            _metric("ledger_ghost_pending", ghost_pending),
            _metric("ledger_ghost_pending_max_age_seconds", round(ghost_pending_max_age, 1)),
            _metric("ledger_exchange_sltp_24h", exchange_sltp),
            _metric("ledger_stale_positions", stale_pos),
            _metric("ledger_breaks_open", breaks_open),
            _metric("ledger_breaks_overdue", breaks_overdue),
            _metric("ledger_miss_max", miss_max),
            _metric("ledger_reservations_held", resv_held),
            _metric("ledger_domain_qty_mismatch", mismatch),
            _metric("ledger_janitor_age_seconds", round(janitor_age, 1)),
            _metric("ledger_feed_state", feed_state),
        ]

    def _sltp_metrics(self, ex: dict) -> list[str]:
        path = self.repo / str(ex.get("sltp_audit", "22-执行引擎中心/audit/sltp_reconcile.jsonl"))
        if not path.exists():
            return [
                _metric("sltp_reconcile_age_seconds", 86400),
                _metric("sltp_reconcile_patched_1h", 0),
                _metric("sltp_reconcile_failed_1h", 0),
                _metric("sltp_reconcile_query_failed_1h", 0),
            ]
        age = max(0.0, _now() - path.stat().st_mtime)
        patched = failed = query_failed = 0
        cutoff = _now() - 3600
        _summaries = []
        _details = []
        for rec in _tail_jsonl(path, limit=2000):
            ts = _iso_to_ts(str(rec.get("ts") or ""))
            if not ts or ts < cutoff:
                continue
            if rec.get("kind") == "summary":
                _summaries.append(rec)
            elif "ok" in rec or rec.get("kind") == "algo_query_fail":
                _details.append(rec)
        if _summaries:
            patched = sum(int(r.get("patched") or 0) for r in _summaries)
            failed = sum(int(r.get("failed") or 0) for r in _summaries)
            query_failed = sum(int(r.get("query_failed") or 0) for r in _summaries)
        else:
            patched = sum(1 for r in _details if r.get("ok"))
            failed = sum(1 for r in _details if r.get("ok") is False)
            query_failed = sum(1 for r in _details if r.get("kind") == "algo_query_fail")
        return [
            _metric("sltp_reconcile_age_seconds", round(age, 1)),
            _metric("sltp_reconcile_patched_1h", patched),
            _metric("sltp_reconcile_failed_1h", failed),
            _metric("sltp_reconcile_query_failed_1h", query_failed),
        ]

    # ---------- A 类交易链路事件（TD §13.4） ----------
    def chain_metrics(self) -> list[str]:
        runtime = self.repo / "23-四层闭环自进化交易架构/runtime"
        cutoff_24h = _now() - 86400
        cutoff_1h = _now() - 3600
        rows: list[dict] = []
        for path in sorted(runtime.glob("chain_events-*.jsonl"))[-2:]:
            rows.extend(_tail_jsonl(path, limit=5000))

        stage_counts: dict[tuple[str, str], int] = {}
        chains: dict[str, set[str]] = {}
        blocked_chains: set[str] = set()
        blocked_reasons: dict[str, int] = {}
        wait_reasons: dict[str, int] = {}
        exit_size_unknown = 0
        exit_close_failed: dict[str, int] = {}

        for rec in rows:
            ts = _iso_to_ts(str(rec.get("ts") or ""))
            if not ts or ts < cutoff_24h:
                continue
            stage = str(rec.get("stage") or "?")
            status = str(rec.get("status") or "?")
            stage_counts[(stage, status)] = stage_counts.get((stage, status), 0) + 1
            cid = str(rec.get("chain_id") or rec.get("trace_id") or rec.get("decision_id") or "")
            if cid:
                chains.setdefault(cid, set()).add(stage)
            data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
            # N11 拦截（如已有持仓）是策略主动终止，不是静默断链；
            # 计入完成率会让正常拦截长期压低 ratio 并触发 ChainBroken/ChainCompletionLow 误报
            if stage == "N11" and status == "blocked" and cid:
                blocked_chains.add(cid)
                _gate = str(data.get("gate") or "unknown")
                blocked_reasons[_gate] = blocked_reasons.get(_gate, 0) + 1
            if stage == "N8" and status == "skip":
                reason = str(data.get("reason_category") or "unknown")
                wait_reasons[reason] = wait_reasons.get(reason, 0) + 1
            if ts >= cutoff_1h:
                if (
                    stage == "E4"
                    and status == "failed"
                    and str(data.get("reason_code")) == "SIZE_UNKNOWN"
                ):
                    exit_size_unknown += 1
                if stage == "E5" and status == "failed":
                    rc = str(data.get("reason_code") or "UNKNOWN")
                    exit_close_failed[rc] = exit_close_failed.get(rc, 0) + 1

        out: list[str] = []
        for (stage, status), n in sorted(stage_counts.items()):
            out.append(_metric("chain_stage_total", n, stage=stage, status=status))
        if chains:
            signal_chains = [
                stages
                for cid, stages in chains.items()
                if "N10" in stages and cid not in blocked_chains
            ]
            if signal_chains:
                complete = sum(1 for stages in signal_chains if {"N12", "N14"} <= stages)
                out.append(
                    _metric("chain_completion_ratio", round(complete / len(signal_chains), 4))
                )
                for required in ("N12", "N14"):
                    missing = sum(1 for stages in signal_chains if required not in stages)
                    out.append(_metric("chain_missing_stage_total", missing, stage=required))
        for gate, n in sorted(blocked_reasons.items()):
            out.append(_metric("chain_blocked_total", n, gate=gate))
        wait_total = sum(wait_reasons.values())
        if wait_total:
            out.append(_metric("chain_wait_events_total", wait_total))
            for reason, n in sorted(wait_reasons.items()):
                out.append(_metric("chain_wait_total", n, reason=reason))
            broken = wait_reasons.get("unknown", 0)
            out.append(_metric("wait_vs_broken_ratio", round(broken / wait_total, 4)))
            out.append(_metric("chain_broken_total", broken))

        out.append(_metric("exit_size_unknown_total", exit_size_unknown))
        for rc, n in sorted(exit_close_failed.items()):
            out.append(_metric("exit_close_failed_total", n, reason_code=rc))
        return out

    # ---------- 22 契约告警 ----------
    def contract_metrics(self) -> list[str]:
        path = self.repo / "22-执行引擎中心/audit/contract_violations.jsonl"
        cutoff = _now() - 3600
        counts: dict[str, int] = {}
        if path.exists():
            for rec in _tail_jsonl(path, limit=2000):
                ts = _iso_to_ts(str(rec.get("ts") or ""))
                if ts and ts >= cutoff:
                    src = str(rec.get("source") or "unknown")
                    counts[src] = counts.get(src, 0) + 1
        out = [
            _metric(
                "contract_mode_alert_only",
                1 if os.getenv("EXECUTION_CONTRACT_MODE", "alert") == "alert" else 0,
            )
        ]
        for src, n in sorted(counts.items()):
            out.append(_metric("contract_violations_1h", n, source=src))
        return out

    # ---------- 22 离场权威（ExitAuthority）----------
    # 只读旁路：扫描 22 audit/exit_authority.jsonl + runtime/exit_authority_state.json，
    # 覆盖本轮修复的静默失效模式（观测永不改变交易判定）：
    #   1) 真实 ATR 注入「看似启用实则一直 0.02」→ atr_source 分布 + fallback 归因；
    #   2) 手续费归一化后费用 join 缺失（net_pnl_after_fee 为 None）→ 无法复盘费用；
    #   3) 保本 guard 失效（trailing_stop 越过入场价）→ 从 state 直接探针；
    #   4) 平仓/减仓执行失败 → 风险未释放，P0。
    def exit_authority_metrics(self) -> list[str]:
        audit = self.repo / "22-执行引擎中心/audit/exit_authority.jsonl"
        state_path = self.repo / "22-执行引擎中心/runtime/exit_authority_state.json"
        now = _now()
        cutoff_1h = now - 3600

        decisions_1h = 0
        close_failed_1h = 0
        close_total_1h = 0
        close_fee_missing_1h = 0
        atr_source: dict[str, int] = {}
        atr_fallback: dict[str, int] = {}
        latest_summary: dict = {}
        latest_summary_ts = 0.0

        for rec in _tail_jsonl(audit, limit=5000):
            ts = _iso_to_ts(str(rec.get("ts") or ""))
            event = str(rec.get("event") or "")
            if event == "summary":
                if ts and ts >= latest_summary_ts:
                    latest_summary_ts = ts
                    latest_summary = rec
                continue
            if not ts or ts < cutoff_1h:
                continue
            if event == "atr_fallback":
                reason = str(rec.get("reason") or "unknown")
                atr_fallback[reason] = atr_fallback.get(reason, 0) + 1
                continue
            if event != "decision":
                continue
            decisions_1h += 1
            src = str(rec.get("atr_source") or "unknown")
            atr_source[src] = atr_source.get(src, 0) + 1
            action = str(rec.get("action") or "")
            executed = bool(rec.get("executed"))
            if action in ("close", "reduce") and not executed and not rec.get("skipped"):
                close_failed_1h += 1
            if action == "close" and executed:
                close_total_1h += 1
                if rec.get("net_pnl_after_fee") is None:
                    close_fee_missing_1h += 1

        out: list[str] = []
        heartbeat_age = (now - latest_summary_ts) if latest_summary_ts else 86400.0
        out.append(_metric("exit_authority_heartbeat_age_seconds", round(heartbeat_age, 1)))
        out.append(
            _metric(
                "exit_authority_real_atr_enabled",
                1 if latest_summary.get("real_atr_enabled") else 0,
            )
        )
        out.append(_metric("exit_authority_live", 1 if latest_summary.get("live") else 0))
        out.append(_metric("exit_authority_decisions_1h", decisions_1h))
        out.append(_metric("exit_authority_close_failed_1h", close_failed_1h))
        out.append(_metric("exit_close_total_1h", close_total_1h))
        out.append(_metric("exit_close_fee_missing_1h", close_fee_missing_1h))
        for src, n in sorted(atr_source.items()):
            out.append(_metric("exit_atr_source_1h", n, source=src))
        # 样本守卫：无决策时不输出比率，避免「无信号 → ratio=0 → 误报」
        if decisions_1h:
            # 真实 ATR 来源按前缀识别（周期可配 1H/4H/1D），禁止写死某一档，
            # 否则切换周期后真实占比恒为 0，会触发 ExitAtrDegraded 误报。
            real = sum(n for src, n in atr_source.items() if src.startswith("okx_"))
            out.append(_metric("exit_atr_real_ratio_1h", round(real / decisions_1h, 4)))
        for reason, n in sorted(atr_fallback.items()):
            out.append(_metric("exit_atr_fallback_1h", n, reason=reason))

        # 当前态：state 直接探针（保本 guard / 最新 ATR / trailing 激活数）
        state = _read_json(state_path) or {}
        positions = state.get("positions") if isinstance(state.get("positions"), dict) else {}
        armed = 0
        breakeven_violation = 0
        for key, st in positions.items():
            if not isinstance(st, dict):
                continue
            inst_id, _, pos_side = str(key).partition("|")
            entry = float(st.get("entry_price") or 0.0)
            stop = float(st.get("trailing_stop_price") or 0.0)
            is_armed = bool(st.get("trailing_armed"))
            if is_armed:
                armed += 1
            atr_pct = st.get("atr_pct")
            if atr_pct is not None:
                out.append(
                    _metric(
                        "exit_atr_pct_latest",
                        float(atr_pct),
                        inst_id=inst_id,
                        source=str(st.get("atr_source") or "unknown"),
                    )
                )
            # 保本 guard：激活后跟踪止损价不得越过入场价（多头 < entry / 空头 > entry）
            if is_armed and entry > 0 and stop > 0:
                if pos_side == "long" and stop < entry * (1 - 1e-9):
                    breakeven_violation += 1
                elif pos_side == "short" and stop > entry * (1 + 1e-9):
                    breakeven_violation += 1
        out.append(_metric("exit_positions_state", len(positions)))
        out.append(_metric("exit_positions_trailing_armed", armed))
        out.append(_metric("exit_breakeven_violation", breakeven_violation))
        return out

    # ---------- 矛盾 / 交叉验证语义 ----------
    def semantic_metrics(self) -> list[str]:
        path = self.repo / "23-四层闭环自进化交易架构/runtime/execution_decisions.jsonl"
        # 状态指标只反映"当前态"：决策超过时效窗口即视为陈旧，
        # 不参与 contradiction/cv 状态统计（审计记录本身仍保留）。
        # 否则已停止决策的 symbol 会把 both_none/空 cross_validation 永久留在指标里，
        # 导致 CrossValidationDegraded / CrossValidationMissing 永不恢复。
        window = float(self.signals.get("state_window_seconds", 43200))
        cutoff = _now() - window
        latest: dict[str, dict] = {}
        for rec in _tail_jsonl(path, limit=2000):
            sig = _signal_of(rec)
            ts = _iso_to_ts(str(sig.get("ts") or rec.get("ts") or ""))
            if not ts or ts < cutoff:
                continue
            if isinstance(sig.get("payload"), dict):
                latest[str(sig.get("symbol") or rec.get("symbol") or "?")] = sig
        out: list[str] = []
        total = len(latest)
        pc_ok = cv_ok = degraded = 0
        for sym, sig in latest.items():
            payload = sig["payload"]
            pc = payload.get("primary_contradiction") or {}
            pc_present = bool(pc) and str(pc.get("dimension") or "unknown") != "unknown"
            cv = payload.get("cross_validation") or {}
            cv_present = bool(cv)
            pc_ok += int(pc_present)
            cv_ok += int(cv_present)
            out.append(_metric("contradiction_present", int(pc_present), symbol=sym))
            if pc_present:
                out.append(
                    _metric(
                        "contradiction_strength",
                        float(pc.get("strength") or 0.0),
                        symbol=sym,
                        dimension=str(pc.get("dimension") or "unknown"),
                        direction=str(pc.get("direction") or "unknown"),
                    )
                )
            out.append(_metric("cv_present", int(cv_present), symbol=sym))
            if cv_present:
                _mode = str(cv.get("degraded_mode") or "")
                if _mode:
                    degraded += 1
                    out.append(_metric("cv_degraded_mode", 1, symbol=sym, mode=_mode))
                out.append(
                    _metric("cv_shift_signal", int(bool(cv.get("shift_signal"))), symbol=sym)
                )
                out.append(
                    _metric(
                        "cv_confidence_mult",
                        float(cv.get("confidence_mult") or 1.0),
                        symbol=sym,
                    )
                )
                out.append(
                    _metric(
                        "cv_divergence_count",
                        int(cv.get("divergence_count") or 0),
                        symbol=sym,
                    )
                )
        if total:
            out.append(_metric("contradiction_present_ratio", round(pc_ok / total, 4)))
            out.append(_metric("cv_present_ratio", round(cv_ok / total, 4)))
            out.append(_metric("cv_degraded", degraded))
        return out

    # ---------- 产物 / 单元 ----------
    def _chain_event_age(self, pattern: str, node: str) -> float | None:
        """按 chain_events 中指定 node 的最新 ts 计算新鲜度（判"决策沉默"而非"未下单"）。"""
        for path in sorted(self.repo.glob(pattern))[-2:][::-1]:
            ts = _last_node_ts(path, node)
            if ts:
                return max(0.0, _now() - ts)
        return None

    def artifact_metrics(self) -> list[str]:
        out = []
        for item in self.config.get("artifacts", []):
            name = item.get("name", item["path"])
            ttl = float(item.get("ttl_seconds", 0))
            labels = {"artifact": name}
            if item.get("severity"):
                labels["severity"] = str(item["severity"])
            node = item.get("chain_event_node")
            if node:
                age = self._chain_event_age(str(item["path"]), str(node))
                out.append(_metric("artifact_present", 0 if age is None else 1, **labels))
                out.append(
                    _metric("artifact_age_seconds", 0 if age is None else round(age, 1), **labels)
                )
                out.append(_metric("artifact_ttl_seconds", ttl, **labels))
                continue
            path = self.repo / item["path"]
            if item.get("reference_only"):
                # reference_only=true：事件型留痕（如 event_gate_closes 仅平仓时写），
                # 空闲间隔无上界 → 新鲜度不可判定，只保留 present 供前端/复盘引用
                out.append(_metric("artifact_present", 1, **labels))
                out.append(_metric("artifact_age_seconds", 0, **labels))
                out.append(_metric("artifact_ttl_seconds", 0, **labels))
                continue
            if not path.exists():
                # missing_ok=true：业务允许产物不存在（如 event_gate_closes，仅平仓时写；
                # 24h 无平仓→present=0 是正常态）→ 强制 present=1 避免 ArtifactMissing 误报
                if item.get("missing_ok"):
                    out.append(_metric("artifact_present", 1, **labels))
                    out.append(_metric("artifact_age_seconds", 0, **labels))
                    out.append(_metric("artifact_ttl_seconds", ttl, **labels))
                else:
                    out.append(_metric("artifact_present", 0, **labels))
                    out.append(_metric("artifact_age_seconds", 0, **labels))
                    out.append(_metric("artifact_ttl_seconds", ttl, **labels))
                continue
            field = item.get("timestamp_field")
            age = _now() - path.stat().st_mtime
            if field:
                ts = _last_field_ts(path, str(field))
                if ts:
                    age = max(0.0, _now() - ts)
            out.append(_metric("artifact_present", 1, **labels))
            out.append(_metric("artifact_age_seconds", round(age, 1), **labels))
            out.append(_metric("artifact_ttl_seconds", ttl, **labels))
        return out

    # ---------- 新闻链路（18 事件流 → 39 语义蒸馏 → 前端新闻 tab） ----------
    def news_metrics(self) -> list[str]:
        """39 hot_news.json 产出量。

        新鲜度由 artifacts.hot_news_39 通用 ArtifactStale 覆盖；此处补它抓不到的
        「有产物但空榜」（语义流无 24h 事件 / 打分链路异常）与规模骤降。
        """
        item = next(
            (a for a in self.config.get("artifacts", []) if a.get("name") == "hot_news_39"),
            {},
        )
        path = self.repo / str(item.get("path", "39-金融语义蒸馏系统/hot_news.json"))
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return [
                _metric("news_hot_top_count", 0),
                _metric("news_hot_high_impact", 0),
                _metric("news_hot_total_events", 0),
            ]
        top = payload.get("top") if isinstance(payload.get("top"), list) else []
        stats = payload.get("stats") if isinstance(payload.get("stats"), dict) else {}
        return [
            _metric("news_hot_top_count", len(top)),
            _metric("news_hot_high_impact", int(stats.get("high_impact") or 0)),
            _metric("news_hot_total_events", int(stats.get("total") or 0)),
        ]

    # ---------- 关键常驻单元存活 ----------
    def unit_metrics(self) -> list[str]:
        out: list[str] = []
        for item in self.config.get("units", []) or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            labels = {"unit": str(item["name"])}
            if item.get("severity"):
                labels["severity"] = str(item["severity"])
            out.append(
                _metric("unit_active", 1 if self._active(str(item["name"])) else 0, **labels)
            )
        return out

    def cell_metrics(self) -> list[str]:
        out = []
        for cell in self.domains.get("cells", []):
            score = MATURITY.get(str(cell.get("maturity", "M0")), 0)
            out.append(
                _metric(
                    "cell_health", score, cell=str(cell.get("id")), chain=str(cell.get("chain"))
                )
            )
        return out

    # ---------- 推进工作量（交付 / 漂移 / 知识回灌） ----------
    def workstream_metrics(self) -> list[str]:
        """只读落盘产物，不跑子进程、不写业务文件。

        交付：L2 RepairLedger（56 IF-5）状态分布与结算率
        漂移：DEBT_INDEX 更新滞后天数
        知识回灌：最新 wiki lint 报告 + 认知记忆质量分布
        """
        ws = self.workstream
        labels = {"chain": "cross", "layer": "L1", "cell": "cross.governance"}
        out: list[str] = []

        ledger = self.repo / ws.get("repair_ledger", "34-前端应用训练系统/l2_repair_ledger.jsonl")
        out.append(
            _metric(
                "workstream_ledger_present",
                1.0 if ledger.exists() else 0.0,
                kind="repair",
                **labels,
            )
        )
        states: dict[str, int] = {}
        for rec in _tail_jsonl(ledger, 5000):
            state = str(rec.get("state") or "unknown")
            states[state] = states.get(state, 0) + 1
        for state in sorted(states):
            out.append(
                _metric(
                    "workstream_ledger_state_total",
                    states[state],
                    kind="repair",
                    state=state,
                    **labels,
                )
            )
        settled, abandoned = states.get("settled", 0), states.get("abandoned", 0)
        denom = settled + abandoned
        out.append(
            _metric(
                "workstream_repair_settle_ratio",
                round(settled / denom, 4) if denom else 0,
                kind="repair",
                **labels,
            )
        )

        debt = self.repo / ws.get("debt_index", "DEBT_INDEX.md")
        lag_days = 0.0
        if debt.exists():
            try:
                head = debt.read_text(encoding="utf-8", errors="ignore")[:4096]
            except OSError:
                head = ""
            match = re.search(r"更新日期\*{0,2}\s*[:：]\s*(\d{4}-\d{2}-\d{2})", head)
            if match:
                stamp = _iso_to_ts(match.group(1))
                if stamp:
                    lag_days = max(0.0, (_now() - stamp) / 86400)
        out.append(
            _metric("workstream_debt_index_lag_days", round(lag_days, 1), kind="debt", **labels)
        )

        lint_dir = self.repo / ws.get("wiki_lint_dir", "2-KNOWLEDGE/wiki/lint-reports")
        reports = sorted(lint_dir.glob("*.json")) if lint_dir.exists() else []
        report = _read_json(reports[-1]) if reports else {}
        out.append(_metric("workstream_wiki_report_present", 1.0 if reports else 0.0, **labels))
        for name, key in (
            ("workstream_wiki_pages_total", "total_pages"),
            ("workstream_wiki_health_score", "health_score"),
            ("workstream_wiki_orphan_total", "orphan_count"),
            ("workstream_wiki_stale_total", "stale_count"),
            ("workstream_wiki_broken_link_total", "broken_link_count"),
        ):
            out.append(_metric(name, float(report.get(key, 0) or 0), **labels))

        db = self.repo / ws.get("cognitive_db", "4-MEMORY/data/cognitive_memory.db")
        out.append(
            _metric("workstream_cognitive_db_present", 1.0 if db.exists() else 0.0, **labels)
        )
        if db.exists():
            try:
                conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
                try:
                    total = conn.execute("select count(*) from memories").fetchone()[0]
                    quality = conn.execute(
                        "select quality_level, count(*) from memories group by 1"
                    ).fetchall()
                finally:
                    conn.close()
            except sqlite3.Error:
                out.append(_metric("workstream_cognitive_db_error", 1, **labels))
            else:
                out.append(_metric("workstream_cognitive_memory_total", float(total), **labels))
                for level, count in quality:
                    out.append(
                        _metric(
                            "workstream_cognitive_quality_total",
                            float(count),
                            quality=str(level or "unknown"),
                            **labels,
                        )
                    )
        return out

    # ---------- 信号口径校准（F1–F4，2026-11-18） ----------
    def signal_calibration_metrics(self) -> list[str]:
        """d_star wait 口径 / ri / ESS 方向 / 放量门槛 / reflection 样本 的 1h 健康度。"""
        runtime = self.repo / "23-四层闭环自进化交易架构/runtime"
        cutoff_1h = _now() - 3600
        cutoff_24h = _now() - 86400
        rows: list[dict] = []
        for path in sorted(runtime.glob("chain_events-*.jsonl"))[-2:]:
            rows.extend(_iter_jsonl_since(path, cutoff_24h, ("N2", "N4", "N9")))

        mode = ""
        cal_wait = cal_trade = flip = 0
        # F10 auto 模式可观测（2026-12-02 新增）
        mode_effective = ""
        auto_legacy = auto_cal = switch_events = 0
        _prev_eff: dict[str, str] = {}  # symbol → 上一条 effective_mode，用于检测切换
        latest_r_smooth: dict[str, float] = {}
        latest_threshold: float | None = None
        ri_neutral = ess_empty = refl_ok = 0
        refl_max = 0.0
        # P1-A 观察期护栏：ripple source 解锁率 / tier 分布 / 方向错配折扣
        ripple_evt = ripple_src = ripple_dm = 0
        # 去重口径（2026-12-30）：同标的 1h 内多轮评估只算一次，避免单币持续放量顶穿占比
        ripple_sym_state: dict[str, bool] = {}
        ripple_tiers: dict[str, int] = {"none": 0, "probe": 0, "standard": 0, "trend": 0}
        latest_ri: dict[str, float] = {}
        latest_thr: dict[str, float] = {}
        latest_refl: dict[str, float] = {}
        refl_series: dict[str, set[float]] = {}
        latest_sent: dict[str, float] = {}
        latest_spread: dict[str, float] = {}
        latest_liq: dict[str, float] = {}
        n2_rows: list[tuple[str, float, float, str, dict]] = []

        for rec in rows:
            ts = _iso_to_ts(str(rec.get("ts") or ""))
            if not ts or ts < cutoff_24h:
                continue
            stage = str(rec.get("stage") or "")
            data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
            sym = str(rec.get("symbol") or "?").split("-")[0] or "?"
            if stage == "N2":
                # 反射性可观测：24h 窗口（用于恒定检测），口径隔离延后到循环后处理
                try:
                    refl = float(data["R_reflexivity"])
                except (KeyError, TypeError, ValueError):
                    continue
                r_inputs = data.get("r_inputs")
                r_inputs = r_inputs if isinstance(r_inputs, dict) else {}
                comp = r_inputs.get("refl_components")
                comp = comp if isinstance(comp, dict) else {}
                n2_rows.append(
                    (
                        sym,
                        ts,
                        refl,
                        str(comp.get("formula") or "legacy"),
                        {
                            "sent": r_inputs.get("news_sentiment_score"),
                            "spread": r_inputs.get("bid_ask_spread_bps"),
                            "liq": comp.get("liq_term"),
                        },
                    )
                )
                continue
            if ts < cutoff_1h:
                continue
            if stage == "N4":
                shadow = data.get("d_star_shadow")
                if isinstance(shadow, dict) and shadow:
                    mode = str(shadow.get("wait_mode") or mode)
                    mode_effective = str(shadow.get("wait_mode_effective") or mode_effective)
                    if str(shadow.get("d_star_calibrated")) == "WAIT":
                        cal_wait += 1
                    else:
                        cal_trade += 1
                    if str(shadow.get("d_star_calibrated")) != str(data.get("d_star_original")):
                        flip += 1
                    # F10 auto 切换计数
                    if mode == "auto" or shadow.get("wait_mode_effective"):
                        eff = str(shadow.get("wait_mode_effective") or "")
                        if eff == "legacy":
                            auto_legacy += 1
                        elif eff == "calibrated":
                            auto_cal += 1
                        # 切换检测：同一 symbol 的 effective_mode 变化 → 一次切换
                        if eff and sym in _prev_eff and _prev_eff[sym] != eff:
                            switch_events += 1
                        if eff:
                            _prev_eff[sym] = eff
                    # R_smooth + threshold
                    try:
                        if shadow.get("R_smooth") is not None:
                            latest_r_smooth[sym] = float(shadow["R_smooth"])
                        if shadow.get("smooth_threshold") is not None:
                            latest_threshold = float(shadow["smooth_threshold"])
                    except (TypeError, ValueError):
                        pass
            elif stage == "N9":
                try:
                    if data.get("ri") is not None:
                        ri = float(data["ri"])
                        latest_ri[sym] = ri
                        if abs(ri - 0.5) < 1e-9:
                            ri_neutral += 1
                    if data.get("vol_threshold") is not None:
                        latest_thr[sym] = float(data["vol_threshold"])
                    if data.get("reflection_ri") is not None:
                        refl_max = max(refl_max, float(data["reflection_ri"]))
                except (TypeError, ValueError):
                    continue
                if not str(data.get("ess_top_direction") or "").strip():
                    ess_empty += 1
                if data.get("reflection_eligible"):
                    refl_ok += 1
                # P1-A 观察期护栏（只读旁路，FAIL-OPEN）
                ripple_evt += 1
                _is_src = bool(data.get("ripple_is_source"))
                if _is_src:
                    ripple_src += 1
                ripple_sym_state[sym] = ripple_sym_state.get(sym, False) or _is_src
                if data.get("dir_mismatch_penalty"):
                    ripple_dm += 1
                _tier = str(data.get("tier") or "")
                if _tier in ripple_tiers:
                    ripple_tiers[_tier] += 1

        # 口径隔离：只保留与最新样本同公式的 N2 记录
        #   1) 切换前 legacy 样本污染 distinct，会掩盖当前公式的真实恒定（假阴性）
        #   2) 已停更 symbol 的窗口内只剩少量旧样本 → distinct 恒 1（假阳性）
        active_formula = max(n2_rows, key=lambda r: r[1])[3] if n2_rows else ""
        fresh_after = _now() - _REFLEXIVITY_FRESH_SECONDS
        by_symbol: dict[str, list[tuple[float, float, dict]]] = {}
        for sym, ts, refl, formula, extra in n2_rows:
            if formula != active_formula:
                continue
            by_symbol.setdefault(sym, []).append((ts, refl, extra))
        for sym, items in by_symbol.items():
            latest_ts, latest_val, latest_extra = max(items, key=lambda it: it[0])
            if latest_ts < fresh_after:  # 停更 symbol：不导出当前值与恒定序列
                continue
            latest_refl[sym] = latest_val
            refl_series[sym] = {round(val, 6) for _, val, _ in items}
            for key, bucket in (
                ("sent", latest_sent),
                ("spread", latest_spread),
                ("liq", latest_liq),
            ):
                val = latest_extra[key]
                if isinstance(val, (int, float)):
                    bucket[sym] = float(val)

        out = [
            _metric("dstar_calibrated_enabled", 1 if mode == "calibrated" else 0),
            _metric("dstar_wait_mode", 1, mode=mode or "unknown"),
            _metric("dstar_calibrated_wait_1h", cal_wait),
            _metric("dstar_calibrated_trade_1h", cal_trade),
            _metric("dstar_calibrated_flip_1h", flip),
            _metric("ri_neutral_1h", ri_neutral),
            _metric("ess_direction_empty_1h", ess_empty),
            _metric("reflection_eligible_1h", refl_ok),
            _metric("reflection_ri_max", round(refl_max, 4)),
            _metric("ripple_events_1h", ripple_evt),
            _metric("ripple_source_1h", ripple_src),
            _metric(
                "ripple_source_ratio_1h",
                round(ripple_src / ripple_evt, 4) if ripple_evt else 0.0,
            ),
            _metric("ripple_dir_mismatch_1h", ripple_dm),
        ]
        # 去重口径（主告警依据）：按 symbol 统计，剔掉同标的重复评估的行权重
        _src_syms = sum(1 for _v in ripple_sym_state.values() if _v)
        out.append(_metric("ripple_symbols_1h", len(ripple_sym_state)))
        out.append(_metric("ripple_source_symbols_1h", _src_syms))
        out.append(
            _metric(
                "ripple_source_symbol_ratio_1h",
                round(_src_syms / len(ripple_sym_state), 4) if ripple_sym_state else 0.0,
            )
        )
        for _tier, _cnt in ripple_tiers.items():
            out.append(_metric("ripple_tier_1h", _cnt, tier=_tier))
        # F10 auto 模式可观测（2026-12-02 新增）
        if mode_effective:
            out.append(_metric("dstar_wait_mode_effective", 1, mode=mode_effective))
        if mode == "auto":
            out.append(_metric("dstar_auto_legacy_1h", auto_legacy))
            out.append(_metric("dstar_auto_calibrated_1h", auto_cal))
            out.append(_metric("dstar_auto_switch_events_1h", switch_events))
        if latest_threshold is not None:
            out.append(_metric("dstar_smooth_threshold", round(latest_threshold, 4)))
        for sym, v in sorted(latest_r_smooth.items()):
            out.append(_metric("r_smooth", round(v, 4), symbol=sym))
        for sym, v in sorted(latest_ri.items()):
            out.append(_metric("ri_value", round(v, 4), symbol=sym))
        for sym, v in sorted(latest_thr.items()):
            out.append(_metric("ripple_vol_threshold", round(v, 4), symbol=sym))
        # 反射性维度健康度（R_reflexivity 恒定 = 40/30/30 分项失效）
        for sym, v in sorted(latest_refl.items()):
            out.append(_metric("r_reflexivity", round(v, 4), symbol=sym))
            out.append(
                _metric("r_reflexivity_distinct_24h", len(refl_series.get(sym, ())), symbol=sym)
            )
        for sym, v in sorted(latest_sent.items()):
            out.append(_metric("r_refl_sentiment_score", round(v, 4), symbol=sym))
        for sym, v in sorted(latest_spread.items()):
            out.append(_metric("r_refl_spread_bps", round(v, 4), symbol=sym))
        for sym, v in sorted(latest_liq.items()):
            out.append(_metric("r_refl_liq_term", round(v, 4), symbol=sym))
        return out

    # ---------- 主神经网络链（TD §14，M0–M14） ----------
    def main_nn_metrics(self) -> list[str]:
        """48→40→43→42→50→22 主神经网络链的语义快照与链路指标（只读旁路）。"""
        cfg = self.signals.get("main_nn", {}) or {}
        ex = (self.config.get("execution", {}) or {}).get("main_nn", {}) or {}
        src = str(cfg.get("source", "main-nn"))
        out: list[str] = [_metric("main_nn_export_timestamp_seconds", _now())]

        # M1/M2 周期判定（40）
        cs = _read_json(self.repo / "40-周期神经网络系统/cycle_state.json")
        out.append(_metric("main_nn_cycle_present", 1 if cs else 0))
        stale = 1
        if cs:
            rc = cs.get("real_cycle") if isinstance(cs.get("real_cycle"), dict) else {}
            level = str(rc.get("confidence") or "unknown")
            out.append(
                _metric(
                    "main_nn_cycle_confidence",
                    {"high": 2.0, "medium": 1.0, "low": 0.0}.get(level, -1.0),
                    level=level,
                )
            )
            out.append(_metric("main_nn_cycle_state", 1, state=str(rc.get("state") or "unknown")))
            stale_after = float(cfg.get("cycle_stale_seconds", 93600))
            stamp = _iso_to_ts(str(cs.get("generated_at") or "")) if cs.get("generated_at") else 0.0
            age = max(0.0, _now() - stamp) if stamp else stale_after + 1
            stale = 1 if age > stale_after else 0
        out.append(_metric("main_nn_cycle_stale", stale))

        # M3/M4 战略承接与发布（43）
        sig = _read_json(self.repo / "43-战略承接推演层/runtime/strategic_extension_signal.json")
        out.append(_metric("main_nn_strategic_present", 1 if sig else 0))
        if sig:
            payload = sig.get("payload") if isinstance(sig.get("payload"), dict) else {}
            shadow = 1 if sig.get("shadow") else 0
            bridge = 1 if payload.get("bridge_switch") else 0
            out.append(_metric("main_nn_strategic_shadow", shadow))
            out.append(_metric("main_nn_strategic_bridge", bridge))
            per = (
                payload.get("per_asset_class")
                if isinstance(payload.get("per_asset_class"), dict)
                else {}
            )
            totals = []
            for cls, item in sorted(per.items()):
                if not isinstance(item, dict):
                    continue
                total = int(item.get("total") or 0)
                totals.append(total)
                out.append(_metric("main_nn_strategic_total", total, asset_class=str(cls)))
                out.append(
                    _metric(
                        "main_nn_strategic_war_state",
                        1,
                        asset_class=str(cls),
                        state=str(item.get("war_state") or "unknown"),
                    )
                )
            # 三条件同时满足（bridge 开 + 40 产物新鲜 + shadow 未解除）才具备告警资格；
            # 单独 strategic_total==51 不是异常，规则侧只看本指标。
            flat = bool(totals) and all(t == 51 for t in totals)
            out.append(
                _metric(
                    "main_nn_strategic_fallback_dominant",
                    1 if (flat and bridge and not stale and shadow == 1) else 0,
                )
            )

        # M4b 43 逐币发布（JSONL 是 42 实际消费源，优先于旧单文件）
        per_path = self.repo / "43-战略承接推演层/runtime/strategic_extension_signals.jsonl"
        per_rows = _tail_jsonl(per_path, limit=2000) if per_path.exists() else []
        out.append(_metric("main_nn_strategic_per_token_present", 1 if per_rows else 0))
        if per_rows:
            symbols: set[str] = set()
            default_ratios: list[float] = []
            for rec in per_rows:
                sym = str(rec.get("symbol") or "").split("/")[0].upper()
                if sym:
                    symbols.add(sym)
                payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                try:
                    default_ratios.append(float(payload.get("default_ratio")))
                except (TypeError, ValueError):
                    continue
            pool = int(cfg.get("strategic_pool_size") or 24)
            max_default = max(default_ratios) if default_ratios else 0.0
            max_allowed = float(cfg.get("strategic_max_default_ratio", 0.4))
            out.append(_metric("main_nn_strategic_per_token_symbols", len(symbols)))
            out.append(
                _metric(
                    "main_nn_strategic_publish_rate",
                    round(len(symbols) / pool, 4) if pool else 0.0,
                )
            )
            out.append(_metric("main_nn_strategic_max_default_ratio", round(max_default, 4)))
            out.append(
                _metric(
                    "main_nn_strategic_default_ratio_ok",
                    1 if max_default <= max_allowed else 0,
                )
            )

        # M5 总线归一化（42）
        bus = _read_json(self.repo / "42-神经网络交易协调层/runtime/bus_state.json")
        out.append(_metric("main_nn_bus_present", 1 if bus else 0))
        if bus:
            sources = bus.get("sources") if isinstance(bus.get("sources"), list) else []
            sig_n = int(bus.get("signal_count") or 0)
            rej_n = int(bus.get("rejected_count") or 0)
            denom = sig_n + rej_n
            out.append(_metric("main_nn_bus_sources_ok", len(sources)))
            out.append(_metric("main_nn_bus_signal_count", sig_n))
            out.append(
                _metric("main_nn_bus_reject_ratio", round(rej_n / denom, 4) if denom else 0.0)
            )
            # 分源数量：43/BCRM2.0/BDSM 是否真的进入总线（旧别名归一）
            source_counts: dict[str, int] = {}
            for signal in bus.get("signals") or []:
                if not isinstance(signal, dict) or not signal.get("source"):
                    continue
                src = str(signal["source"])
                if src in ("43-strategic", "strategic_extension"):
                    src = "43-strategic"
                elif src == "bdsm":
                    src = "11-bdsm"
                source_counts[src] = source_counts.get(src, 0) + 1
            for src in ("43-strategic", "11-bcrm-tactical", "11-bdsm", "40-cycle"):
                out.append(
                    _metric(
                        "main_nn_bus_source_signal_count",
                        source_counts.get(src, 0),
                        source=src,
                    )
                )
            out.extend(self._bus_link_metrics(bus, sources, sig_n))

        # M6 输入：40 宏观约束产物（50 constraint_loader 的只读输入）
        macro = _read_json(self.repo / "40-周期神经网络系统/macro_constraint.json")
        out.append(_metric("main_nn_macro_constraint_present", 1 if macro else 0))
        if macro:
            ts = _iso_to_ts(str(macro.get("generated_at") or ""))
            age = max(0.0, _now() - ts) if ts else 0.0
            out.append(_metric("main_nn_macro_constraint_age_seconds", round(age, 1)))
            out.append(
                _metric(
                    "main_nn_macro_constraint_stale",
                    1 if age > float(cfg.get("cycle_stale_seconds", 93600)) else 0,
                )
            )

        # M5b 矛盾影子统计（50 shadow，默认关闭）：无产物时不导出任何指标，
        # 保证无数据不告警。全池 R0 指标与实际层内决策指标分开导出。
        shadow_stats = _read_json(
            self.repo / "50-NN主矛盾评估器/runtime/shadow/contradiction_stats.json"
        )
        if shadow_stats:
            try:
                out.append(
                    _metric(
                        "main_nn_shadow_washout_coverage",
                        round(float(shadow_stats.get("washout_coverage")), 4),
                    )
                )
            except (TypeError, ValueError):
                pass
            count_fields = (
                ("washout_insufficient_ohlcv", "washout_insufficient_ohlcv"),
                ("washout_errors", "washout_errors"),
                ("washout_pool_symbols", "washout_pool_symbols"),
                ("washout_pool_labeled", "washout_pool_labeled"),
                ("washout_pool_covered", "washout_pool_covered"),
                ("washout_pool_unknown", "washout_pool_unknown"),
                ("washout_pool_unavailable", "washout_pool_unavailable"),
                ("washout_decision_symbols", "washout_decision_symbols"),
                ("washout_decision_labeled", "washout_decision_labeled"),
                ("washout_decision_covered", "washout_decision_covered"),
                ("washout_decision_unknown", "washout_decision_unknown"),
                ("washout_decision_unavailable", "washout_decision_unavailable"),
                ("washout_decision_errors", "washout_decision_errors"),
                ("washout_decision_absent", "washout_decision_absent"),
                (
                    "washout_decision_insufficient_ohlcv",
                    "washout_decision_insufficient_ohlcv",
                ),
            )
            for json_key, metric_suffix in count_fields:
                if json_key == "washout_insufficient_ohlcv" or json_key in shadow_stats:
                    try:
                        value = int(shadow_stats.get(json_key) or 0)
                    except (TypeError, ValueError):
                        continue
                    out.append(_metric(f"main_nn_shadow_{metric_suffix}", value))
            for json_key in (
                "washout_decision_coverage",
                "washout_decision_data_coverage",
                "washout_decision_unavailable_ratio",
            ):
                if json_key not in shadow_stats:
                    continue
                try:
                    value = round(float(shadow_stats[json_key]), 4)
                except (TypeError, ValueError):
                    continue
                out.append(_metric(f"main_nn_shadow_{json_key}", value))
            stats_failed = str(shadow_stats.get("status") or "").lower() in {
                "degraded",
                "error",
            } or bool(shadow_stats.get("error"))
            out.append(_metric("main_nn_shadow_stats_error", 1 if stats_failed else 0))

        # M11 决策（50 decisions.jsonl）
        dec_path = self.repo / str(ex.get("decisions", "50-NN主矛盾评估器/runtime/decisions.jsonl"))
        window = float(cfg.get("state_window_seconds", 86400))
        cutoff = _now() - window
        latest: dict[str, dict] = {}
        modes: dict[str, int] = {}
        live_ids: set[str] = set()
        if dec_path.exists():
            for rec in _tail_jsonl(dec_path, limit=2000):
                ts = _iso_to_ts(str(rec.get("ts") or ""))
                if ts and ts < cutoff:
                    continue
                latest[str(rec.get("symbol") or rec.get("inst_id") or "?")] = rec
                payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                mode = str(rec.get("mode") or payload.get("mode") or "unknown")
                modes[mode] = modes.get(mode, 0) + 1
                if mode == "live" and rec.get("decision_id"):
                    live_ids.add(str(rec["decision_id"]))
            out.append(
                _metric(
                    "main_nn_decisions_age_seconds",
                    round(max(0.0, _now() - dec_path.stat().st_mtime), 1),
                )
            )
        out.append(_metric("main_nn_decision_samples", len(latest)))
        for sym, rec in sorted(latest.items()):
            try:
                conf = float(rec.get("confidence"))
            except (TypeError, ValueError):
                continue
            out.append(_metric("main_nn_decision_confidence", round(conf, 4), symbol=sym))
        for mode, n in sorted(modes.items()):
            out.append(_metric("main_nn_decision_mode_total", n, mode=mode))

        # M7–M10 语义快照（聚合，低基数）：全部取自 decisions payload，不新增推断
        if latest:
            path_counts: list[int] = []
            neutral = total_paths = conflicted = fallback = locked = frozen = 0
            source_sets: list[set[str]] = []
            with_43 = collision_events = 0
            max_weights: dict[str, float] = {}
            for rec in latest.values():
                payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                w4 = payload.get("w4") if isinstance(payload.get("w4"), dict) else {}
                dom = payload.get("dominance") if isinstance(payload.get("dominance"), dict) else {}
                flap = (
                    payload.get("trigger_flap")
                    if isinstance(payload.get("trigger_flap"), dict)
                    else {}
                )
                paths = payload.get("paths") if isinstance(payload.get("paths"), list) else []
                path_counts.append(int(payload.get("path_count") or 0))
                conflicted += 1 if w4.get("conflict_flag") else 0
                fallback += 1 if dom.get("overall_fallback_argmax") else 0
                locked += 1 if flap.get("locked") else 0
                frozen += 1 if payload.get("constraint_freeze") else 0
                srcs: set[str] = set()
                for p in paths:
                    if not isinstance(p, dict):
                        continue
                    total_paths += 1
                    try:
                        if float(p.get("confidence") or 0) < 0.1:
                            neutral += 1
                    except (TypeError, ValueError):
                        neutral += 1
                    src = str(p.get("source") or "")
                    if src:
                        srcs.add(src)
                    try:
                        weight = float(p.get("weight"))
                    except (TypeError, ValueError):
                        continue
                    if src:
                        max_weights[src] = max(max_weights.get(src, 0.0), weight)
                source_sets.append(srcs)
                if srcs & {"43-strategic", "strategic_extension"}:
                    with_43 += 1
                for event in payload.get("coordination_events") or []:
                    if isinstance(event, dict) and event.get("type") == "collision":
                        collision_events += 1
            out.append(_metric("main_nn_path_count", max(path_counts or [0])))
            out.append(_metric("main_nn_contradiction_present", 1 if conflicted else 0))
            out.append(
                _metric("main_nn_dominance_fallback_ratio", round(fallback / len(latest), 4))
            )
            out.append(_metric("main_nn_trigger_flap_locked_ratio", round(locked / len(latest), 4)))
            out.append(_metric("main_nn_constraint_freeze_ratio", round(frozen / len(latest), 4)))
            out.append(
                _metric(
                    "main_nn_dimension_neutral_ratio",
                    round(neutral / total_paths, 4) if total_paths else 0.0,
                )
            )
            out.append(
                _metric(
                    "main_nn_evidence_sources_ok",
                    max((len(s) for s in source_sets), default=0),
                )
            )
            out.append(
                _metric(
                    "main_nn_decision_43_coverage_ratio",
                    round(with_43 / len(latest), 4),
                )
            )
            out.append(_metric("main_nn_decision_collision_count", collision_events))
            for src in ("43-strategic", "11-bcrm-tactical", "11-bdsm"):
                out.append(
                    _metric(
                        "main_nn_decision_source_weight",
                        round(max_weights.get(src, 0.0), 4),
                        source=src,
                    )
                )

        # M12 live 出箱（50 outbox.jsonl）
        ob_path = self.repo / str(ex.get("outbox", "50-NN主矛盾评估器/runtime/live/outbox.jsonl"))
        ob_rows: list[dict] = []
        if ob_path.exists():
            ob_age = max(0.0, _now() - ob_path.stat().st_mtime)
            out.append(_metric("main_nn_outbox_age_seconds", round(ob_age, 1)))
            out.append(
                _metric(
                    "main_nn_outbox_stale",
                    1 if ob_age > float(cfg.get("outbox_stale_seconds", 900)) else 0,
                )
            )
            # outbox 只保留最近 500 条；join/契约校验需覆盖整个窗口，不能只取尾部 200
            ob_rows = _tail_jsonl(ob_path, limit=5000)
        # 单出口契约：live 决策必须是 execution=live:50-bypass 且带 mandate_id
        if ob_rows:
            bad = 0
            for d in ob_rows:
                mode = str(d.get("mode") or "")
                execution = d.get("execution") if isinstance(d.get("execution"), dict) else {}
                outcome = str(execution.get("outcome") or "")
                if mode == "live" and (outcome != "live:50-bypass" or not d.get("mandate_id")):
                    bad += 1
                # 成交可回溯的 live 决策全集 = decisions.jsonl(live) ∪ outbox(live)
                # ∪ x1 processed（执行器台账，保留全部 decision_id 与下单属性，
                # 用于覆盖 outbox 500 行滚动淘汰后的存量成交）
                if mode == "live" and d.get("decision_id"):
                    live_ids.add(str(d["decision_id"]))
            out.append(_metric("main_nn_execution_rights_ok", 0 if bad else 1))

        processed_state = _read_json(
            self.repo / str(ex.get("x1_state", "22-执行引擎中心/runtime/x1_live_processed.json"))
        )
        processed = (
            processed_state.get("processed")
            if isinstance(processed_state.get("processed"), dict)
            else {}
        )
        for did in processed:
            live_ids.add(str(did))

        # M6/M11 约束降级（42 统一降级审计流，layer=50/source=constraint_loader）
        # direction_leak_check 是加载器的设计动作（主动剥离方向字段），不是降级，排除
        benign = {"direction_leak_check"}
        dg_path = self.repo / "42-神经网络交易协调层/runtime/degraded_events.jsonl"
        if dg_path.exists():
            degraded_n = sum(
                1
                for rec in _iter_jsonl_since(dg_path, _now() - 3600)
                if str(rec.get("layer")) == "50"
                and str(rec.get("source")) == "constraint_loader"
                and str(rec.get("reason") or "") not in benign
            )
            out.append(_metric("main_nn_constraint_degraded_1h", degraded_n))

        # M13 执行复核（22 x1_live_processed.json 幂等状态；已在上方读取）
        reasons: dict[str, int] = {}
        for item in processed.values():
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "unknown")
            reason = str(item.get("reason") or "")
            key = status if not reason else f"{status}:{reason}"
            reasons[key] = reasons.get(key, 0) + 1
        for key, n in sorted(reasons.items()):
            out.append(_metric("main_nn_x1_skip_total", n, reason=key))

        # P2 资金安全：决策→成交 join 与下单保护附带率（离线可算，不查交易所）
        # live_ids 来自 decisions.jsonl（v2.31 起 make_decision 落盘即带 decision_id）
        fills_path = self.repo / str(ex.get("fills", "22-执行引擎中心/audit/x1_live_fills.jsonl"))
        filled_ids: set[str] = set()
        placed = attached = 0
        if fills_path.exists():
            for rec in _iter_jsonl_since(fills_path, _now() - 86400):
                if not rec.get("order_placed"):
                    continue
                placed += 1
                if rec.get("decision_id"):
                    filled_ids.add(str(rec["decision_id"]))
                request = rec.get("request") if isinstance(rec.get("request"), dict) else {}
                try:
                    if (
                        float(request.get("sl_pct") or 0) > 0
                        and float(request.get("tp_pct") or 0) > 0
                    ):
                        attached += 1
                except (TypeError, ValueError):
                    pass
        # 口径：24h 成交中可按 decision_id 回溯到 50 live outbox 的占比（可回溯率）
        if filled_ids:
            out.append(
                _metric(
                    "main_nn_decision_fill_join_ratio",
                    round(len(filled_ids & live_ids) / len(filled_ids), 4),
                )
            )
        if placed:
            out.append(_metric("main_nn_fill_sltp_attach_ratio", round(attached / placed, 4)))

        # M0–M14 链路事件（仅 source=main-nn）
        cutoff_24h = _now() - 86400
        stage_counts: dict[tuple[str, str], int] = {}
        chains: dict[str, set[str]] = {}
        wait_total = wait_broken = 0
        for rel in (
            "50-NN主矛盾评估器/runtime",
            "22-执行引擎中心/runtime",
            "43-战略承接推演层/runtime",
            "42-神经网络交易协调层/runtime",
            "40-周期神经网络系统/runtime",
        ):
            folder = self.repo / rel
            if not folder.exists():
                continue
            for path in sorted(folder.glob("chain_events-*.jsonl"))[-2:]:
                for rec in _iter_jsonl_since(path, cutoff_24h):
                    if str(rec.get("source") or "") != src:
                        continue
                    stage = str(rec.get("stage") or "?")
                    status = str(rec.get("status") or "?")
                    stage_counts[(stage, status)] = stage_counts.get((stage, status), 0) + 1
                    cid = str(
                        rec.get("chain_id") or rec.get("trace_id") or rec.get("decision_id") or ""
                    )
                    if cid:
                        chains.setdefault(cid, set()).add(stage)
                    if status == "skip":
                        wait_total += 1
                        data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
                        reason = str(
                            rec.get("reason_category") or data.get("reason_category") or ""
                        )
                        if not reason.strip():
                            wait_broken += 1
        # 独立命名：23 的 chain_* series 无 source 标签，复用同名会导致既有规则串台
        for (stage, status), n in sorted(stage_counts.items()):
            out.append(
                _metric("main_nn_chain_stage_total", n, source=src, stage=stage, status=status)
            )
        # 口径：分母只取"已出箱(M12)的 live 决策链"。M6 只是总线读证据，WAIT/未出箱
        # 属主动终止（由 wait_vs_broken 单独度量），计入分母会把正常 WAIT 误判为断链。
        signal_chains = [stages for stages in chains.values() if "M12" in stages]
        if signal_chains:
            complete = sum(1 for stages in signal_chains if {"M12", "M13"} <= stages)
            out.append(
                _metric(
                    "main_nn_chain_completion_ratio",
                    round(complete / len(signal_chains), 4),
                    source=src,
                    segment="M12-M13",
                )
            )
            for required in ("M7", "M11", "M13"):
                missing = sum(1 for stages in signal_chains if required not in stages)
                out.append(
                    _metric(
                        "main_nn_chain_missing_stage_total", missing, source=src, stage=required
                    )
                )
        if wait_total:
            out.append(
                _metric(
                    "main_nn_wait_vs_broken_ratio", round(wait_broken / wait_total, 4), source=src
                )
            )
            out.append(_metric("main_nn_chain_broken_total", wait_broken, source=src))
        return out

    def training_chain_metrics(self) -> list[str]:
        """B 类（结果导向）：训练→推理链路（48→40→50）的开关状态、训练产物量与 overlay 生效审计。

        只读旁路、FAIL-OPEN：任何读取异常不得影响主链与其余指标。覆盖三类静默断链：
        ① 开关翻转不可见（50 overlay / 40 网关 / 快讯先验）；
        ② 训练产物停更不增长（A9 曾 13 天静默断更）；
        ③ overlay 开了但未生效（modulation_rate 恒 0）。
        """
        out: list[str] = []
        repo = self.repo

        # 1) 50 live/shadow overlay 开关与系数（run 级 latest.json 为权威来源）
        for mode, rel in (
            ("live", "50-NN主矛盾评估器/runtime/live/latest.json"),
            ("shadow", "50-NN主矛盾评估器/runtime/shadow/latest.json"),
        ):
            ov = _read_json(repo / rel)
            overlay = ov.get("overlay") if isinstance(ov.get("overlay"), dict) else {}
            out.append(
                _metric(
                    "switch_enabled",
                    1 if overlay.get("enabled") else 0,
                    switch=f"50_overlay_{mode}",
                )
            )
            coef = overlay.get("coef")
            out.append(
                _metric(
                    "50_overlay_coef",
                    float(coef) if isinstance(coef, (int, float)) else 0.0,
                    mode=mode,
                )
            )

        # 2) 40→48 网关开关（ENABLE_40_VIA_48 在消费端落盘）
        cons = _read_json(repo / "40-周期神经网络系统/nn_feedback_consumption.json")
        out.append(
            _metric(
                "switch_enabled",
                1 if cons.get("enable_40_via_48") else 0,
                switch="40_via_48",
            )
        )

        # 3) 40 因子先验文件：样本量 + 18 域 factor_prior 降级标记
        priors = _read_json(repo / "40-周期神经网络系统/factor_contradiction_priors.json")
        fdp = (
            priors.get("factor_direction_priors")
            if isinstance(priors.get("factor_direction_priors"), dict)
            else {}
        )
        out.append(_metric("40_priors_n_samples", float(fdp.get("n_samples") or 0)))
        f18 = (
            priors.get("factor_prior_18") if isinstance(priors.get("factor_prior_18"), dict) else {}
        )
        out.append(_metric("40_priors_18_degraded", 1 if f18.get("degraded") else 0))

        # 4) 18 域 factor_prior（快讯先验载体）：降级 / 因子数 / 快讯开关
        fp18 = _read_json(repo / "18-数据获取中心/backfill/p3c1/factor_prior.json")
        out.append(_metric("factor_prior_18_degraded", 1 if fp18.get("degraded") else 0))
        out.append(_metric("factor_prior_18_n_factors", float(fp18.get("n_factors") or 0)))
        nf = fp18.get("newsflash") if isinstance(fp18.get("newsflash"), dict) else {}
        out.append(_metric("newsflash_prior_enabled", 1 if nf.get("enabled") else 0))

        # 5) 48 训练样本量（p3a/p3b 行数，-1 表示读取失败）
        ts_dir = repo / "48-涌现架构/events/training_samples"
        for src in ("p3a", "p3b"):
            n = -1
            try:
                fpath = ts_dir / f"{src}_samples.jsonl"
                if fpath.exists():
                    with fpath.open("rb") as fh:
                        n = sum(1 for _ in fh)
            except OSError:
                n = -1
            out.append(_metric("training_samples_total", float(n), source=src))

        # 5b) 训练语料源侧供给量（SPEC-WSCN-DEEP-CORPUS C3）：
        #     告警用它区分「源还在产出但样本不增长=链路断更」与「源也停=语料枯竭」。
        odaily_corpus = repo / "18-数据获取中心/backfill/odaily_p0/contents_all.jsonl"
        out.append(
            _metric(
                "training_source_docs_total",
                float(_count_jsonl_rows(odaily_corpus)),
                source="odaily",
            )
        )
        bodies = repo / "18-数据获取中心/data_center/events/bodies.jsonl"
        out.append(
            _metric(
                "training_source_docs_total",
                float(_count_jsonl_rows(bodies, source="wallstreetcn", ttl=300.0)),
                source="wallstreetcn",
            )
        )

        # 6) overlay 生效审计：最新一条 live 决策的 payload.factor_priors_overlay
        decisions = repo / "50-NN主矛盾评估器/runtime/decisions.jsonl"
        audit: dict | None = None
        for rec in reversed(_tail_jsonl(decisions, limit=500)):
            if str(rec.get("mode") or "") != "live":
                continue
            payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
            fpo = payload.get("factor_priors_overlay")
            if isinstance(fpo, dict):
                audit = fpo
                break
        if audit is not None:
            out.append(_metric("50_overlay_audit_enabled", 1 if audit.get("enabled") else 0))
            mr = audit.get("modulation_rate")
            out.append(
                _metric(
                    "50_overlay_modulation_rate",
                    float(mr) if isinstance(mr, (int, float)) else 0.0,
                )
            )
            mp = audit.get("modulated_paths")
            out.append(
                _metric(
                    "50_overlay_modulated_paths",
                    float(mp) if isinstance(mp, (int, float)) else 0.0,
                )
            )
            tp = audit.get("total_paths")
            out.append(
                _metric(
                    "50_overlay_total_paths",
                    float(tp) if isinstance(tp, (int, float)) else 0.0,
                )
            )
            out.append(
                _metric(
                    "50_overlay_unmapped_factor_count",
                    float(audit.get("unmapped_factor_count") or 0),
                )
            )
            out.append(
                _metric(
                    "50_overlay_priors_n_samples",
                    float(audit.get("priors_n_samples") or 0),
                )
            )
            degraded = audit.get("degraded")
            out.append(
                _metric(
                    "50_overlay_degraded",
                    1 if isinstance(degraded, list) and degraded else (1 if degraded else 0),
                )
            )

        # 7) 48 涌现指标流新鲜度（末条 ts 与 E5 规模曲线；缺失/解析失败统一记 -1）
        emergence = repo / "48-涌现架构/metrics/emergence_metrics.jsonl"
        tail = _tail_jsonl(emergence, limit=1)
        age = -1.0
        if tail:
            ts = _iso_to_ts(str(tail[-1].get("ts") or ""))
            if ts:
                age = round(max(0.0, _now() - ts), 1)
        out.append(_metric("emergence_metrics_age_seconds", age))
        e5 = tail[-1].get("e5_capability_scale_curve") if tail else None
        e5 = e5 if isinstance(e5, dict) else {}
        out.append(_metric("emergence_trajectories_total", float(e5.get("trajectories") or 0)))
        out.append(_metric("emergence_cases_total", float(e5.get("cases") or 0)))
        out.append(_metric("emergence_trades_total", float(e5.get("trades") or 0)))

        # 8) 45 评测判定快照（45/scripts/export_verdicts.py 产出）
        verdicts = repo / self.gates.get("verdicts", "45-评测系统/runtime/verdicts.jsonl")
        rows = _tail_jsonl(verdicts, limit=5000)
        out.append(_metric("gate_verdict_present", 1.0 if verdicts.exists() else 0.0))
        counts: dict[str, int] = {}
        latest_decided = 0.0
        for rec in rows:
            verdict = str(rec.get("verdict") or "pending")
            counts[verdict] = counts.get(verdict, 0) + 1
            latest_decided = max(latest_decided, _iso_to_ts(str(rec.get("decided_at") or "")))
        for verdict in sorted(counts):
            out.append(_metric("gate_verdict_total", float(counts[verdict]), verdict=verdict))
        out.append(
            _metric(
                "gate_verdict_age_seconds",
                round(max(0.0, _now() - latest_decided), 1) if latest_decided else -1.0,
            )
        )
        return out

    def _bus_link_metrics(self, bus: dict, sources: list, sig_n: int) -> list[str]:
        """补全 link 告警所需的 ``dreambuddy_bus_*`` 指标（规则引用的真名）。"""
        out: list[str] = []
        mode = _read_event_source_mode(self.repo)
        link = self.config.get("link") if isinstance(self.config.get("link"), dict) else {}
        base_min = int(link.get("bus_min_active_sources") or 6)
        min_sources = max(1, base_min - (1 if mode == "event29" else 0))

        present: set[str] = set()
        for item in sources:
            name = item.get("name") if isinstance(item, dict) else item
            if name:
                present.add(_canonical_source(name))
        for signal in bus.get("signals") or []:
            if isinstance(signal, dict) and signal.get("source"):
                present.add(_canonical_source(signal["source"]))

        critical = list(
            link.get("bus_critical_sources") or ["40-cycle", "43-strategic", "11-bcrm-tactical"]
        )
        if mode == "event29" and "29-event" not in critical:
            critical.append("29-event")

        out.append(_metric("bus_active_sources", float(len(present))))
        out.append(_metric("bus_min_sources", float(min_sources)))
        for name in sorted(set(critical) | present):
            out.append(_metric("bus_source_present", 1.0 if name in present else 0.0, source=name))
        for name in critical:
            out.append(
                _metric(
                    "bus_critical_source_missing",
                    1.0 if name not in present else 0.0,
                    source=name,
                )
            )
        metrics = _read_json(self.repo / "42-神经网络交易协调层/runtime/metrics.json")
        if metrics:
            mismatch = 0.0 if int(metrics.get("signal_count") or 0) == int(sig_n) else 1.0
            out.append(_metric("bus_metrics_mismatch", mismatch))
        return out

    def event_source_metrics(self) -> list[str]:
        """29→42 事件信号标准化与事件源自动切换的可观测指标。"""
        out: list[str] = []
        switch = _read_json(self.repo / "29-事件驱动策略系统/runtime/event_source_switch.json")
        mode = str(switch.get("mode") or "legacy").strip().lower() if switch else "legacy"
        if mode not in ("legacy", "event29"):
            mode = "legacy"
        out.append(_metric("event_source_switch_present", 1.0 if switch else 0.0))
        for candidate in ("legacy", "event29"):
            out.append(
                _metric(
                    "event_source_switch_mode",
                    1.0 if mode == candidate else 0.0,
                    mode=candidate,
                )
            )

        status = _read_json(self.repo / "50-NN主矛盾评估器/runtime/event_source_switch_status.json")
        out.append(_metric("event_source_status_present", 1.0 if status else 0.0))
        if status:
            ts = _iso_to_ts(str(status.get("ts") or ""))
            out.append(
                _metric(
                    "event_source_status_age_seconds",
                    round(max(0.0, _now() - ts), 1) if ts else -1.0,
                )
            )
            out.append(_metric("event_source_eligible", 1.0 if status.get("eligible") else 0.0))
            out.append(
                _metric("event_source_would_rollback", 1.0 if status.get("would_rollback") else 0.0)
            )
            for key, name in (
                ("coverage", "event_source_coverage"),
                ("presence", "event_source_presence"),
                ("direction", "event_source_direction"),
            ):
                value = status.get(key)
                if isinstance(value, (int, float)):
                    out.append(_metric(name, float(value)))
            p1 = status.get("p1") if isinstance(status.get("p1"), dict) else {}
            if isinstance(p1.get("admission_rate"), (int, float)):
                out.append(_metric("event_source_admission_rate", float(p1["admission_rate"])))
            out.append(_metric("event_source_samples_total", float(p1.get("samples") or 0)))
            out.append(
                _metric("event_source_would_reverse_total", float(p1.get("would_reverse") or 0))
            )
            out.append(
                _metric(
                    "event_source_direction_mismatch_total",
                    float(p1.get("direction_mismatch") or 0),
                )
            )

        compare = self.repo / "50-NN主矛盾评估器/runtime/event_source_compare.jsonl"
        rows = _tail_jsonl(compare, limit=1)
        if rows:
            ts = _iso_to_ts(str(rows[-1].get("ts") or ""))
            out.append(
                _metric(
                    "event_source_compare_age_seconds",
                    round(max(0.0, _now() - ts), 1) if ts else -1.0,
                )
            )
        return out

    def order_gate_metrics(self) -> list[str]:
        """22 统一下单前门控健康（开仓门 / 平仓门）。

        “正常” = 配置启用 + 插件无异常；开仓门的依赖新鲜度仍由
        ``artifacts.event_veto_state``（300s/P1）兜底。
        平仓门 observe 的 ``would_deny`` 单独计数，供后续评估是否转实盘。
        """
        repo = self.repo
        cfg = _read_json(repo / "22-执行引擎中心/config/order_gates.json")
        gates_cfg = cfg.get("gates") if isinstance(cfg.get("gates"), dict) else {}
        names = ("event_opening_veto", "event_closing_guard")
        stats = {
            n: {"eval": 0, "denied": 0, "would_deny": 0, "errors": 0, "last": 0.0} for n in names
        }
        rows = _tail_jsonl(repo / "22-执行引擎中心/runtime/order_gate_audit.jsonl", limit=5000)
        for rec in rows:
            ts = _iso_to_ts(str(rec.get("ts") or ""))
            denied_by = str(rec.get("denied_by") or "")
            for verdict in rec.get("verdicts") or []:
                if not isinstance(verdict, dict):
                    continue
                name = str(verdict.get("gate") or "")
                if name not in stats:
                    continue
                item = stats[name]
                item["eval"] += 1
                item["last"] = max(item["last"], ts)
                decision = str(verdict.get("decision") or "")
                if decision == "deny" or denied_by == name:
                    item["denied"] += 1
                evidence = (
                    verdict.get("evidence") if isinstance(verdict.get("evidence"), dict) else {}
                )
                if evidence.get("would_deny") or evidence.get("would_close"):
                    item["would_deny"] += 1
                if decision == "error" or verdict.get("degraded"):
                    item["errors"] += 1

        out: list[str] = []
        for name in names:
            spec = gates_cfg.get(name) if isinstance(gates_cfg.get(name), dict) else {}
            enabled = bool(cfg.get("enabled")) and bool(spec.get("enabled"))
            item = stats[name]
            age = round(max(0.0, _now() - item["last"]), 1) if item["last"] else -1.0
            health = 1.0 if enabled and item["errors"] == 0 else 0.0
            out.extend(
                [
                    _metric("order_gate_enabled", 1.0 if enabled else 0.0, gate=name),
                    _metric("order_gate_evaluations_total", float(item["eval"]), gate=name),
                    _metric("order_gate_denied_total", float(item["denied"]), gate=name),
                    _metric("order_gate_would_deny_total", float(item["would_deny"]), gate=name),
                    _metric("order_gate_errors_total", float(item["errors"]), gate=name),
                    _metric("order_gate_last_eval_age_seconds", age, gate=name),
                    _metric("order_gate_health", health, gate=name),
                ]
            )
        return out

    # ---------- 14 V15 经典马丁（链路日志 chain_*.jsonl）----------
    def v15_metrics(self) -> list[str]:
        """V15 每轮链路快照：保证金利用率、信号闸门结局分布、加仓网格 应挂/实挂缺口。

        数据源 ``14-V15经典马丁策略/data/monitor/chain_<YYYYMMDD>.jsonl``（每小时一行）。
        V15 进程内已有飞书告警（保证金>97% / 网格缺口 / 连亏 / 冷却），此处只补可观测，
        不重复告警；进程死亡由 v15-watchdog 定时巡检覆盖。
        """
        empty = [
            _metric("v15_chain_present", 0),
            _metric("v15_chain_age_seconds", 0),
            _metric("v15_equity", 0),
            _metric("v15_used_margin", 0),
            _metric("v15_avail_balance", 0),
            _metric("v15_margin_util", 0),
            _metric("v15_positions", 0),
            _metric("v15_grid_gap", 0),
        ]
        path = _v15_chain_path(self.repo)
        if path is None:
            return empty
        rows = _tail_jsonl(path, limit=200)
        out = [
            _metric("v15_chain_present", 1),
            _metric("v15_chain_age_seconds", round(max(0.0, _now() - path.stat().st_mtime), 1)),
        ]
        if not rows:
            return out

        last = rows[-1]
        out.extend(
            [
                _metric("v15_equity", float(last.get("equity") or 0)),
                _metric("v15_used_margin", float(last.get("used_margin") or 0)),
                _metric("v15_avail_balance", float(last.get("avail") or 0)),
                _metric("v15_margin_util", float(last.get("margin_util") or 0)),
                _metric("v15_positions", float(len(last.get("positions") or []))),
            ]
        )

        # 信号闸门结局分布（当日累计）：idle/wait/opened/blocked_*（最大持仓/冷却/禁空）
        outcomes: dict[str, int] = {}
        for rec in rows:
            for coin in rec.get("coins") or []:
                key = str(coin.get("outcome") or "idle")
                outcomes[key] = outcomes.get(key, 0) + 1
        for key in sorted(outcomes):
            out.append(_metric("v15_signal_total", float(outcomes[key]), outcome=key))

        # 加仓网格一致性：expected=应挂档，actual=实挂档，gap=缺失+孤儿+重复
        grid = last.get("grid") or {}
        out.append(
            _metric(
                "v15_grid_tiers_expected_total",
                float(sum(int(v.get("expected") or 0) for v in grid.values())),
            )
        )
        out.append(
            _metric(
                "v15_grid_tiers_actual_total",
                float(sum(int(v.get("actual") or 0) for v in grid.values())),
            )
        )
        gap = last.get("grid_gap")
        if gap is None:
            gap = sum(
                int(v.get("missing") or 0) + int(v.get("orphan") or 0) + int(v.get("dup") or 0)
                for v in grid.values()
            )
        out.append(_metric("v15_grid_gap", float(gap)))
        for coin, item in grid.items():
            coin_gap = (
                int(item.get("missing") or 0)
                + int(item.get("orphan") or 0)
                + int(item.get("dup") or 0)
            )
            out.append(_metric("v15_grid_coin_gap", float(coin_gap), coin=str(coin)))
        return out

    def collect(self) -> str:
        lines = [
            "# HELP dreambuddy_monitor_heartbeat_timestamp_seconds exporter heartbeat",
            "# TYPE dreambuddy_monitor_heartbeat_timestamp_seconds gauge",
            _metric("monitor_heartbeat_timestamp_seconds", _now()),
        ]
        for group in (
            self.signal_metrics(),
            self.outbox_metrics(),
            self.contract_metrics(),
            self.semantic_metrics(),
            self.universe_metrics(),
            self.execution_metrics(),
            self.chain_metrics(),
            self.exit_authority_metrics(),
            self.signal_calibration_metrics(),
            self.main_nn_metrics(),
            self.artifact_metrics(),
            self.order_gate_metrics(),
            self.event_source_metrics(),
            self.news_metrics(),
            self.unit_metrics(),
            self.training_chain_metrics(),
            self.v15_metrics(),
            self.cell_metrics(),
            self.workstream_metrics(),
        ):
            lines.extend(group)
        return "\n".join(lines) + "\n"


def _metrics_text(collector_provider) -> str:
    with _cache["lock"]:
        age = _now() - float(_cache["ts"])
        if age >= 30 or not _cache["text"]:
            try:
                _cache["text"] = collector_provider().collect()
                _cache["ts"] = _now()
            except Exception as exc:  # noqa: BLE001 - exporter 不能因单点异常整体 5xx
                print(f"[exporter] collect failed: {exc}", file=sys.stderr)
                _cache["text"] = (
                    "# TYPE dreambuddy_exporter_error gauge\ndreambuddy_exporter_error 1\n"
                )
                _cache["ts"] = _now()
        return str(_cache["text"])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        return

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/metrics":
            data = _metrics_text(_provider).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path == "/healthz":
            data = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(404)
            self.end_headers()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--domains", default=str(DEFAULT_DOMAINS))
    parser.add_argument("--repo-root", default="/home/luke/dreambuddy")
    parser.add_argument("--listen", default=os.environ.get("EXPORTER_LISTEN", "127.0.0.1:9101"))
    args = parser.parse_args()

    collector = Collector(Path(args.repo_root), Path(args.config), Path(args.domains))

    def provide_collector() -> Collector:
        return collector

    global _provider
    _provider = provide_collector
    host, _, port = args.listen.partition(":")
    print(f"[exporter] repo={args.repo_root} listen={args.listen}", flush=True)
    ThreadingHTTPServer((host or "127.0.0.1", int(port)), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
