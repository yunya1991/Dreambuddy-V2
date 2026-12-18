#!/usr/bin/env python3
"""13 域离场闭环每日巡检：把「训练 → 晋升 → 实盘消费/执行」的关键里程碑变成告警。

监控对象（全部只读）：
  1. ``13/artifacts/exit_snapshots/last_train_summary.json`` —— 各精确 context 的
     闭合样本数与状态（离 50 门禁还差多少）。
  2. ``13/artifacts/exit_snapshots/state.json`` —— shadow / active 快照集合（晋升进度）。
  3. ``22/audit/exit_authority.jsonl`` —— 决策里的 ``params_source``（snapshot 表示
     训练参数**首次被真实消费**）。
  4. ``22/runtime/position_ledger.db`` —— ``source='13-exit-authority'`` 的 close/reduce
     （离场模块**首次/新增真实执行**）。

告警策略（按水位去重，只报**新事件**；水位缺失时只建基线，不发里程碑告警）：
  - P1：离场模块真实执行新增（count 增长）
  - P2：首次出现 params_source=snapshot（训练成果开始生效）
  - P2：新的 active 快照（晋升）
  - P3：新进入 shadow（候选）
  - P3：每日进度汇总（始终发一条，便于知道「还差多少样本」）

飞书通道复用 ``15/feishu_alert.send_alert``（未配置凭证则打印 WARN，不失败）。
水位存 ``15/runtime/exit_loop_patrol_state.json``，幂等可重复跑。
水位缺失（首次部署 / runtime 目录被清理）时本轮只建基线：不发 P1/P2/P3 里程碑告警，
仅在日汇总里标注 ``state_rebuilt``，避免把存量累计值误报成「新增」（2026-12-18 0→125 事件）。

用法::

    python scripts/exit_loop_daily_patrol.py            # 巡检 + 发告警
    python scripts/exit_loop_daily_patrol.py --dry-run  # 只打印，不发不写水位
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent  # 15-监控告警系统/scripts
MODULE_DIR = HERE.parent  # 15-监控告警系统
REPO_ROOT = MODULE_DIR.parent
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

SNAPSHOT_DIR = REPO_ROOT / "13-通用风控模块" / "artifacts" / "exit_snapshots"
TRAIN_SUMMARY = SNAPSHOT_DIR / "last_train_summary.json"
SNAP_STATE = SNAPSHOT_DIR / "state.json"
EXIT_AUDIT = REPO_ROOT / "22-执行引擎中心" / "audit" / "exit_authority.jsonl"
LEDGER = REPO_ROOT / "22-执行引擎中心" / "runtime" / "position_ledger.db"
PATROL_STATE = MODULE_DIR / "runtime" / "exit_loop_patrol_state.json"
REPORT = MODULE_DIR / "runtime" / "exit_loop_patrol_latest.json"

SOURCE_TAG = "13-exit-authority"
MIN_CLOSED_GATE = 50


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def train_progress() -> Dict[str, Any]:
    """各精确 context 的闭合样本进度（取最大者作为「离门禁最近」）。"""
    data = _load_json(TRAIN_SUMMARY, {})
    runs = data.get("runs") or []
    rows = [
        {
            "context_key": r.get("context_key"),
            "closed": int(r.get("closed") or 0),
            "status": r.get("status"),
        }
        for r in runs
        if r.get("context_key")
    ]
    rows.sort(key=lambda x: x["closed"], reverse=True)
    lead = rows[0] if rows else None
    return {
        "ts": data.get("ts"),
        "attempted": data.get("attempted"),
        "shadow_started": data.get("shadow_started"),
        "lead": lead,
        "contexts": len(rows),
        "gate": MIN_CLOSED_GATE,
        "rows": rows[:10],
    }


def snapshots() -> Dict[str, Any]:
    state = _load_json(SNAP_STATE, {})
    active = state.get("active") if isinstance(state.get("active"), dict) else {}
    shadow = state.get("shadow") if isinstance(state.get("shadow"), dict) else {}
    return {"active": sorted(active.keys()), "shadow": sorted(shadow.keys())}


def params_source_counts() -> Dict[str, Any]:
    """统计 22 审计中决策的 params_source 分布（snapshot=训练参数被消费）。"""
    path = Path(EXIT_AUDIT)
    snapshot = baseline = unknown = 0
    last_ts = ""
    if not path.exists():
        return {"snapshot": 0, "baseline": 0, "unknown": 0, "last_ts": ""}
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                line = line.strip()
                if not line or '"decision"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("event") != "decision":
                    continue
                src = row.get("params_source")
                if src == "snapshot":
                    snapshot += 1
                elif src == "baseline":
                    baseline += 1
                else:
                    unknown += 1
                last_ts = row.get("ts") or last_ts
    except OSError:
        pass
    return {"snapshot": snapshot, "baseline": baseline, "unknown": unknown, "last_ts": last_ts}


def executions() -> Dict[str, Any]:
    """13-exit-authority 来源的真实 close/reduce 执行数（离场模块是否真动过手）。"""
    path = Path(LEDGER)
    if not path.exists():
        return {"count": 0, "last_ts": ""}
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            conn.execute("PRAGMA query_only=ON")
            row = conn.execute(
                "SELECT COUNT(*), MAX(ts) FROM fills "
                "WHERE source=? AND action IN ('close','reduce')",
                (SOURCE_TAG,),
            ).fetchone()
        finally:
            conn.close()
        return {"count": int(row[0] or 0), "last_ts": row[1] or ""}
    except sqlite3.Error:
        return {"count": 0, "last_ts": ""}


def _alert(level: str, message: str, details: Dict[str, Any], dry_run: bool) -> None:
    if dry_run:
        print(f"[DRY][{level}] {message} {json.dumps(details, ensure_ascii=False)}")
        return
    try:
        from feishu_alert import send_alert  # noqa: PLC0415

        # P 级 → 飞书标准级别（决定渠道与配色）：P1→critical(风控群) P2→error P3→info
        feishu_level = {"P1": "critical", "P2": "error", "P3": "info"}.get(level, "info")
        send_alert("exit_loop_patrol", feishu_level, message, details, system="13-exit-loop")
    except Exception as exc:  # noqa: BLE001 — 告警失败不影响巡检
        print(f"[WARN] 告警发送失败: {type(exc).__name__}: {exc}", file=sys.stderr)


def run(*, dry_run: bool = False) -> Dict[str, Any]:
    prev = _load_json(PATROL_STATE, {})
    # 水位缺失（首次部署 / runtime 目录被清理）时只能「建基线」：
    # 拿不到历史水位就无法区分「新增」与「累计」，此时报 P1 会把存量当新增
    # （2026-12-18 误报 0→125 即此因）。水位存在与否以 last_run_ts 为准。
    state_rebuilt = not prev.get("last_run_ts")

    prog = train_progress()
    snap = snapshots()
    params = params_source_counts()
    execs = executions()

    prev_active = set(prev.get("active") or [])
    prev_shadow = set(prev.get("shadow") or [])
    prev_snap_seen = bool(prev.get("params_snapshot_seen"))
    prev_exec = int(prev.get("exec_count") or 0)

    alerts: List[Dict[str, Any]] = []

    if not state_rebuilt and execs["count"] > prev_exec:
        alerts.append(
            {
                "level": "P1",
                "event": "exit_executed",
                "message": f"离场模块真实执行新增：{prev_exec}→{execs['count']} 笔",
                "details": execs,
            }
        )
    if not state_rebuilt and params["snapshot"] > 0 and not prev_snap_seen:
        alerts.append(
            {
                "level": "P2",
                "event": "params_consumed",
                "message": "训练参数首次被实盘消费（params_source=snapshot）",
                "details": params,
            }
        )
    new_active = sorted(set(snap["active"]) - prev_active) if not state_rebuilt else []
    if new_active:
        alerts.append(
            {
                "level": "P2",
                "event": "promoted",
                "message": f"新晋 active 快照 {len(new_active)} 个",
                "details": {"contexts": new_active},
            }
        )
    new_shadow = sorted(set(snap["shadow"]) - prev_shadow) if not state_rebuilt else []
    if new_shadow:
        alerts.append(
            {
                "level": "P3",
                "event": "shadow_started",
                "message": f"新进入 shadow {len(new_shadow)} 个",
                "details": {"contexts": new_shadow},
            }
        )

    lead = prog.get("lead") or {}
    summary_msg = (
        f"离场闭环日巡：最高 context {lead.get('context_key', '-')} "
        f"{lead.get('closed', 0)}/{prog['gate']} 闭合；"
        f"shadow={len(snap['shadow'])} active={len(snap['active'])}；"
        f"params snapshot={params['snapshot']} baseline={params['baseline']}；"
        f"真实执行={execs['count']}"
    )
    if state_rebuilt:
        summary_msg += "（水位重建：本次仅建基线，存量不计为新增，下轮起恢复正常告警）"
    alerts.append(
        {
            "level": "P3",
            "event": "daily_summary",
            "message": summary_msg,
            "details": {
                "progress": prog,
                "snapshots": snap,
                "params": params,
                "executions": execs,
                "state_rebuilt": state_rebuilt,
            },
        }
    )

    for item in alerts:
        _alert(item["level"], item["message"], item["details"], dry_run)

    report = {
        "ts": _now(),
        "progress": prog,
        "snapshots": snap,
        "params_source": params,
        "executions": execs,
        "state_rebuilt": state_rebuilt,
        "alerts": alerts,
        "dry_run": dry_run,
    }
    if not dry_run:
        _write_json(REPORT, report)
        _write_json(
            PATROL_STATE,
            {
                "active": snap["active"],
                "shadow": snap["shadow"],
                "params_snapshot_seen": params["snapshot"] > 0,
                "exec_count": execs["count"],
                "last_run_ts": report["ts"],
            },
        )
    return report


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只打印，不发告警、不写水位")
    args = parser.parse_args(argv)
    report = run(dry_run=args.dry_run)
    print(
        json.dumps(
            {k: report[k] for k in ("ts", "snapshots", "params_source", "executions")},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
