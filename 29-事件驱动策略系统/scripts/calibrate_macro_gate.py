#!/usr/bin/env python3
"""calibrate_macro_gate — M-B1 宏观门禁历史回放标定（SPEC-29 §5.4 / §7 M-B1）。

只读 DAL 快照，不写生产表、不访问网络。

标定对象（post_event 分支，当前唯一有足够历史的分支）：
    历史 ForexFactory surprise（``us_{nfp,cpi_yy,ppi_mm}_surprise``）
      → ``surprise_z = surprise / stdev(前 12 次 surprise)``（与 ``MacroDalContext`` 同口径）
      → ``evaluate_macro(phase=repricing)`` 得 direction/strength/confidence/open_block
      → 桶级前向收益（+1h/+4h/+24h/+72h，只取信号时刻及之后的报价）
      → 阈值网格 on/close 的覆盖率、方向正确率、同向平均收益、误判率

纪律：
    * H8：入场价只能取信号时刻及之前的最后一个报价；出场价必须真实存在，禁止外推；
    * 样本不足（< min_events）→ ``status=blocked_insufficient_data``，不编造数值；
    * pre_event 分支（prob_change_7d）需 ≥7 天 FedWatch 历史，当前不足，标记未标定。

用法：
    python scripts/calibrate_macro_gate.py --db /path/to/snapshot.db
    python scripts/calibrate_macro_gate.py --days 400 --min-events 20 \
        --out runtime/macro_gate_calibration.json --out-md runtime/MACRO-GATE-CALIBRATION.md
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from event_driven.rate_expectation_chain import evaluate_macro  # noqa: E402

DEFAULT_DB = PROJECT_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_OUT = BASE_DIR / "runtime" / "macro_gate_calibration.json"
DEFAULT_OUT_MD = BASE_DIR / "runtime" / "MACRO-GATE-CALIBRATION.md"

# 事件类型 → 候选 surprise 指标（按优先级取第一个有足够历史的）
SURPRISE_INDICATORS: dict[str, tuple[str, ...]] = {
    "nfp": ("us_nfp_surprise",),
    "cpi": ("us_cpi_yy_surprise", "us_cpi_mm_surprise"),
    "ppi": ("us_ppi_mm_surprise", "us_core_ppi_mm_surprise"),
}
# 价格桶 → (mm_metrics.sub_category, metric_name)，与 shadow_replay 同源口径
PRICE_BUCKETS: dict[str, tuple[str, str]] = {
    "us_index": ("SP500", "value"),
    "us_etf": ("SPY", "close_usd"),
    "us_stock": ("NVDA", "close_usd"),
    "crypto_l1l2": ("BTC/USDT", "close_1d"),
    "precious_metal": ("XAU", "close_usd"),
}

DEFAULT_HORIZONS: tuple[float, ...] = (1.0, 4.0, 24.0, 72.0)
DEFAULT_ON_GRID: tuple[float, ...] = (0.60, 0.65, 0.70, 0.75, 0.80)
DEFAULT_CLOSE_GRID: tuple[float, ...] = (0.80, 0.85, 0.90)
DEFAULT_MIN_EVENTS = 20
SIGMA_WINDOW = 12
MIN_SIGMA_SAMPLES = 3


# ------------------------------------------------------------------ 基础工具
def _parse_ts(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _connect_ro(db_path: str | Path) -> sqlite3.Connection:
    uri = f"file:{Path(db_path).as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _mean(values: Sequence[float]) -> float | None:
    return round(sum(values) / len(values), 6) if values else None


def zscore(
    value: float,
    prior: Iterable[float],
    *,
    window: int = SIGMA_WINDOW,
    min_samples: int = MIN_SIGMA_SAMPLES,
) -> float | None:
    """surprise_z = value / stdev(prior[-window:])；历史不足或 σ=0 → None。"""
    history = [float(item) for item in (prior or [])][-int(window) :]
    if len(history) < int(min_samples):
        return None
    sigma = statistics.stdev(history)
    if sigma <= 0 or value is None:
        return None
    return round(float(value) / sigma, 4)


# ------------------------------------------------------------------ 历史事件
def load_surprise_events(
    db_path: str | Path,
    *,
    days: int | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """从 mm_metrics 读取历史 surprise，构造带 surprise_z 的宏观事件（按日去重）。"""
    conn = _connect_ro(db_path)
    cutoff = None
    if days:
        anchor = now or datetime.now(timezone.utc)
        cutoff = int(anchor.timestamp()) - int(days) * 86400
    events: list[dict] = []
    try:
        for event_type, candidates in SURPRISE_INDICATORS.items():
            for metric_name in candidates:
                rows = _surprise_rows(conn, metric_name, cutoff)
                if len(rows) < MIN_SIGMA_SAMPLES + 1:
                    continue  # 该候选指标历史不足，尝试下一个
                for index, (release_ts, surprise) in enumerate(rows):
                    z = zscore(surprise, [value for _, value in rows[:index]])
                    if z is None:
                        continue
                    events.append(
                        {
                            "event_id": f"{event_type}:{int(release_ts)}",
                            "event_type": event_type,
                            "release_ts": float(release_ts),
                            "release_at": datetime.fromtimestamp(
                                float(release_ts), tz=timezone.utc
                            ).isoformat(),
                            "surprise": round(float(surprise), 6),
                            "surprise_z": z,
                            "indicator": metric_name,
                        }
                    )
                break  # 一个事件类型只用一个主指标，避免重复计数
    finally:
        conn.close()
    events.sort(key=lambda item: item["release_ts"])
    return events


def _surprise_rows(
    conn: sqlite3.Connection, metric_name: str, cutoff: int | None
) -> list[tuple[int, float]]:
    """→ [(release_ts, surprise)]，同一 UTC 日期只保留最后一条。"""
    sql = (
        "SELECT timestamp, metric_value FROM mm_metrics "
        "WHERE source='forexfactory' AND metric_name=? AND metric_value IS NOT NULL"
    )
    params: list[Any] = [metric_name]
    if cutoff is not None:
        sql += " AND timestamp>=?"
        params.append(int(cutoff))
    sql += " ORDER BY timestamp"
    try:
        raw = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []
    by_day: dict[int, tuple[int, float]] = {}
    for timestamp, value in raw:
        try:
            ts = int(float(timestamp))
            number = float(value)
        except (TypeError, ValueError):
            continue
        by_day[ts // 86400] = (ts, number)
    return [by_day[day] for day in sorted(by_day)]


def evaluate_events(
    events: Iterable[Mapping[str, Any]], *, regime: str = "policy_dominant"
) -> list[dict]:
    """对每个事件走 ``evaluate_macro``（phase=repricing），补齐方向/强度/置信度。"""
    out: list[dict] = []
    for event in events or []:
        moment = _parse_ts(event.get("release_at") or event.get("release_ts"))
        if moment is None:
            continue
        ctx = {
            "event_type": str(event.get("event_type") or ""),
            "phase": "repricing",
            "surprise_z": event.get("surprise_z"),
            "regime": str(event.get("regime") or regime),
        }
        view = evaluate_macro(ctx)
        out.append(
            {
                **dict(event),
                "release_at": moment.isoformat(),
                "release_ts": moment.timestamp(),
                "direction": view.direction,
                "strength": round(view.strength, 4),
                "confidence": round(view.confidence, 4),
                "open_block": view.open_block,
                "reason": view.reason,
                "chain_trace": list(view.chain_trace),
            }
        )
    return out


# ------------------------------------------------------------------ 价格与前向收益
def load_price_series(db_path: str | Path) -> dict[str, list[tuple[float, float]]]:
    """→ {bucket: [(ts, price)]}；缺价桶自动省略。"""
    conn = _connect_ro(db_path)
    series: dict[str, list[tuple[float, float]]] = {}
    try:
        for bucket, (sub_category, metric_name) in PRICE_BUCKETS.items():
            try:
                rows = conn.execute(
                    "SELECT timestamp, metric_value FROM mm_metrics "
                    "WHERE sub_category=? AND metric_name=? AND metric_value IS NOT NULL "
                    "ORDER BY timestamp",
                    (sub_category, metric_name),
                ).fetchall()
            except sqlite3.Error:
                continue
            points: list[tuple[float, float]] = []
            for timestamp, value in rows:
                try:
                    price = float(value)
                except (TypeError, ValueError):
                    continue
                if price > 0:
                    points.append((float(timestamp), price))
            if points:
                series[bucket] = points
    finally:
        conn.close()
    return series


def forward_return(
    series: Sequence[tuple[float, float]],
    t0_ts: float,
    hours: float,
    *,
    slack_h: float | None = None,
) -> float | None:
    """信号时刻 t0 的 +hours 前向收益；入场只用 ≤t0 的报价，出场必须真实存在。

    出场报价晚于 ``hours + slack_h`` 视为不可用（日线数据不能冒充 1h 标定），
    默认 slack = max(1h, 0.5×hours)。
    """
    if not series:
        return None
    entry: float | None = None
    for timestamp, price in series:
        if timestamp <= t0_ts:
            entry = price
        else:
            break
    if entry is None or entry <= 0:
        return None
    target = float(t0_ts) + float(hours) * 3600.0
    allowed = target + (slack_h if slack_h is not None else max(1.0, hours * 0.5)) * 3600.0
    for timestamp, price in series:
        if timestamp < target:
            continue
        if timestamp > allowed:
            return None
        return (price - entry) / entry
    return None


def build_rows(
    evaluated: Iterable[Mapping[str, Any]],
    price_series: Mapping[str, Sequence[tuple[float, float]]],
    horizons: Sequence[float],
) -> list[dict]:
    """事件 × 期限 → 桶均值收益与方向对齐收益（仅可定向事件）。"""
    rows: list[dict] = []
    for event in evaluated or []:
        direction = str(event.get("direction") or "")
        if direction not in ("long", "short"):
            continue
        t0 = float(event.get("release_ts") or 0.0)
        for horizon in horizons:
            bucket_returns: dict[str, float] = {}
            for bucket, series in price_series.items():
                ret = forward_return(series, t0, float(horizon))
                if ret is not None:
                    bucket_returns[bucket] = round(ret, 6)
            if not bucket_returns:
                continue
            mean_return = sum(bucket_returns.values()) / len(bucket_returns)
            aligned = mean_return if direction == "long" else -mean_return
            rows.append(
                {
                    "event_id": event.get("event_id"),
                    "event_type": event.get("event_type"),
                    "release_at": event.get("release_at"),
                    "direction": direction,
                    "strength": float(event.get("strength") or 0.0),
                    "confidence": float(event.get("confidence") or 0.0),
                    "horizon_h": float(horizon),
                    "bucket_returns": bucket_returns,
                    "mean_return": round(mean_return, 6),
                    "aligned": round(aligned, 6),
                }
            )
    return rows


# ------------------------------------------------------------------ 网格标定
def grid_calibrate(
    rows: Iterable[Mapping[str, Any]],
    *,
    on_grid: Sequence[float] = DEFAULT_ON_GRID,
    close_grid: Sequence[float] = DEFAULT_CLOSE_GRID,
    horizons: Sequence[float] = DEFAULT_HORIZONS,
    min_events: int = DEFAULT_MIN_EVENTS,
) -> dict:
    """按期限汇总阈值网格；样本不足的期限标记 insufficient_data。"""
    grouped: dict[float, list[Mapping[str, Any]]] = {}
    for row in rows or []:
        grouped.setdefault(float(row.get("horizon_h") or 0.0), []).append(row)

    results: list[dict] = []
    any_sufficient = False
    for horizon in horizons:
        items = grouped.get(float(horizon), [])
        count = len(items)
        sufficient = count >= int(min_events)
        any_sufficient = any_sufficient or sufficient
        strengths = [float(item.get("strength") or 0.0) for item in items]
        aligned = [float(item.get("aligned") or 0.0) for item in items]
        results.append(
            {
                "horizon_h": float(horizon),
                "n_events": count,
                "status": "ok" if sufficient else "insufficient_data",
                "baseline": {
                    "accuracy": _accuracy(aligned),
                    "mean_aligned_return": _mean(aligned),
                },
                "on_grid": _threshold_entries(items, on_grid, "on"),
                "close_grid": _threshold_entries(items, close_grid, "close"),
                "all_strengths": strengths,
            }
        )
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "calibrated" if any_sufficient else "blocked_insufficient_data",
        "min_events": int(min_events),
        "horizons": results,
    }


def _accuracy(aligned: Sequence[float]) -> float | None:
    if not aligned:
        return None
    return round(sum(1.0 for value in aligned if value > 0) / len(aligned), 4)


def _threshold_entries(
    items: Sequence[Mapping[str, Any]], grid: Sequence[float], kind: str
) -> list[dict]:
    entries: list[dict] = []
    total = len(items)
    for threshold in grid:
        covered = [item for item in items if float(item.get("strength") or 0.0) >= float(threshold)]
        aligned = [float(item.get("aligned") or 0.0) for item in covered]
        entries.append(
            {
                "threshold": float(threshold),
                "kind": kind,
                "covered": len(covered),
                "coverage": round(len(covered) / total, 4) if total else 0.0,
                "accuracy": _accuracy(aligned),
                "mean_aligned_return": _mean(aligned),
                "false_block_rate": (
                    round(sum(1.0 for value in aligned if value < 0) / len(aligned), 4)
                    if aligned
                    else None
                ),
            }
        )
    return entries


# ------------------------------------------------------------------ 报告
def fedwatch_span_days(db_path: str | Path) -> float | None:
    conn = _connect_ro(db_path)
    try:
        row = conn.execute(
            "SELECT MIN(timestamp), MAX(timestamp) FROM mm_metrics WHERE sub_category='fedwatch'"
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if not row or row[0] is None or row[1] is None:
        return None
    return round((float(row[1]) - float(row[0])) / 86400.0, 2)


def build_report(
    db_path: str | Path,
    *,
    days: int | None = None,
    min_events: int = DEFAULT_MIN_EVENTS,
    horizons: Sequence[float] = DEFAULT_HORIZONS,
    on_grid: Sequence[float] = DEFAULT_ON_GRID,
    close_grid: Sequence[float] = DEFAULT_CLOSE_GRID,
    now: datetime | None = None,
) -> dict:
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"db_missing:{path}")
    events = load_surprise_events(path, days=days, now=now)
    evaluated = evaluate_events(events)
    series = load_price_series(path)
    rows = build_rows(evaluated, series, horizons)
    grid = grid_calibrate(
        rows, on_grid=on_grid, close_grid=close_grid, horizons=horizons, min_events=min_events
    )
    by_type: dict[str, int] = {}
    directional_by_type: dict[str, int] = {}
    for event in evaluated:
        event_type = str(event.get("event_type") or "")
        by_type[event_type] = by_type.get(event_type, 0) + 1
        if str(event.get("direction")) in ("long", "short"):
            directional_by_type[event_type] = directional_by_type.get(event_type, 0) + 1
    span = fedwatch_span_days(path)
    pre_event_status = (
        "blocked_insufficient_data"
        if span is None or span < 7.0
        else "not_calibrated_by_this_script"
    )
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": grid["status"],
        "db": str(path),
        "inputs": {
            "days": days,
            "events": len(evaluated),
            "directional_events": sum(directional_by_type.values()),
            "by_type": by_type,
            "directional_by_type": directional_by_type,
            "price_buckets": sorted(series),
            "horizons": [float(item) for item in horizons],
        },
        "pre_event": {
            "status": pre_event_status,
            "reason": (
                "fedwatch 历史跨度不足 7 天基线"
                if span is None or span < 7.0
                else "pre_event 需要历史 FedWatch 7d 基线与 cross_asset 快照，本脚本暂未实现"
            ),
            "fedwatch_span_days": span,
        },
        "post_event": grid,
        "evidence": evaluated,
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    inputs = report.get("inputs") or {}
    lines = [
        "# 宏观门禁历史回放标定（M-B1）",
        "",
        f"- 生成时间：{report.get('generated_at')}",
        f"- 数据源：`{report.get('db')}`",
        f"- 状态：**{report.get('status')}**",
        f"- 事件：{inputs.get('events')}（可定向 {inputs.get('directional_events')}）",
        f"- 价格桶：{', '.join(inputs.get('price_buckets') or []) or '无'}",
        "",
        "## 样本分布",
        "",
        "| 事件类型 | 事件数 | 可定向 |",
        "|---|---|---|",
    ]
    directional = inputs.get("directional_by_type") or {}
    for event_type, count in sorted((inputs.get("by_type") or {}).items()):
        lines.append(f"| {event_type} | {count} | {directional.get(event_type, 0)} |")
    lines.extend(
        [
            "",
            "## 事后分支（post_event）",
            "",
            "| 期限 | n | baseline 正确率 | baseline 同向收益 | on=0.75 覆盖/正确率/收益 | "
            "close=0.85 覆盖/正确率/收益 |",
            "|---|---|---|---|---|---|",
        ]
    )
    for horizon in (report.get("post_event") or {}).get("horizons") or []:
        baseline = horizon.get("baseline") or {}
        on = _nearest(horizon.get("on_grid") or [], 0.75)
        close = _nearest(horizon.get("close_grid") or [], 0.85)
        lines.append(
            "| {h}h | {n} | {acc} | {ret} | {oc}/{oa}/{or_} | {cc}/{ca}/{cr} |".format(
                h=horizon.get("horizon_h"),
                n=horizon.get("n_events"),
                acc=baseline.get("accuracy"),
                ret=baseline.get("mean_aligned_return"),
                oc=on.get("coverage"),
                oa=on.get("accuracy"),
                or_=on.get("mean_aligned_return"),
                cc=close.get("coverage"),
                ca=close.get("accuracy"),
                cr=close.get("mean_aligned_return"),
            )
        )
    pre = report.get("pre_event") or {}
    lines.extend(
        [
            "",
            "## 说明",
            "",
            f"- pre_event：{pre.get('status')}（{pre.get('reason')}；"
            f"FedWatch 跨度 {pre.get('fedwatch_span_days')} 天）。",
            "- 出场价必须真实存在且落在 `目标期限 + slack` 内，否则该事件在该期限跳过。",
            "- 样本不足（< min_events）时状态为 `blocked_insufficient_data`，不据此替换线上先验。",
        ]
    )
    return "\n".join(lines) + "\n"


def _nearest(entries: Sequence[Mapping[str, Any]], target: float) -> dict:
    if not entries:
        return {}
    return dict(min(entries, key=lambda item: abs(float(item.get("threshold", 0.0)) - target)))


# ------------------------------------------------------------------ CLI
def _csv_floats(text: str) -> tuple[float, ...]:
    values = []
    for part in str(text).split(","):
        part = part.strip()
        if part:
            values.append(float(part))
    return tuple(values)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M-B1 宏观门禁历史回放标定")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--days", type=int, default=None)
    parser.add_argument("--min-events", type=int, default=DEFAULT_MIN_EVENTS)
    parser.add_argument("--horizons", default="1,4,24,72")
    parser.add_argument("--on-grid", default="0.60,0.65,0.70,0.75,0.80")
    parser.add_argument("--close-grid", default="0.80,0.85,0.90")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--out-md", default=str(DEFAULT_OUT_MD))
    args = parser.parse_args(argv)

    try:
        report = build_report(
            args.db,
            days=args.days,
            min_events=args.min_events,
            horizons=_csv_floats(args.horizons),
            on_grid=_csv_floats(args.on_grid),
            close_grid=_csv_floats(args.close_grid),
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"calibrate_macro_gate failed: {exc}", file=sys.stderr)
        return 2

    out_json = Path(args.out)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    out_md = Path(args.out_md)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(report), encoding="utf-8")

    inputs = report["inputs"]
    print(
        f"status={report['status']} events={inputs['events']} "
        f"directional={inputs['directional_events']} buckets={inputs['price_buckets']}"
    )
    print(f"written: {out_json} / {out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
