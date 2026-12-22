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

from event_driven.abc_sample_builder import attach_excess_labels  # noqa: E402
from event_driven.m1_challenger import evaluate_logreg_challenger  # noqa: E402
from event_driven.m1_model import (  # noqa: E402
    EMBARGO_DAYS,
    HIT_RATE_MIN,
    MIN_EVENTS,
    SHADOW_BRIER_GAIN,
    _hash,
    event_level_split,
    predict_proba,
    train_m1,
)
from event_driven.veto_shadow import block_stability, compare  # noqa: E402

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
    label_mode: str = "excess",
    calibrator_kind: str = "platt",
    calibrator_shrink: float = 0.7,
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
                label_mode=label_mode,
                calibrator_kind=calibrator_kind,
                calibrator_shrink=calibrator_shrink,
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


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _forward_value(row: Mapping[str, Any], horizon: str) -> float | None:
    for key in LABEL_KEYS.get(horizon, LABEL_KEYS["24h"]):
        if row.get(key) is not None:
            return _to_float(row.get(key))
    return None


def _veto_records(test_rows: list[dict], probabilities: list[float], *, horizon: str) -> list[dict]:
    records: list[dict] = []
    for row, probability in zip(test_rows, probabilities, strict=False):
        forward = _forward_value(row, horizon)
        if forward is None:
            continue
        matrix = _to_float(row.get("matrix_score"))
        direction = "" if matrix == 0.0 else ("long" if matrix > 0 else "short")
        records.append(
            {
                "asset_class": str(row.get("asset_class") or ""),
                "rule_direction": direction,
                "rule_strength": _to_float(row.get("importance")) / 100.0,
                "p_up": float(probability),
                "forward_return": forward,
                "close_cost": _to_float(row.get("close_cost")),
            }
        )
    return records


def _veto_gate(veto: Mapping[str, Any]) -> dict[str, Any]:
    """veto 级经济准入：**开仓（block）**与**平仓（close）**分档判定。

    2026-12-02 口径（用户确认 A+C），2026-12-23 增补分块稳定性：
        * 开仓档（block）是准入项：拦截笔数 ≥30、命中 ≥55%、误拦 ≤45%、
          净收益为正、净收益**优于规则**，且**尾部连续 2 个时间块**各自达标
          （DIAGNOSIS-29-M1 §15：单点区间会被样本期单边行情骗过）；
          ``hit_rate`` 是否高于规则仅记录、不再阻断。
        * 平仓档（close）降为 **shadow-only**：只记录不阻断。平仓是后处理优化，
          需要更强模型单独验证，不得拖累开仓放行。
    """
    policies = veto.get("policies") or {}
    rule_block = (policies.get("rule") or {}).get("block") or {}
    model_block = (policies.get("model") or {}).get("block") or {}
    model_close = (policies.get("model") or {}).get("close") or {}
    block_stab = veto.get("block_stability") or {}
    close_evaluated = int(model_close.get("n") or 0) >= 10

    def _number(value: Any, default: float = float("-inf")) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    block_checks: dict[str, bool] = {
        "model_block_n_ge_30": int(model_block.get("n") or 0) >= 30,
        "model_block_hit_ge_0.55": _number(model_block.get("hit_rate")) >= 0.55,
        "model_block_false_le_0.45": _number(model_block.get("false_block_rate"), 1.0) <= 0.45,
        "model_block_net_positive": _number(model_block.get("net_after_cost")) > 0.0,
        "model_block_beats_rule_net": _number(model_block.get("net_after_cost"))
        > _number(rule_block.get("net_after_cost")),
        # 分块稳定性：缺字段视为不达标（宁可继续关闸，不放宽）
        "model_block_consecutive_blocks_ge_2": bool(block_stab.get("passed")),
    }
    # 仅记录：命中率是否高于规则（不作为准入条件）。
    hit_beats_rule = _number(model_block.get("hit_rate")) > _number(rule_block.get("hit_rate"))

    close_checks: dict[str, bool] = {}
    if close_evaluated:
        close_checks = {
            "model_close_hit_ge_0.55": _number(model_close.get("hit_rate")) >= 0.55,
            "model_close_false_le_0.45": _number(model_close.get("false_block_rate"), 1.0) <= 0.45,
            "model_close_net_positive": _number(model_close.get("net_after_cost")) > 0.0,
        }

    return {
        "evaluated": True,
        "passed": all(block_checks.values()),
        "checks": block_checks,
        "hit_beats_rule_informational": hit_beats_rule,
        "close_evaluated": close_evaluated,
        "close_shadow_only": True,
        "close_passed": all(close_checks.values()) if close_checks else None,
        "close_checks": close_checks,
        "model_block": {
            key: model_block.get(key)
            for key in ("n", "hit_rate", "false_block_rate", "net_after_cost")
        },
        "rule_block": {
            key: rule_block.get(key)
            for key in ("n", "hit_rate", "false_block_rate", "net_after_cost")
        },
        "model_close": {
            key: model_close.get(key)
            for key in ("n", "hit_rate", "false_block_rate", "net_after_cost")
        },
        "block_stability": block_stab,
    }


