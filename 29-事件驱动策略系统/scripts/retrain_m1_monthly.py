#!/usr/bin/env python3
"""retrain_m1_monthly — M1 周度检查 + 增量触发重训（只训练/评估，不自动晋升实盘）。

口径（M1 训练闭环）：
    * 调度：每周检查一次；新增有标签事件 ≥100 或距上次训练 ≥35 天才真正重训；
    * 变体预注册：baseline = 去掉微观特征（缺字段按中性值）；micro = 全量特征；
    * 选择规则：达标者优先，其次 **valid Brier** 低者胜；test 只用于一次性门禁；
    * 门槛沿用 ``m1_model.train_m1``：相对 M0 改善 ≥5% + 赢过常数基准率 Brier +
      命中率 >55% 才 ``shadow_allowed=true``；``live_allowed`` 永远为 false；
    * 不达标也保留新一轮训练产物，但 manifest 标记未达准入，状态仍是「训练态」；
    * 样本过旧（默认 >45 天）拒绝重训，避免用陈旧数据悄悄换模型；
    * ``--refresh-news``：先增量拉快讯；仅当触发条件满足才重建 365 天样本并训练。

用法：
    python3 scripts/retrain_m1_monthly.py --horizon 24h --out models
    python3 scripts/retrain_m1_monthly.py --horizon 24h --refresh-news
    python3 scripts/retrain_m1_monthly.py --force --dry-run
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.m1_model import (  # noqa: E402
    EMBARGO_DAYS,
    MIN_EVENTS,
    event_level_split,
    train_m1,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "models"
DEFAULT_REPORT = BASE_DIR / "runtime" / "m1_retrain_latest.json"
DEFAULT_STATE = BASE_DIR / "runtime" / "m1_retrain_state.json"
DEFAULT_RAW_NEWS = BASE_DIR / "ml_data" / "newsflash_recent.jsonl"
DEFAULT_MAX_AGE_DAYS = 45
DEFAULT_MIN_NEW_EVENTS = 100
DEFAULT_MAX_INTERVAL_DAYS = 35
VARIANTS = ("baseline", "micro")
ARTIFACT_FILES = (
    "event_model_v1.txt",
    "model_vocab.json",
    "isotonic_calibrator.json",
    "model_manifest.json",
)
LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_24h", "forward_return"),
    "4h": ("forward_return_4h",),
}


def load_samples(path: Path) -> list[dict]:
    rows: list[dict] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def strip_micro_features(rows: Iterable[Mapping[str, Any]]) -> list[dict]:
    """返回去掉 ``micro_features`` 的浅拷贝（不修改入参）。"""
    stripped: list[dict] = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        copy = dict(row)
        copy.pop("micro_features", None)
        stripped.append(copy)
    return stripped


def _valid_brier_cal(result: Mapping[str, Any]) -> float | None:
    """变体选择只看 valid 集，test 留给一次性门禁。"""
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics_valid") or manifest.get("metrics") or {}
    value = metrics.get("brier_m1_cal")
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _shadow_allowed(result: Mapping[str, Any]) -> bool:
    gate = (result.get("manifest") or {}).get("gate") or {}
    return bool(gate.get("shadow_allowed"))


def select_variant(results: Mapping[str, Mapping[str, Any]]) -> str | None:
    """按预注册规则选变体：达标者优先，其次 valid Brier 低者胜（并列 baseline）。

    valid 只用于变体选择，test 只用于一次性门禁——避免周度反复看 test 造成选择泄漏。
    """
    trained: dict[str, tuple[bool, float | None, int]] = {}
    for order, name in enumerate(VARIANTS):
        result = results.get(name) or {}
        if not result.get("trained"):
            continue
        trained[name] = (_shadow_allowed(result), _valid_brier_cal(result), order)
    if not trained:
        return None

    passing = [
        (brier, order, name)
        for name, (allowed, brier, order) in trained.items()
        if allowed and brier is not None
    ]
    if passing:
        return sorted(passing, key=lambda item: (item[0], item[1]))[0][2]
    best = sorted(
        (
            (brier if brier is not None else float("inf"), order, name)
            for name, (_, brier, order) in trained.items()
        ),
        key=lambda item: (item[0], item[1]),
    )
    return best[0][2]


def _latest_ts(rows: Iterable[Mapping[str, Any]]) -> datetime | None:
    latest: datetime | None = None
    for row in rows or []:
        raw = row.get("ts") if isinstance(row, Mapping) else None
        if not raw:
            continue
        try:
            moment = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        if latest is None or moment > latest:
            latest = moment
    return latest


def sample_age_days(
    rows: Iterable[Mapping[str, Any]], *, now: datetime | None = None
) -> int | None:
    latest = _latest_ts(rows)
    if latest is None:
        return None
    moment = now or datetime.now(timezone.utc)
    return max(0, (moment - latest).days)


def is_stale(
    rows: Iterable[Mapping[str, Any]],
    *,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    now: datetime | None = None,
) -> bool:
    age = sample_age_days(rows, now=now)
    return age is None or age > int(max_age_days)


def labeled_event_stats(
    rows: Iterable[Mapping[str, Any]], *, horizon: str
) -> tuple[int, datetime | None]:
    """有标签事件的去重数量与最新事件时间（按 horizon 的标签字段判断）。"""
    keys = LABEL_KEYS.get(horizon, LABEL_KEYS["24h"])
    seen: set[str] = set()
    latest: datetime | None = None
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        if not any(row.get(key) is not None for key in keys):
            continue
        event_id = str(row.get("event_id") or "")
        if event_id:
            seen.add(event_id)
        raw = row.get("ts")
        if not raw:
            continue
        try:
            moment = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        if latest is None or moment > latest:
            latest = moment
    return len(seen), latest


def should_retrain(
    *,
    new_events: int,
    days_since_trained: int | None,
    min_new_events: int = DEFAULT_MIN_NEW_EVENTS,
    max_interval_days: int = DEFAULT_MAX_INTERVAL_DAYS,
    force: bool = False,
) -> tuple[bool, str]:
    """周度检查 + 增量触发：新事件够多或距上次训练够久才重训。"""
    if force:
        return True, "forced"
    if days_since_trained is None:
        return True, "first_run"
    if new_events >= int(min_new_events):
        return True, f"new_events:{new_events}>={int(min_new_events)}"
    if days_since_trained >= int(max_interval_days):
        return True, f"max_interval:{days_since_trained}>={int(max_interval_days)}"
    return False, "incremental_trigger_not_met"


def _load_state(path: Path) -> dict:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save_state(path: Path, state: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _days_since(iso: Any, *, now: datetime) -> int | None:
    moment = _parse_iso(iso)
    if moment is None:
        return None
    return max(0, (now - moment).days)


def count_macro_events_since(
    raw_path: Path, *, since: datetime | None
) -> tuple[int, datetime | None]:
    """统计原始快讯里「since 之后」的宏观事件数（去重前先按时间过滤）。"""
    scripts_dir = str(BASE_DIR / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import build_event_samples  # noqa: PLC0415
    from event_driven.abc_sample_builder import dedup_events, parse_ts  # noqa: PLC0415

    items = build_event_samples.load_archive_events(Path(raw_path))
    if since is not None:
        items = [
            item
            for item in items
            if (parse_ts(item.get("ts")) is not None) and parse_ts(item.get("ts")) > since
        ]
    events = dedup_events(items)
    moments = [parse_ts(item.get("ts")) for item in events]
    latest = max((moment for moment in moments if moment is not None), default=None)
    return len(events), latest


def _variant_rows(rows: list[dict]) -> dict[str, list[dict]]:
    return {"baseline": strip_micro_features(rows), "micro": list(rows)}


def _train_all(
    rows_by_variant: Mapping[str, list[dict]],
    *,
    horizon: str,
    min_events: int,
    embargo_days: int,
    workdir: Path,
) -> dict[str, dict]:
    results: dict[str, dict] = {}
    for name, rows in rows_by_variant.items():
        target = workdir / name
        try:
            results[name] = train_m1(
                rows,
                model_dir=target,
                min_events=min_events,
                embargo_days=embargo_days,
                label_horizon=horizon,
            )
        except Exception as exc:  # noqa: BLE001 — 单变体失败不得拖垮整轮重训
            print(
                f"[retrain_m1] variant={name} exception {type(exc).__name__}: {str(exc)[:200]}",
                file=sys.stderr,
            )
            results[name] = {
                "trained": False,
                "reason": f"exception:{type(exc).__name__}",
                "manifest": {},
            }
    return results


def _evaluate_variants(
    rows_by_variant: Mapping[str, list[dict]],
    results: Mapping[str, Mapping[str, Any]],
    *,
    horizon: str,
    embargo_days: int,
) -> dict[str, dict]:
    """复用 evaluate_m1 的留出集口径，补 AUC/准确率等统一评估指标。"""
    scripts_dir = str(BASE_DIR / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import evaluate_m1  # noqa: PLC0415 — 仅评估路径需要

    out: dict[str, dict] = {}
    for name, rows in rows_by_variant.items():
        result = results.get(name) or {}
        if not result.get("trained"):
            continue
        split = event_level_split(rows, embargo_days=embargo_days)
        out[name] = evaluate_m1.evaluate_subset(split["test"], result, horizon=horizon)
    return out


def _copy_artifacts(source: Path, target: Path) -> list[str]:
    target.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for name in ARTIFACT_FILES:
        origin = source / name
        if not origin.is_file():
            continue
        shutil.copy2(origin, target / name)
        copied.append(name)
    return copied


def _write_report(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------- 可选：刷新新闻与样本


def _load_raw_news(path: Path) -> dict[int, dict]:
    rows: dict[int, dict] = {}
    if not path.is_file():
        return rows
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("id") is not None:
                rows[int(item["id"])] = item
    return rows


def refresh_news_raw(
    path: Path,
    *,
    days: int = 380,
    now: datetime | None = None,
    sleep_s: float = 0.2,
) -> int:
    """增量拉取快讯到 ``path``；返回新增条数。只读外部 API，不写生产表。"""
    root18 = PROJECT_ROOT / "18-数据获取中心"
    if str(root18) not in sys.path:
        sys.path.insert(0, str(root18))
    import requests  # noqa: PLC0415
    from data_center.processing.newsflash_history import (  # noqa: PLC0415
        fetch_page,
        normalize_flash,
    )

    existing = _load_raw_news(path)
    latest_ms = max((row.get("published_ms") or 0 for row in existing.values()), default=0)
    moment = now or datetime.now(timezone.utc)
    stop_ms = int((moment - timedelta(days=int(days))).timestamp() * 1000)
    # 有历史数据时只需向前补到「已知最新」；否则一直回溯到 days 前。
    target_stop = latest_ms if latest_ms > 0 else stop_ms
    added = 0
    page = 1
    session = requests.Session()
    while True:
        rows = fetch_page(session, page)
        if not rows:
            break
        normalized = [normalize_flash(item) for item in rows]
        normalized = [item for item in normalized if item]
        if not normalized:
            break
        oldest = min(int(item["published_ms"]) for item in normalized)
        for item in normalized:
            key = int(item["id"])
            if key not in existing:
                existing[key] = item
                added += 1
        if oldest < target_stop and (latest_ms > 0 or oldest < stop_ms):
            break
        page += 1
        if page % 20 == 0:
            time.sleep(sleep_s)

    rows = sorted(existing.values(), key=lambda item: (item["published_ms"], item["id"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for item in rows:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return added


def build_samples_from_raw(raw_path: Path, samples_path: Path) -> None:
    """调用 build_event_samples 重建 365 天 enriched 样本。"""
    scripts_dir = str(BASE_DIR / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import build_event_samples  # noqa: PLC0415

    code = build_event_samples.main(
        [
            "--archive",
            str(raw_path),
            "--out",
            str(samples_path),
            "--days",
            "365",
            "--horizons",
            "4,24",
            "--with-evidence",
            "--with-micro",
        ]
    )
    if code != 0:
        raise RuntimeError(f"build_event_samples failed: exit={code}")


def refresh_samples(
    raw_path: Path,
    samples_path: Path,
    *,
    days: int = 380,
) -> int:
    """先增量拉快讯，再重建 365 天 enriched 样本；返回新增快讯条数。"""
    added = refresh_news_raw(raw_path, days=days)
    print(f"[retrain_m1] news refresh: +{added} → {raw_path}")
    build_samples_from_raw(raw_path, samples_path)
    return added


def run(
    *,
    samples_path: Path,
    out_dir: Path,
    horizon: str,
    min_events: int,
    embargo_days: int,
    max_age_days: int,
    report_path: Path,
    dry_run: bool,
    now: datetime | None = None,
) -> dict:
    if not samples_path.is_file():
        raise FileNotFoundError(str(samples_path))
    rows = load_samples(samples_path)
    if not rows:
        raise ValueError("empty_samples")

    age = sample_age_days(rows, now=now)
    n_events, latest_event = labeled_event_stats(rows, horizon=horizon)
    report: dict[str, Any] = {
        "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
        "samples": str(samples_path),
        "horizon": horizon,
        "n_rows": len(rows),
        "n_events": n_events,
        "latest_event_ts": latest_event.isoformat() if latest_event else None,
        "sample_age_days": age,
        "stale": is_stale(rows, max_age_days=max_age_days, now=now),
        "out_dir": str(out_dir),
        "dry_run": bool(dry_run),
    }
    if report["stale"]:
        report.update(
            {
                "trained": False,
                "reason": f"samples_stale:{age}>{int(max_age_days)}",
                "selected": None,
                "wrote": [],
            }
        )
        if not dry_run:
            _write_report(report_path, report)
        return report

    rows_by_variant = _variant_rows(rows)
    with tempfile.TemporaryDirectory(prefix="m1_retrain_") as tmp:
        workdir = Path(tmp)
        results = _train_all(
            rows_by_variant,
            horizon=horizon,
            min_events=min_events,
            embargo_days=embargo_days,
            workdir=workdir,
        )
        selected = select_variant(results)
        evaluations = _evaluate_variants(
            rows_by_variant,
            results,
            horizon=horizon,
            embargo_days=embargo_days,
        )
        wrote: list[str] = []
        gate: dict[str, Any] = {}
        if selected is not None and not dry_run:
            wrote = _copy_artifacts(workdir / selected, out_dir)
            manifest_path = out_dir / "model_manifest.json"
            if manifest_path.is_file():
                try:
                    gate = (json.loads(manifest_path.read_text(encoding="utf-8")) or {}).get(
                        "gate"
                    ) or {}
                except ValueError:
                    gate = {}

    report.update(
        {
            "trained": selected is not None,
            "reason": "ok" if selected is not None else "no_variant_trained",
            "selected": selected,
            "gate": gate,
            "wrote": wrote,
            "variants": {
                name: {
                    "trained": bool(result.get("trained")),
                    "reason": result.get("reason"),
                    "metrics": (result.get("manifest") or {}).get("metrics") or {},
                    "metrics_valid": (result.get("manifest") or {}).get("metrics_valid") or {},
                    "manifest_hash": (result.get("manifest") or {}).get("manifest_hash"),
                    "test": evaluations.get(name),
                }
                for name, result in results.items()
            },
        }
    )
    if not dry_run:
        _write_report(report_path, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 M1 周度检查 + 增量触发自动重训（不自动晋升）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--min-events", type=int, default=MIN_EVENTS)
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--max-sample-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    parser.add_argument("--min-new-events", type=int, default=DEFAULT_MIN_NEW_EVENTS)
    parser.add_argument("--max-interval-days", type=int, default=DEFAULT_MAX_INTERVAL_DAYS)
    parser.add_argument("--state", default=str(DEFAULT_STATE))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument(
        "--refresh-news", action="store_true", help="先增量拉快讯，触发后才重建样本"
    )
    parser.add_argument("--refresh-days", type=int, default=380)
    parser.add_argument("--raw-news", default=str(DEFAULT_RAW_NEWS))
    parser.add_argument("--force", action="store_true", help="跳过增量触发检查")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    samples_path = Path(args.samples)
    state_path = Path(args.state)
    report_path = Path(args.report)
    now = datetime.now(timezone.utc)
    state_all = _load_state(state_path)
    state = (state_all.get("horizons") or {}).get(args.horizon) or {}
    days_since = _days_since(state.get("trained_at"), now=now)

    def _skip(reason: str, new_events: int | None) -> int:
        payload = {
            "generated_at": now.isoformat(),
            "samples": str(samples_path),
            "horizon": args.horizon,
            "trained": False,
            "reason": reason,
            "selected": None,
            "wrote": [],
            "new_events": new_events,
            "days_since_trained": days_since,
            "state": state,
            "dry_run": bool(args.dry_run),
        }
        if not args.dry_run:
            _write_report(report_path, payload)
        print(f"[retrain_m1] skip: {reason} new_events={new_events} days_since={days_since}")
        return 0

    try:
        new_events: int | None = None
        if args.refresh_news and not args.dry_run:
            added = refresh_news_raw(Path(args.raw_news), days=int(args.refresh_days))
            print(f"[retrain_m1] news refresh: +{added} → {args.raw_news}")
            since = _parse_iso(state.get("last_event_ts"))
            new_events, _ = count_macro_events_since(Path(args.raw_news), since=since)
            trigger, reason = should_retrain(
                new_events=new_events,
                days_since_trained=days_since,
                min_new_events=int(args.min_new_events),
                max_interval_days=int(args.max_interval_days),
                force=bool(args.force),
            )
            if not trigger:
                return _skip(reason, new_events)
            build_samples_from_raw(Path(args.raw_news), samples_path)
        elif args.refresh_news and args.dry_run:
            print("[retrain_m1] dry-run: skip refresh-news")

        if new_events is None:
            if not samples_path.is_file():
                print(f"[retrain_m1] 样本缺失：{samples_path}", file=sys.stderr)
                return 2
            rows = load_samples(samples_path)
            n_events, _ = labeled_event_stats(rows, horizon=args.horizon)
            new_events = max(0, n_events - int(state.get("n_events") or 0))
            trigger, reason = should_retrain(
                new_events=new_events,
                days_since_trained=days_since,
                min_new_events=int(args.min_new_events),
                max_interval_days=int(args.max_interval_days),
                force=bool(args.force),
            )
            if not trigger:
                return _skip(reason, new_events)

        report = run(
            samples_path=samples_path,
            out_dir=Path(args.out),
            horizon=args.horizon,
            min_events=int(args.min_events),
            embargo_days=int(args.embargo_days),
            max_age_days=int(args.max_sample_age_days),
            report_path=report_path,
            dry_run=bool(args.dry_run),
            now=now,
        )
    except FileNotFoundError as exc:
        print(f"[retrain_m1] 样本缺失：{exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"[retrain_m1] 样本为空：{exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"[retrain_m1] 刷新失败：{exc}", file=sys.stderr)
        return 3

    if report.get("selected") and not args.dry_run:
        horizons = state_all.setdefault("horizons", {})
        horizons[args.horizon] = {
            "trained_at": report.get("generated_at"),
            "last_event_ts": report.get("latest_event_ts"),
            "n_events": report.get("n_events"),
        }
        _save_state(state_path, state_all)

    print(
        f"[retrain_m1] trained={report['trained']} reason={report['reason']} "
        f"selected={report.get('selected')} age_days={report.get('sample_age_days')} "
        f"new_events={new_events}"
    )
    for name, item in (report.get("variants") or {}).items():
        metrics = item.get("metrics_valid") or item.get("metrics") or {}
        print(
            f"  {name}: trained={item.get('trained')} reason={item.get('reason')} "
            f"valid_brier_cal={metrics.get('brier_m1_cal')} hit={metrics.get('hit_rate')} "
            f"test_brier_cal={(item.get('metrics') or {}).get('brier_m1_cal')}"
        )
    gate = report.get("gate") or {}
    if gate:
        print(
            f"  gate: shadow_allowed={gate.get('shadow_allowed')} "
            f"live_allowed={gate.get('live_allowed')}"
        )
    if report.get("wrote"):
        print(f"  wrote: {', '.join(report['wrote'])} → {args.out}")
    if not args.dry_run:
        print(f"  report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
