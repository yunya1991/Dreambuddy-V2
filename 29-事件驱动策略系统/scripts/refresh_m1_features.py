#!/usr/bin/env python3
"""refresh_m1_features — 低频预热 M1 在线特征快照（SPEC-29 §5.7 / §10 P2-2）。

背景：gate 每 60s 跑一次，若在 tick 内现算 54 证据包会拖慢门禁。本脚本作为
systemd timer（15~30min）低频任务，把「当前时点」的 33 维特征中 31 个可预热
维度算好并原子写 ``runtime/m1_features.json``；gate 侧 ``light_model`` 只读快照，
缺失/过期再回退价格现算。

快照内容（每桶 18 维，matrix_score 与 xs_dispersion 依赖当次 targets，由 gate 现算）：
    * stat_score / stat_usable / zscore — 历史同类事件 forward_return + 滚动 z；
    * event_type_code / sub_type_code / asset_class_code — 复用训练 vocab 编码；
    * vol20 / mom20 / ma_dist / dd60 — 价格尾部窗口；
    * ev_*（8 维）— ``EvidenceFeatureBuilder``（54 证据包，FAIL-OPEN 取 0）。

硬约束：
    * 严格 as_of：历史事件与价格都截断在 now 之前，禁止未来数据；
    * 54 不可用 / 任意单桶异常 → 该桶特征取 0 并计入 missing，不伪造；
    * 原子写（.tmp + os.replace），gate 侧永远读到完整 JSON；
    * 统计基线只用「前瞻窗口已走完」的历史事件，避免用未实现收益。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.abc_sample_builder import (  # noqa: E402
    ZSCORE_WINDOW,
    dedup_events,
    forward_return,
    history_stats,
    parse_ts,
    trailing_features,
    trailing_zscore,
)
from event_driven.event_asset_matrix import (  # noqa: E402
    canonical_event_type,
    infer_sub_type,
)
from event_driven.evidence_features import EVIDENCE_FEATURE_NAMES  # noqa: E402
from event_driven.m1_model import FEATURE_NAMES  # noqa: E402
from event_driven.micro_features import MICRO_FEATURE_NAMES  # noqa: E402
from event_driven.stat_baseline import compute_stat_score  # noqa: E402

__all__ = [
    "HORIZON_HOURS",
    "SNAPSHOT_SCHEMA",
    "build_snapshot",
    "default_snapshot_path",
    "load_events",
    "load_vocab",
    "main",
    "write_snapshot",
]

SNAPSHOT_SCHEMA = "m1_features.2"
HORIZON_HOURS: dict[str, float] = {"24h": 24.0, "4h": 4.0}

DIGEST_PATH = PROJECT_ROOT / "39-金融语义蒸馏系统" / "news_digest.json"
ARCHIVE_PATH = PROJECT_ROOT / "18-数据获取中心" / "backfill" / "newsflash_history.archive.jsonl.gz"
DEFAULT_MODEL_DIRS: dict[str, Path] = {"24h": BASE_DIR / "models", "4h": BASE_DIR / "models_4h"}

# 快照不预热这两维：matrix_score 随当次 target 方向/强度变化，xs_dispersion
# 随当次受影响桶集合变化，二者由 light_model 现算。
DYNAMIC_FEATURES: tuple[str, ...] = ("matrix_score", "xs_dispersion")
SNAPSHOT_FEATURES: tuple[str, ...] = tuple(
    name for name in FEATURE_NAMES if name not in DYNAMIC_FEATURES
)

# (bucket, t0, event_type, prior_event_dates) → 8 维 ev_* 特征
EvidenceProvider = Callable[[str, datetime, str, Sequence[str]], Mapping[str, float]]


def _horizon_hours(horizon: str) -> float:
    key = str(horizon or "24h").strip().lower()
    if key in HORIZON_HOURS:
        return HORIZON_HOURS[key]
    try:
        return float(key.rstrip("h"))
    except ValueError:
        return HORIZON_HOURS["24h"]


def default_snapshot_path(horizon: str = "24h") -> Path:
    suffix = "" if str(horizon) == "24h" else f"_{horizon}"
    return BASE_DIR / "runtime" / f"m1_features{suffix}.json"


def _load_news_items(path: Path) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload
    return [item for item in (items or []) if isinstance(item, dict)]


def _load_archive_items(path: Path) -> list[dict]:
    import gzip

    from event_driven.shadow_replay import adapt_archive_row

    items: list[dict] = []
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except ValueError:
                continue
            adapted = adapt_archive_row(row)
            if adapted is not None:
                items.append(adapted)
    return items


def load_events(
    digest_path: Path = DIGEST_PATH,
    archive_path: Path = ARCHIVE_PATH,
) -> list[dict]:
    """18 归档 + 39 digest 合并去重，返回按时间升序的宏观事件。"""
    items: list[dict] = []
    if Path(digest_path).is_file():
        items.extend(_load_news_items(Path(digest_path)))
    if Path(archive_path).is_file():
        items.extend(_load_archive_items(Path(archive_path)))
    return dedup_events(items)


def load_vocab(model_dir: Path | None) -> dict[str, dict[str, int]]:
    """读取训练 vocab；缺失/损坏 → {}（编码按 0 处理并计入 missing）。"""
    target = Path(model_dir) if model_dir else DEFAULT_MODEL_DIRS["24h"]
    path = target / "model_vocab.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return raw if isinstance(raw, dict) else {}


def _event_context(events: Sequence[Mapping[str, Any]], moment: datetime) -> tuple[str, str]:
    """取 now 之前最近一个事件作为当前事件上下文（类型/子类型）。"""
    for event in reversed(list(events or [])):
        stamp = parse_ts(event.get("ts"))
        if stamp is None or stamp > moment:
            continue
        title = str(event.get("title") or "")
        event_type = canonical_event_type(str(event.get("event_type") or ""), title=title or None)
        return event_type, str(infer_sub_type(event_type, title) or "")
    return "", ""


def _prior_by_type(
    events: Sequence[Mapping[str, Any]], moment: datetime
) -> dict[str, list[datetime]]:
    prior: dict[str, list[datetime]] = defaultdict(list)
    for event in events or []:
        stamp = parse_ts(event.get("ts"))
        if stamp is None or stamp >= moment:
            continue
        prior[str(event.get("event_type") or "")].append(stamp)
    for moments in prior.values():
        moments.sort()
    return prior


def _default_evidence_provider(
    series_by_bucket: Mapping[str, Sequence[tuple[datetime, float]]],
) -> EvidenceProvider:
    from event_driven.evidence_features import EvidenceFeatureBuilder  # noqa: PLC0415

    builder = EvidenceFeatureBuilder(series_by_bucket)

    def provider(
        bucket: str,
        t0: datetime,
        event_type: str,
        prior_event_dates: Sequence[str],
    ) -> Mapping[str, float]:
        return builder.features(
            bucket, t0, event_type=event_type, prior_event_dates=prior_event_dates
        )

    return provider


def _bucket_features(
    bucket: str,
    series: Sequence[tuple[datetime, float]],
    *,
    moment: datetime,
    horizon_hours: float,
    event_type: str,
    sub_type: str,
    prior_dates: Sequence[str],
    prior_moments: Sequence[datetime],
    vocab: Mapping[str, Mapping[str, int]],
    evidence_provider: EvidenceProvider,
    micro_provider: Any = None,
) -> dict[str, Any]:
    """单桶 18 维快照特征 + provided/missing + 诊断。"""
    price = trailing_features(series, moment) or {}
    zscore = trailing_zscore(series, moment, ZSCORE_WINDOW)

    # 统计基线：只用前瞻窗口已走完的历史同类事件收益
    realized: list[float] = []
    for stamp in prior_moments:
        if stamp + timedelta(hours=horizon_hours) > moment:
            continue
        value = forward_return(series, stamp, horizon_hours)
        if value is not None:
            realized.append(value)
    stats = history_stats(realized)

    evidence: list[dict[str, Any]] = []
    if stats is not None:
        evidence.append({"capability_id": "event_study", "value": stats[0]})
        evidence.append({"capability_id": "event_car_significance", "value": stats[1]})
    if zscore is None:
        evidence.append({"capability_id": "zscore", "degraded": True})
    else:
        evidence.append({"capability_id": "zscore", "value": zscore})
    stat = compute_stat_score(evidence, asset_class=bucket)
    stat["history_n"] = len(realized)

    try:
        ev_features = dict(evidence_provider(bucket, moment, event_type, list(prior_dates)) or {})
    except Exception:  # noqa: BLE001 — 54/证据不可用不得阻塞快照
        ev_features = {}

    features: dict[str, float] = {}
    provided: set[str] = set()

    features["stat_score"] = float(stat.get("score") or 0.0)
    provided.add("stat_score")
    features["stat_usable"] = 1.0 if stat.get("usable") else 0.0
    provided.add("stat_usable")
    features["zscore"] = float(zscore) if zscore is not None else 0.0
    if zscore is not None:
        provided.add("zscore")

    for name, source, key in (
        ("event_type_code", vocab.get("event_type") or {}, event_type),
        ("sub_type_code", vocab.get("sub_type") or {}, sub_type),
        ("asset_class_code", vocab.get("asset_class") or {}, bucket),
    ):
        code = source.get(str(key)) if isinstance(source, Mapping) else None
        if code is None:
            features[name] = 0.0
        else:
            features[name] = float(code)
            provided.add(name)

    for name in ("vol20", "mom20", "ma_dist", "dd60"):
        if name in price:
            features[name] = float(price[name] or 0.0)
            provided.add(name)
        else:
            features[name] = 0.0

    for name in EVIDENCE_FEATURE_NAMES:
        value = ev_features.get(name)
        if value is None:
            features[name] = 0.0
            continue
        features[name] = float(value)
        # ev_usable_n 是可用条数（恒为真实信号）；其余 ev_* 用非 0 视作已提供
        if name == "ev_usable_n" or float(value) != 0.0:
            provided.add(name)

    if micro_provider is not None:
        try:
            micro_values, micro_provided = micro_provider.features_with_provenance(
                bucket, moment, prior_event_moments=prior_moments
            )
        except Exception:  # noqa: BLE001 — 微观特征不可用不得阻塞快照
            micro_values, micro_provided = {}, set()
        for name in MICRO_FEATURE_NAMES:
            value = micro_values.get(name)
            if value is None:
                features[name] = 0.0
                continue
            features[name] = float(value)
            if name in micro_provided or name == "mv_available_n":
                provided.add(name)
    else:
        for name in MICRO_FEATURE_NAMES:
            features[name] = 0.0

    usable_n = float(ev_features.get("ev_usable_n") or 0.0)
    return {
        "features": {name: round(float(value), 8) for name, value in features.items()},
        "provided": sorted(provided),
        "missing": [name for name in SNAPSHOT_FEATURES if name not in provided],
        "stat": {
            "score": stat.get("score"),
            "usable": bool(stat.get("usable")),
            "degraded": bool(stat.get("degraded")),
            "history_n": int(stat.get("history_n") or 0),
            "components": dict(stat.get("components") or {}),
        },
        "evidence": {
            "usable_n": usable_n,
            "available": usable_n > 0,
            "capabilities": len(EVIDENCE_FEATURE_NAMES) - 1,
        },
    }


def build_snapshot(
    series_by_bucket: Mapping[str, Sequence[tuple[datetime, float]]],
    events: Sequence[Mapping[str, Any]],
    *,
    horizon: str = "24h",
    now: datetime | None = None,
    vocab: Mapping[str, Mapping[str, int]] | None = None,
    evidence_provider: EvidenceProvider | None = None,
    micro_provider: Any = None,
    price_missing: Iterable[str] = (),
    model_dir: Path | None = None,
) -> dict:
    """构建快照字典（不落盘）。``evidence_provider`` 可注入，便于测试。"""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    horizon_key = str(horizon or "24h")
    hours = _horizon_hours(horizon_key)

    ordered = [event for event in events or [] if isinstance(event, Mapping)]
    ordered.sort(key=lambda item: str(item.get("ts") or ""))
    event_type, sub_type = _event_context(ordered, moment)
    prior = _prior_by_type(ordered, moment)
    prior_dates = [stamp.date().isoformat() for stamp in prior.get(event_type, [])]
    prior_moments = list(prior.get(event_type, []))

    provider = evidence_provider or _default_evidence_provider(series_by_bucket)
    maps = vocab if isinstance(vocab, Mapping) else {}

    buckets: dict[str, dict[str, Any]] = {}
    for bucket, series in sorted((series_by_bucket or {}).items()):
        if not series:
            continue
        buckets[str(bucket)] = _bucket_features(
            str(bucket),
            series,
            moment=moment,
            horizon_hours=hours,
            event_type=event_type,
            sub_type=sub_type,
            prior_dates=prior_dates,
            prior_moments=prior_moments,
            vocab=maps,
            evidence_provider=provider,
            micro_provider=micro_provider,
        )

    total = len(SNAPSHOT_FEATURES) * len(buckets)
    provided_total = sum(
        len(set(item["provided"]) & set(SNAPSHOT_FEATURES)) for item in buckets.values()
    )
    return {
        "schema": SNAPSHOT_SCHEMA,
        "as_of": moment.isoformat(),
        "horizon": horizon_key,
        "model_dir": str(model_dir) if model_dir else None,
        "event_context": {
            "event_type": event_type,
            "sub_type": sub_type,
            "events_total": len(ordered),
            "prior_events": len(prior_dates),
        },
        "buckets": buckets,
        "price_missing_buckets": sorted(str(item) for item in (price_missing or ())),
        "coverage": {
            "snapshot_features": len(SNAPSHOT_FEATURES),
            "buckets": len(buckets),
            "provided_mean": round(provided_total / total, 4) if total else 0.0,
        },
    }


def write_snapshot(snapshot: Mapping[str, Any], path: str | os.PathLike[str]) -> str:
    """原子写快照（.tmp + os.replace），返回路径。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(dict(snapshot), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return str(target)


def _load_price_series() -> tuple[dict[str, list], list[str]]:
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from shadow_replay import load_price_series  # noqa: PLC0415

    return load_price_series()


def _load_ohlcv_series() -> tuple[dict[str, list], list[str]]:
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from shadow_replay import load_ohlcv_series  # noqa: PLC0415

    return load_ohlcv_series()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 M1 在线特征快照预热")
    parser.add_argument("--horizon", default="24h", choices=["24h", "4h"], help="标签周期")
    parser.add_argument("--model-dir", default=None, help="模型目录（取 vocab）")
    parser.add_argument("--out", default=None, help="快照输出路径")
    parser.add_argument("--digest", default=str(DIGEST_PATH), help="39 news_digest.json")
    parser.add_argument("--archive", default=str(ARCHIVE_PATH), help="18 归档 gz")
    parser.add_argument("--as-of", default=None, help="快照时点 ISO（默认当前 UTC）")
    parser.add_argument(
        "--no-evidence",
        action="store_true",
        help="跳过 54 证据包（快速模式，ev_* 记 0 并计入 missing）",
    )
    parser.add_argument(
        "--no-micro",
        action="store_true",
        help="跳过微观特征（快速模式，mv_* 记 0 并计入 missing）",
    )
    args = parser.parse_args(argv)

    moment = parse_ts(args.as_of) if args.as_of else datetime.now(timezone.utc)
    if moment is None:
        print(f"[ERROR] --as-of 无法解析：{args.as_of}", file=sys.stderr)
        return 2

    model_dir = (
        Path(args.model_dir)
        if args.model_dir
        else DEFAULT_MODEL_DIRS.get(args.horizon, DEFAULT_MODEL_DIRS["24h"])
    )
    out_path = Path(args.out) if args.out else default_snapshot_path(args.horizon)

    try:
        series_by_bucket, price_missing = _load_price_series()
    except Exception as exc:  # noqa: BLE001 — 取价失败仍写空快照，gate 侧会回退
        print(f"[WARN] 价格加载失败：{exc}", file=sys.stderr)
        series_by_bucket, price_missing = {}, []

    events = load_events(Path(args.digest), Path(args.archive))
    vocab = load_vocab(model_dir)

    micro_provider = None
    if not args.no_micro:
        from event_driven.micro_features import (  # noqa: PLC0415
            MicroFeatureBuilder,
            load_aux_series,
        )

        try:
            ohlcv_by_bucket, _ = _load_ohlcv_series()
        except Exception as exc:  # noqa: BLE001 — 取不到 OHLCV 仍写中性特征
            print(f"[WARN] OHLCV 加载失败：{exc}", file=sys.stderr)
            ohlcv_by_bucket = {}
        micro_provider = MicroFeatureBuilder(ohlcv_by_bucket, aux=load_aux_series())

    snapshot = build_snapshot(
        series_by_bucket,
        events,
        horizon=args.horizon,
        now=moment,
        vocab=vocab,
        evidence_provider=None if not args.no_evidence else (lambda *a, **k: {}),
        micro_provider=micro_provider,
        price_missing=price_missing,
        model_dir=model_dir,
    )
    written = write_snapshot(snapshot, out_path)
    print(
        json.dumps(
            {
                "out": written,
                "as_of": snapshot["as_of"],
                "horizon": snapshot["horizon"],
                "event_type": snapshot["event_context"]["event_type"],
                "bucket_n": len(snapshot["buckets"]),
                "coverage": snapshot["coverage"],
                "price_missing": snapshot["price_missing_buckets"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
