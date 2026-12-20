#!/usr/bin/env python3
"""资产配额份额变化告警（alloc-drift-alert）

配套 SPEC：15-监控告警系统/docs/SPEC-ALLOC-DRIFT-ALERT-v0.1.md
只读：40-周期神经网络系统/allocation_plan.json + weights_history.json
只写：15-监控告警系统/runtime/alloc_drift_ledger.json（去重台账）

红线：零统计重算、不产方向/价格/买卖动作、不进入 23 域门禁、不改变任何计权。
口径：D1 跨期份额变化（warning）、D2 换手超限（warning）、D3 带宽/约束触发（info）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = "alloc_drift_alert.v1"
LEDGER_SCHEMA = "alloc_drift_ledger.v1"

ALL_CLASSES = ("CASH", "CRYPTO", "GOLD", "US_EQ", "US_SEC", "CN_EQ", "BOND", "COMM")
LABELS = {
    "CASH": "现金",
    "CRYPTO": "加密",
    "GOLD": "黄金",
    "US_EQ": "美股",
    "US_SEC": "美债信用",
    "CN_EQ": "A股",
    "BOND": "利率债",
    "COMM": "商品",
}

# SPEC §3：本期常量（参数调整须走评审，不在脚本内隐式读环境变量）
DRIFT_CLASS_PP = 1.0
DRIFT_TOTAL_PP = 5.0
MAX_CARDS = 3

DISCLAIMER = (
    "参考配额，非投资建议；SAA=战略基准，TAA=有界战术偏离；"
    "数值为先验规则（P1，未检验），非最优解。告警仅提示份额变化，不含任何买卖动作。"
)
SYSTEM_LABEL = "40/62 资产配额"

BANNED_WORDS = ("买入", "卖出", "加仓", "减仓", "目标价", "看多", "看空", "建议仓位")


# ---------------------------------------------------------------- 基础工具


def repo_root() -> Path:
    """仓库根：env 优先，否则 scripts → 15 域 → 仓库根。"""
    env = os.environ.get("REPO_ROOT", "").strip()
    if env and Path(env).is_dir():
        return Path(env)
    return Path(__file__).resolve().parents[2]


def load_json(path: Path) -> Any:
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def load_ledger(path: Path) -> dict:
    doc = load_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        return {"schema": LEDGER_SCHEMA, "entries": []}
    return doc


def save_ledger(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def dedup_key(quarter: str, run_hash: str, kind: str, klass: str) -> str:
    raw = f"{quarter}|{run_hash}|{kind}|{klass}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def fmt(v: Any, digits: int = 2) -> str:
    value = num(v)
    return f"{value:.{digits}f}" if value is not None else "—"


def build_payload(
    kind: str,
    level: str,
    plan: dict,
    rows: list[dict],
    meta: dict,
) -> dict:
    return {
        "schema": SCHEMA,
        "kind": kind,
        "level": level,
        "as_of_quarter": plan.get("as_of_quarter"),
        "run_hash": plan.get("run_hash"),
        "rows": rows,
        "meta": meta,
        "disclaimer": DISCLAIMER,
        "system": SYSTEM_LABEL,
    }


# ---------------------------------------------------------------- 判定（纯函数）


def decide(plan: dict | None, history: dict | None, ledger: dict) -> dict:
    """返回 {status, payloads, skipped, reasons}；不做任何 I/O。"""
    if not isinstance(plan, dict) or not plan:
        return {
            "status": "not_ready",
            "reason": "artifact_missing",
            "payloads": [],
            "skipped": [],
            "reasons": {},
        }

    quarter = str(plan.get("as_of_quarter") or "")
    run_hash = str(plan.get("run_hash") or "")
    known = {(e or {}).get("key") for e in (ledger.get("entries") or []) if isinstance(e, dict)}
    reasons: dict[str, str] = {}
    payloads: list[dict] = []
    skipped: list[dict] = []

    target = plan.get("target") if isinstance(plan.get("target"), dict) else {}
    saa = plan.get("saa") if isinstance(plan.get("saa"), dict) else {}
    band = plan.get("band") if isinstance(plan.get("band"), dict) else {}
    turnover = plan.get("turnover") if isinstance(plan.get("turnover"), dict) else {}
    constraints = plan.get("constraints") if isinstance(plan.get("constraints"), dict) else {}
    meta_base = {
        "trigger_pp": num(band.get("trigger_pp")),
        "turnover_limit_pct": num(turnover.get("limit_pct")),
        "degraded": bool(plan.get("degraded")),
    }

    # 降级：只发一条 info，不做份额判定
    if plan.get("degraded"):
        detail = plan.get("degraded_reasons") or []
        payloads.append(
            build_payload(
                "degraded",
                "info",
                plan,
                [],
                {**meta_base, "degraded_reasons": detail, "reason": "degraded"},
            )
        )
        return {"status": "degraded", "payloads": payloads, "skipped": skipped, "reasons": reasons}

    entries = (history or {}).get("entries") or []
    entries = [e for e in entries if isinstance(e, dict)]

    # ---------- D1 跨期份额变化 ----------
    if len(entries) < 2:
        reasons["drift"] = "history_lt_2"
    elif str(entries[-1].get("as_of_quarter") or "") != quarter:
        reasons["drift"] = "history_out_of_sync"
    elif bool((history or {}).get("history_conflict")):
        reasons["drift"] = "history_conflict"
        payloads.append(
            build_payload("conflict", "info", plan, [], {**meta_base, "reason": "history_conflict"})
        )
    else:
        prev = entries[-2].get("target") if isinstance(entries[-2].get("target"), dict) else {}
        changes: list[dict] = []
        total = 0.0
        for cls in ALL_CLASSES:
            prev_v, curr_v = num(prev.get(cls)), num(target.get(cls))
            if prev_v is None or curr_v is None:
                continue
            delta = round(curr_v - prev_v, 2)
            total += abs(delta)
            if abs(delta) >= DRIFT_CLASS_PP:
                changes.append(
                    {
                        "class": cls,
                        "label": LABELS.get(cls, cls),
                        "prev_pp": prev_v,
                        "curr_pp": curr_v,
                        "delta_pp": delta,
                        "reason": "超单类阈值",
                    }
                )
        total = round(total, 2)
        if changes or total >= DRIFT_TOTAL_PP:
            changes.sort(key=lambda r: abs(r["delta_pp"]), reverse=True)
            payloads.append(
                build_payload(
                    "drift",
                    "warning",
                    plan,
                    changes,
                    {
                        **meta_base,
                        "drift_class_pp": DRIFT_CLASS_PP,
                        "drift_total_pp": DRIFT_TOTAL_PP,
                        "delta_total_pp": total,
                        "history_seq_prev": entries[-2].get("seq"),
                        "history_seq_curr": entries[-1].get("seq"),
                    },
                )
            )
        else:
            reasons["drift"] = "inside_threshold"

    # ---------- D2 换手超限 ----------
    est, limit = num(turnover.get("est_annual_pct")), num(turnover.get("limit_pct"))
    if est is None or limit is None:
        reasons["turnover"] = "field_missing"
    elif est > limit:
        rows = []
        deltas = plan.get("deltas") if isinstance(plan.get("deltas"), dict) else {}
        ordered = sorted(
            (c for c in ALL_CLASSES if num(deltas.get(c)) is not None),
            key=lambda c: abs(num(deltas.get(c)) or 0.0),
            reverse=True,
        )
        for cls in ordered[:4]:
            rows.append(
                {
                    "class": cls,
                    "label": LABELS.get(cls, cls),
                    "prev_pp": None,
                    "curr_pp": num(saa.get(cls)),
                    "delta_pp": num(deltas.get(cls)),
                    "reason": "相对 SAA 偏离",
                }
            )
        payloads.append(
            build_payload(
                "turnover",
                "warning",
                plan,
                rows,
                {**meta_base, "est_annual_pct": est, "over_pp": round(est - limit, 2)},
            )
        )
    else:
        reasons["turnover"] = "inside_limit"

    # ---------- D3 带宽 / 约束 ----------
    hit = [c for c in (band.get("hit") or []) if isinstance(c, str)]
    clamped = [c for c in (constraints.get("clamped") or []) if isinstance(c, str)]
    clamped_rel = [c for c in (constraints.get("clamped_rel") or []) if isinstance(c, str)]
    if hit or clamped or clamped_rel:
        rows = []
        for cls in hit:
            rows.append(
                {
                    "class": cls,
                    "label": LABELS.get(cls, cls),
                    "prev_pp": None,
                    "curr_pp": num(target.get(cls)),
                    "delta_pp": num((plan.get("deltas") or {}).get(cls)),
                    "reason": f"偏离 ≥ {fmt(band.get('trigger_pp'), 1)}pp",
                }
            )
        for cls in clamped:
            if cls in hit:
                continue
            rows.append(
                {
                    "class": cls,
                    "label": LABELS.get(cls, cls),
                    "prev_pp": None,
                    "curr_pp": num(target.get(cls)),
                    "delta_pp": num((plan.get("deltas") or {}).get(cls)),
                    "reason": "受硬顶约束",
                }
            )
        for cls in clamped_rel:
            if cls in hit or cls in clamped:
                continue
            rows.append(
                {
                    "class": cls,
                    "label": LABELS.get(cls, cls),
                    "prev_pp": None,
                    "curr_pp": num(target.get(cls)),
                    "delta_pp": num((plan.get("deltas") or {}).get(cls)),
                    "reason": "受相对上限约束",
                }
            )
        payloads.append(
            build_payload(
                "band", "info", plan, rows, {**meta_base, "band_status": band.get("status")}
            )
        )
    else:
        reasons["band"] = "no_hit"

    # ---------- 去重 + 限流 ----------
    kept: list[dict] = []
    for payload in payloads:
        key = dedup_key(quarter, run_hash, payload["kind"], "*")
        if key in known:
            skipped.append({"kind": payload["kind"], "reason": "duplicate"})
            continue
        if len(kept) >= MAX_CARDS:
            skipped.append({"kind": payload["kind"], "reason": "throttled"})
            continue
        payload["key"] = key
        kept.append(payload)

    status = "alert" if kept else "no_change"
    return {"status": status, "payloads": kept, "skipped": skipped, "reasons": reasons}


# ---------------------------------------------------------------- 渲染与发送


def render(payload: dict) -> tuple[str, str]:
    kind, level = payload["kind"], payload["level"]
    quarter = payload.get("as_of_quarter") or "—"
    raw_hash = str(payload.get("run_hash") or "")
    run_hash = raw_hash.split(":")[-1][:8] if raw_hash else "—"
    meta = payload.get("meta") or {}
    lines: list[str] = []

    if kind == "drift":
        title = f"资产配额份额变化 · {quarter}"
        lines.append(
            f"**D1 跨期份额变化**（单类 ≥{fmt(meta.get('drift_class_pp'), 1)}pp / "
            f"合计 ≥{fmt(meta.get('drift_total_pp'), 1)}pp）"
        )
        for row in payload.get("rows") or []:
            lines.append(
                f"- {row['label']}：{fmt(row['prev_pp'])}% → {fmt(row['curr_pp'])}% "
                f"（{'+' if (num(row.get('delta_pp')) or 0) >= 0 else ''}{fmt(row.get('delta_pp'))}pp）"
            )
        lines.append(f"- 合计 Σ|Δ| = {fmt(meta.get('delta_total_pp'))}pp")
        lines.append(
            f"- 历史序号 #{meta.get('history_seq_prev')} → #{meta.get('history_seq_curr')}"
        )
    elif kind == "turnover":
        title = f"配额换手超限 · {quarter}"
        lines.append(
            f"**D2 换手超限**：折年换手 {fmt(meta.get('est_annual_pct'))}% ＞ 上限 "
            f"{fmt(meta.get('turnover_limit_pct'))}%（超 {fmt(meta.get('over_pp'))}pp）"
        )
        for row in payload.get("rows") or []:
            lines.append(
                f"- {row['label']}：相对 SAA {('+' if (num(row.get('delta_pp')) or 0) >= 0 else '')}"
                f"{fmt(row.get('delta_pp'))}pp（SAA {fmt(row.get('curr_pp'))}%）"
            )
    elif kind == "band":
        title = f"配额带宽/约束触发 · {quarter}"
        lines.append(f"**D3 带宽/约束**（状态 {meta.get('band_status') or '—'}）")
        for row in payload.get("rows") or []:
            lines.append(
                f"- {row['label']}：{row.get('reason')}（目标 {fmt(row.get('curr_pp'))}%）"
            )
    elif kind == "degraded":
        title = f"配额产物降级 · {quarter}"
        reasons = "、".join(str(x) for x in (meta.get("degraded_reasons") or [])) or "—"
        lines.append(f"**D0 产物降级**：{reasons}")
        lines.append("- 本期不做份额变化判定；数值缺失一律显「—」，不补造")
    elif kind == "conflict":
        title = f"配额历史冲突 · {quarter}"
        lines.append("**历史冲突**：weights_history.history_conflict = true")
        lines.append("- D1 跨期份额变化记 not_run；D2/D3 照常判定")
    else:  # pragma: no cover - 防御
        title = f"配额提示 · {quarter}"
        lines.append(f"**{kind}**")

    lines.append(f"- 口径：{payload.get('schema')} · run_hash {run_hash} · 级别 {level}")
    lines.append("")
    lines.append(f"_{payload.get('disclaimer')}_")
    return title, "\n".join(lines)


def _load_sender():
    try:  # 脚本方式运行：scripts 目录在 sys.path[0]
        import feishu_alert  # type: ignore

        return feishu_alert
    except ImportError:  # 被测试以模块方式加载时走显式加载，避免 sys.path 拼接
        import importlib.util

        path = Path(__file__).resolve().parent / "feishu_alert.py"
        spec = importlib.util.spec_from_file_location("feishu_alert", path)
        module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        return module


def send_payload(payload: dict, sender=None) -> bool:
    sender = sender or _load_sender()
    title, text = render(payload)
    level = payload["level"]
    channel = (getattr(sender, "CHANNEL_MAP", {}) or {}).get(level, "management")
    chat_ids = getattr(sender, "CHAT_IDS", {}) or {}
    chat_id = chat_ids.get(channel)
    if not chat_id:
        raise RuntimeError(f"unknown chat channel: {channel}")
    content = sender.card(title, level, [sender.md(text)])
    last: Exception | None = None
    for _ in range(2):  # SPEC §4.4：失败重试 1 次
        try:
            sender.send_message(chat_id, "interactive", content)
            return True
        except Exception as exc:  # noqa: BLE001 - 重试后统一抛出
            last = exc
            time.sleep(1)
    raise RuntimeError(f"feishu send failed: {last}")


# ---------------------------------------------------------------- 主流程


def enabled(config_path: Path) -> bool:
    cfg = load_json(config_path)
    if not isinstance(cfg, dict):
        return True
    alert = cfg.get("alert") if isinstance(cfg.get("alert"), dict) else {}
    return bool(alert.get("alloc_drift_enabled", True))


def main(argv: list[str] | None = None) -> int:
    root = repo_root()
    parser = argparse.ArgumentParser(description="资产配额份额变化告警（只读）")
    parser.add_argument(
        "--plan", default=str(root / "40-周期神经网络系统" / "allocation_plan.json")
    )
    parser.add_argument(
        "--history", default=str(root / "40-周期神经网络系统" / "weights_history.json")
    )
    parser.add_argument(
        "--ledger", default=str(root / "15-监控告警系统" / "runtime" / "alloc_drift_ledger.json")
    )
    parser.add_argument(
        "--config", default=str(root / "15-监控告警系统" / "config" / "monitor_config.json")
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印 payload，不发送、不写台账")
    parser.add_argument("--json-out", default="", help="把 payload 列表写到指定文件")
    args = parser.parse_args(argv)

    if not enabled(Path(args.config)):
        print(
            json.dumps(
                {"status": "disabled", "reason": "alloc_drift_enabled=false"}, ensure_ascii=False
            )
        )
        return 0

    plan = load_json(Path(args.plan))
    history = load_json(Path(args.history))
    ledger_path = Path(args.ledger)
    ledger = load_ledger(ledger_path)

    result = decide(
        plan if isinstance(plan, dict) else None,
        history if isinstance(history, dict) else None,
        ledger,
    )

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    sent: list[str] = []
    if result["status"] == "not_ready":
        print(
            json.dumps({"status": "not_ready", "reason": result.get("reason")}, ensure_ascii=False)
        )
        return 0

    now = datetime.now(timezone.utc).isoformat()
    try:
        for payload in result["payloads"]:
            send_payload(payload)
            sent.append(payload["kind"])
    except Exception as exc:  # noqa: BLE001 - 发送失败退出码 2，台账不写
        print(
            json.dumps(
                {"status": "send_failed", "error": str(exc)[:200], "sent": sent}, ensure_ascii=False
            )
        )
        return 2

    if sent:
        entries = ledger.setdefault("entries", [])
        for payload in result["payloads"]:
            entries.append(
                {
                    "key": payload["key"],
                    "at": now,
                    "as_of_quarter": payload.get("as_of_quarter"),
                    "run_hash": payload.get("run_hash"),
                    "kind": payload["kind"],
                    "class": "*",
                }
            )
        save_ledger(ledger_path, ledger)

    print(
        json.dumps(
            {
                "status": result["status"],
                "sent": sent,
                "skipped": result.get("skipped", []),
                "reasons": result.get("reasons", {}),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