def _valid_brier_gate(metrics_valid: Mapping[str, Any]) -> dict[str, Any]:
    """valid 集口径的 Brier 门（用户确认路径 A）。

    SPEC 明确「valid 用于变体选择、test 仅一次性门禁」。过滤后样本量变少，
    test 段更容易受时间漂移影响；因此 G2 允许按 valid 集判定方向是否正确，
    泛化则交给 G3 线上 shadow 验证。
    """

    def _number(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    brier_cal = _number(metrics_valid.get("brier_m1_cal"))
    brier_base = _number(metrics_valid.get("brier_base"))
    brier_m0 = _number(metrics_valid.get("brier_m0"))
    hit_rate = _number(metrics_valid.get("hit_rate"))
    improvement = (
        (brier_m0 - brier_cal) / brier_m0
        if (brier_m0 and brier_cal is not None and brier_m0 > 0)
        else None
    )
    checks = {
        "brier_cal_lt_base": (
            brier_cal is not None and brier_base is not None and brier_cal < brier_base
        ),
        "hit_rate_gt_min": (hit_rate is not None and hit_rate > HIT_RATE_MIN),
        "improvement_ge_min": (improvement is not None and improvement >= SHADOW_BRIER_GAIN),
    }
    return {
        "evaluated": brier_cal is not None,
        "passed": all(checks.values()),
        "checks": checks,
        "brier_m1_cal": brier_cal,
        "brier_base": brier_base,
        "brier_m0": brier_m0,
        "hit_rate": hit_rate,
        "improvement": improvement,
    }


def _evaluate_variants(
    rows_by_variant: Mapping[str, list[dict]],
    results: Mapping[str, Mapping[str, Any]],
    *,
    horizon: str,
    embargo_days: int,
) -> dict[str, dict]:
    """复用 evaluate_m1 的留出集口径，补 AUC/准确率与 veto 经济指标。"""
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
        test_rows = split["test"]
        metrics = evaluate_m1.evaluate_subset(test_rows, result, horizon=horizon)
        probabilities = predict_proba(result, test_rows)
        records = _veto_records(test_rows, probabilities, horizon=horizon)
        if records:
            # 分块稳定性需要时间升序：按 ts 同步重排 rows 与 probs 后再生成记录
            pairs = sorted(
                zip(test_rows, probabilities, strict=False),
                key=lambda pair: str((pair[0] or {}).get("ts") or ""),
            )
            ordered = _veto_records(
                [row for row, _ in pairs],
                [prob for _, prob in pairs],
                horizon=horizon,
            )
            metrics["veto"] = {
                **compare(records),
                "block_stability": block_stability(ordered),
            }
        else:
            metrics["veto"] = {"n_rows": 0}
        out[name] = metrics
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


def _patch_manifest(
    path: Path, *, gate: dict | None = None, policy_version: str | None = None
) -> None:
    """对最终 manifest 文件打补丁（gate + policy_version），重算 manifest_hash。"""
    if not path.is_file():
        return
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return
    if gate is not None:
        manifest["gate"] = gate
    if policy_version is not None:
        manifest["policy_version"] = str(policy_version)
    # 先剔除旧 hash，否则会把旧 manifest_hash 一起算进新 hash，导致自校验失败。
    manifest.pop("manifest_hash", None)
    manifest["manifest_hash"] = _hash(dict(manifest))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _write_manifest_gate(path: Path, gate: dict) -> None:
    """兼容旧调用——等价于 ``_patch_manifest(path, gate=gate)``。"""
    _patch_manifest(path, gate=gate)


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
    label_mode: str = "excess",
    calibrator_kind: str = "platt",
    calibrator_shrink: float = 0.7,
    policy_version: str | None = None,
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
    # P0：超额标签由样本内容决定，读缓存 jsonl 时也需补算（幂等，重复调用值相同）
    for variant_rows in rows_by_variant.values():
        attach_excess_labels(variant_rows)
    with tempfile.TemporaryDirectory(prefix="m1_retrain_") as tmp:
        workdir = Path(tmp)
        results = _train_all(
            rows_by_variant,
            horizon=horizon,
            min_events=min_events,
            embargo_days=embargo_days,
            workdir=workdir,
            label_mode=label_mode,
            calibrator_kind=calibrator_kind,
            calibrator_shrink=calibrator_shrink,
        )
        # 注入 policy_version：任何过滤/分类口径变更都必须重跑 G2/G3；
        # 线上可据此校验模型与当前过滤策略是否匹配。
        if policy_version is not None:
            for result in results.values():
                manifest = result.get("manifest")
                if isinstance(manifest, dict):
                    manifest["policy_version"] = str(policy_version)
                    manifest["manifest_hash"] = _hash(dict(manifest))
        selected = select_variant(results)
        evaluations = _evaluate_variants(
            rows_by_variant,
            results,
            horizon=horizon,
            embargo_days=embargo_days,
        )
        challenger = evaluate_logreg_challenger(
            rows_by_variant.get("baseline") or [],
            horizon=horizon,
            embargo_days=embargo_days,
        )
        baseline_valid = ((results.get("baseline") or {}).get("manifest") or {}).get(
            "metrics_valid"
        ) or {}
        challenger_valid = challenger.get("metrics_valid") or {}
        baseline_brier = baseline_valid.get("brier_m1_cal")
        challenger_brier = challenger_valid.get("brier")
        challenger["comparison"] = {
            "reference": "lightgbm_baseline",
            "valid_brier_baseline": baseline_brier,
            "valid_brier_challenger": challenger_brier,
            "valid_winner": (
                "challenger"
                if (
                    isinstance(baseline_brier, (int, float))
                    and isinstance(challenger_brier, (int, float))
                    and challenger_brier < baseline_brier
                )
                else "lightgbm"
            ),
            "note": "只比较 valid；test 指标仅记录一次，不参与选型/晋升",
        }

        gate: dict[str, Any] = {}
        if selected is not None:
            gate = dict(((results.get(selected) or {}).get("manifest") or {}).get("gate") or {})
            selected_manifest = (results.get(selected) or {}).get("manifest") or {}
            # 路径 A：test 口径（train_m1 一次性门禁）或 valid 口径任一通过即视为方向正确；
            # 泛化交给 G3 线上 shadow 验证。
            brier_gate_test = bool(gate.get("shadow_allowed"))
            valid_gate = _valid_brier_gate(selected_manifest.get("metrics_valid") or {})
            brier_gate_valid = bool(valid_gate.get("passed"))
            brier_gate = brier_gate_test or brier_gate_valid
            g2_mode = "test" if brier_gate_test else ("valid" if brier_gate_valid else "none")
            veto = (evaluations.get(selected) or {}).get("veto") or {}
            veto_gate = (
                _veto_gate(veto)
                if veto.get("n_rows")
                else {
                    "evaluated": False,
                    "passed": False,
                    "reason": "no_veto_records",
                }
            )
            gate["brier_gate_test"] = brier_gate_test
            gate["brier_gate_valid"] = brier_gate_valid
            gate["valid_gate"] = valid_gate
            gate["brier_gate"] = brier_gate
            gate["g2_mode"] = g2_mode
            gate["veto_gate"] = veto_gate
            gate["shadow_allowed"] = brier_gate and bool(veto_gate.get("passed"))
            # 开仓（block）通过后进入 G3 线上 shadow；live 仍需 shadow 验证后人工打开。
            gate["live_allowed"] = False
            gate["opening_gate"] = "pass" if gate["shadow_allowed"] else "fail"
            gate["closing_gate"] = (
                "shadow_only" if veto_gate.get("close_shadow_only") else "not_applicable"
            )
            if brier_gate and not veto_gate.get("passed"):
                gate["veto_block_reason"] = "opening_veto_gate_failed"

        wrote: list[str] = []
        if selected is not None and not dry_run:
            wrote = _copy_artifacts(workdir / selected, out_dir)
            manifest_path = out_dir / "model_manifest.json"
            _patch_manifest(manifest_path, gate=gate, policy_version=policy_version)

    report.update(
        {
            "trained": selected is not None,
            "reason": "ok" if selected is not None else "no_variant_trained",
            "selected": selected,
            "policy_version": policy_version,
            "gate": gate,
            "challenger": challenger,
            "admission": {
                "brier_gate": gate.get("brier_gate"),
                "brier_gate_test": gate.get("brier_gate_test"),
                "brier_gate_valid": gate.get("brier_gate_valid"),
                "g2_mode": gate.get("g2_mode"),
                "veto_gate": gate.get("veto_gate"),
                "opening_gate": gate.get("opening_gate"),
                "closing_gate": gate.get("closing_gate"),
                "shadow_allowed": gate.get("shadow_allowed"),
                "live_allowed": False,
            },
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
    parser.add_argument(
        "--label-mode",
        default="excess",
        choices=["raw", "excess"],
        help="excess=同期超额收益（默认，剥离行情漂移）；raw=旧绝对收益",
    )
    parser.add_argument(
        "--calibrator",
        default="platt",
        choices=["isotonic", "platt", "shrink", "none"],
        help="概率校准器；默认 platt（小样本优于等渗）",
    )
    parser.add_argument("--calibrator-shrink", type=float, default=0.7)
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
    parser.add_argument(
        "--policy-version",
        default=None,
        help="29 域事件过滤/分类口径版本（12 位 hash，变更必须重跑 G2/G3）；"
        "默认从 event_prefilter.POLICY_VERSION 自动取",
    )
    args = parser.parse_args(argv)

    samples_path = Path(args.samples)
    state_path = Path(args.state)
    report_path = Path(args.report)
    now = datetime.now(timezone.utc)
    # policy_version 默认从 event_prefilter 自动取（12 位 hash），CLI 可覆盖
    policy_version = args.policy_version
    if policy_version is None:
        try:
            from event_driven.event_prefilter import POLICY_VERSION  # noqa: PLC0415

            policy_version = POLICY_VERSION
        except ImportError:
            policy_version = None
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
            label_mode=args.label_mode,
            calibrator_kind=args.calibrator,
            calibrator_shrink=float(args.calibrator_shrink),
            policy_version=policy_version,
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
            f"live_allowed={gate.get('live_allowed')} "
            f"g2_mode={gate.get('g2_mode')} "
            f"opening={gate.get('opening_gate')} closing={gate.get('closing_gate')}"
        )
        veto_gate = gate.get("veto_gate") or {}
        if veto_gate.get("checks"):
            print(f"  veto_checks: {veto_gate['checks']}")
        stability = veto_gate.get("block_stability") or {}
        if stability:
            print(
                f"  block_stability: passed={stability.get('passed')} "
                f"consecutive={stability.get('consecutive_passed')}/"
                f"{stability.get('required_run')} blocks={stability.get('blocks')}"
            )
            for item in stability.get("per_block") or []:
                print(
                    f"    block{item.get('block')} n={item.get('n')} "
                    f"hit={item.get('hit_rate')} false={item.get('false_block_rate')} "
                    f"passed={item.get('passed')}"
                )
    if report.get("wrote"):
        print(f"  wrote: {', '.join(report['wrote'])} → {args.out}")
    if not args.dry_run:
        print(f"  report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
