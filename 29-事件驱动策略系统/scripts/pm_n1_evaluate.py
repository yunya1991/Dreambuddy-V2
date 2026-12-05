#!/usr/bin/env python3
"""N1 到期分层评测（SPEC-29 §17.9）。

输入 = N0 配对明细（`pm_proposition_report.py --out`），对每条配对：

1. 取市场结算结果（gamma `/markets/{id}` 的 `outcomePrices`）；
2. 取事件前隐含概率 `p_pre`（clob `prices-history`，事件前 7d 内最后一点）；
3. 生成标签：`outcome_label`（到期是否越阈/YES）、`expiry_return = label − p_pre`；
4. 按 `hours_to_expiry` 分 3 层（默认 7d / 30d 边界）计算 Spearman IC。

判据（SPEC §17.9 N1，2026-12-01 用户修订）：可用分层 ≥1、n≥30 且 |IC|≥0.05。
月度宏观市场到期集中在 short 分层，3 层同号结构性不可达；无可用分层时输出
`insufficient_sample`，不得视为通过。多层可用时仍披露符号一致性，仅作参考。

    python3 scripts/pm_n1_evaluate.py \
        --pairs ml_data/experiments/pm_proposition_pairs.json \
        --db ../19-数据访问层/data/dreambuddy_core.db --write-links
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DAL_ROOT = BASE_DIR.parent / "19-数据访问层"
for _path in (BASE_DIR, DAL_ROOT, BASE_DIR / "scripts"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_calibration import summarize_calibration  # noqa: E402
from event_driven.pm_proposition import utc_from_ms  # noqa: E402
from pm_proposition_report import build_link_record  # noqa: E402

GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"
DEFAULT_EDGES = (168.0, 720.0)
PRICE_LOOKBACK_S = 7 * 86400
DETAIL_FIELDS = (
    "id",
    "question",
    "closed",
    "endDate",
    "closedTime",
    "outcomePrices",
    "outcomes",
    "clobTokenIds",
    "umaResolutionStatus",
    # 规模字段：仅用于「采集时点」快照，禁止回填历史事件（PIT，见 SPEC-29 PM 多场加权共识 §1.3）
    "conditionId",
    "volume",
    "volumeNum",
    "volume24hr",
    "volume1wk",
    "volume1mo",
    "liquidity",
    "liquidityNum",
    "openInterest",
)


def _http_json(url: str, *, tries: int = 3, timeout: int = 25):
    for attempt in range(tries):
        request = urllib.request.Request(
            url, headers={"User-Agent": "dreambuddy-n1/1.0", "Accept": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(1.0 + attempt)


def bucket_for_hours(hours: float | None, edges: tuple[float, float] = DEFAULT_EDGES) -> str:
    if hours is None:
        return "unknown"
    if hours < edges[0]:
        return "short"
    if hours < edges[1]:
        return "mid"
    return "long"


def news_rule_label(
    *,
    news_action: str,
    news_value: float,
    market_action: str,
    market_value: float,
    value_hi: float | None = None,
) -> int | None:
    """用新闻实际值判定市场命题真伪（与结算结果互为交叉校验）。"""
    value = float(news_value)
    condition = float(market_value)
    if market_action == "above":
        return int(value > condition)
    if market_action == "below":
        return int(value < condition)
    if market_action == "exact":
        return int(abs(value - condition) < 1e-6)
    if market_action == "between":
        if value_hi is None:
            return None
        return int(condition <= value <= float(value_hi))
    if market_action in ("cut", "hike"):
        if news_action != market_action:
            return 0
        return int(value >= condition)
    if market_action == "hold":
        return int(news_action == "hold")
    if market_action == "print" and news_action == "print":
        return int(abs(value - condition) < 1e-9)
    return None


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = (position + end) / 2.0 + 1.0
        for index in range(position, end + 1):
            ranks[order[index]] = average
        position = end + 1
    return ranks


def spearman_ic(xs: list[float], ys: list[float]) -> float | None:
    """Spearman 秩相关；样本 <5 或任一序列无方差时返回 None（不可判定）。"""
    if len(xs) != len(ys) or len(xs) < 5:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    n = len(rx)
    mean_x, mean_y = sum(rx) / n, sum(ry) / n
    cov = sum((a - mean_x) * (b - mean_y) for a, b in zip(rx, ry, strict=True))
    var_x = sum((a - mean_x) ** 2 for a in rx)
    var_y = sum((b - mean_y) ** 2 for b in ry)
    if var_x <= 0 or var_y <= 0:
        return None
    return cov / math.sqrt(var_x * var_y)


def _detail(uid: str, cache: dict, *, refresh: bool) -> dict:
    if uid in cache and not refresh:
        return cache[uid]
    market_id = str(uid).partition(":")[2]
    data = _http_json(f"{GAMMA_API}/markets/{market_id}")
    kept = {key: data.get(key) for key in DETAIL_FIELDS}
    cache[uid] = kept
    return kept


def _history(token: str, start_ts: int, end_ts: int, cache: dict, *, refresh: bool) -> list:
    key = f"{token}:{start_ts}:{end_ts}"
    if key in cache and not refresh:
        return cache[key]
    url = (
        f"{CLOB_API}/prices-history?market={token}"
        f"&startTs={start_ts}&endTs={end_ts}&fidelity=60"
    )
    try:
        payload = _http_json(url)
        points = payload.get("history") or []
    except Exception as exc:  # 旧市场无价格历史 → 缺失而非零值
        print(f"[n1] 价格历史失败 {token[:12]}…: {exc}", file=sys.stderr)
        points = []
    cache[key] = points
    return points


def _p_pre(points: list, event_ts: int) -> tuple[float | None, float | None]:
    parsed = sorted(
        (int(point["t"]), float(point["p"]))
        for point in points
        if point.get("t") is not None and point.get("p") is not None
    )
    window = [(ts, price) for ts, price in parsed if event_ts - PRICE_LOOKBACK_S <= ts <= event_ts]
    if not window:
        return None, None
    p_pre = window[-1][1]
    baseline = [price for ts, price in window if ts <= event_ts - 86400]
    momentum = p_pre - baseline[-1] if baseline else None
    return p_pre, momentum


def _resolution(detail: dict) -> tuple[int | None, str | None]:
    prices_raw = detail.get("outcomePrices")
    try:
        prices = json.loads(prices_raw) if isinstance(prices_raw, str) else (prices_raw or [])
    except json.JSONDecodeError:
        prices = []
    if not detail.get("closed") or len(prices) < 2:
        return None, None
    label = 1 if float(prices[0]) >= 0.5 else 0
    return label, "yes" if label else "no"


def _yes_token(detail: dict) -> str | None:
    raw = detail.get("clobTokenIds")
    try:
        tokens = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except json.JSONDecodeError:
        tokens = []
    return str(tokens[0]) if tokens else None


def _bucket_stats(rows: list[dict], signal: str, label: str, min_n: int) -> dict:
    stats: dict[str, dict] = {}
    for bucket in ("short", "mid", "long", "unknown"):
        pairs = [
            row
            for row in rows
            if row["evaluation_bucket"] == bucket
            and row.get(signal) is not None
            and row.get(label) is not None
            and row.get("label_consistent") is not False
        ]
        ic = spearman_ic(
            [float(row[signal]) for row in pairs], [float(row[label]) for row in pairs]
        )
        stats[bucket] = {"n": len(pairs), "ic": None if ic is None else round(ic, 4)}
    usable = [item for item in stats.values() if item["n"] >= min_n and item["ic"] is not None]
    stats["_usable_buckets"] = len(usable)
    return stats


def n1_verdict(primary: dict, *, min_n: int, ic_min: float) -> tuple[str, list[str]]:
    """N1 判据（2026-12-01 修订）：可用分层 ≥1、n≥min_n 且 |IC|≥ic_min 即通过。"""
    usable = [
        bucket
        for bucket in ("short", "mid", "long")
        if primary[bucket]["n"] >= min_n and primary[bucket]["ic"] is not None
    ]
    if not usable:
        return "insufficient_sample", usable
    if any(abs(primary[bucket]["ic"]) >= ic_min for bucket in usable):
        return "pass", usable
    return "fail", usable


def _aligned_pairs(rows: list[dict]) -> tuple[list[float], list[float]]:
    probs: list[float] = []
    labels: list[float] = []
    for row in rows:
        prob = row.get("p_pre")
        label = row.get("outcome_label")
        if prob is None or label is None:
            continue
        probs.append(float(prob))
        labels.append(float(label))
    return probs, labels


def build_calibration(rows: list[dict], *, bins: int = 5, min_n: int = 30) -> dict:
    """N1.5 校准块：全部可用 / 标签一致 / 按 entity，附 G-CAL 门禁结论。"""
    consistent = [row for row in rows if row.get("label_consistent") is True]

    def _summary(subset: list[dict]) -> dict:
        probs, labels = _aligned_pairs(subset)
        return summarize_calibration(probs, labels, bins=bins)

    groups = {
        "all_available": _summary(rows),
        "label_consistent": _summary(consistent),
    }
    entities = sorted({row.get("entity") for row in consistent if row.get("entity")})
    by_entity = {
        entity: _summary([row for row in consistent if row.get("entity") == entity])
        for entity in entities
    }
    degraded = [f"{entity}_n_lt_{min_n}" for entity in entities if by_entity[entity]["n"] < min_n]

    qualified = next(
        ((entity, item) for entity, item in by_entity.items() if item["n"] >= 100), None
    )
    reasons: list[str] = []
    if qualified is None:
        reasons.append("no_entity_n_ge_100")
    else:
        entity, item = qualified
        if item["brier_skill"] is None or item["brier_skill"] <= 0:
            reasons.append(f"{entity}_brier_skill_le_0")
        if item["ece"] is None or item["ece"] >= 0.05:
            reasons.append(f"{entity}_ece_ge_0.05")
        slope = item["calibration_slope"]
        if slope is None or not (0.8 <= slope <= 1.2):
            reasons.append(f"{entity}_slope_out_of_bounds")

    return {
        "spec": "N1.5 calibration v0.1",
        "as_of": datetime.now(timezone.utc).isoformat(),
        "bins": bins,
        "min_group_n": min_n,
        "groups": groups,
        "by_entity": by_entity,
        "degraded": degraded,
        "gate": {
            "verdict": (
                "calibration_pass"
                if qualified is not None and not reasons
                else "calibration_not_passed"
            ),
            "reasons": reasons,
        },
    }


def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="N1 到期分层评测")
    parser.add_argument("--pairs", default="", help="N0 配对明细 JSON")
    parser.add_argument(
        "--out", default="", help="报告输出路径；默认 ml_data/experiments/pm_proposition_n1.json"
    )
    parser.add_argument(
        "--from-report", default="", help="离线模式：从既有 N1 报告读取 rows，不联网"
    )
    parser.add_argument("--calibration", action="store_true", help="附加 N1.5 校准块")
    parser.add_argument("--calibration-out", default="", help="校准块单独输出路径")
    parser.add_argument("--calibration-bins", type=int, default=5)
    parser.add_argument(
        "--market-cache",
        default=str(BASE_DIR / "ml_data/experiments/pm_n1_market_cache.json"),
    )
    parser.add_argument(
        "--price-cache", default=str(BASE_DIR / "ml_data/experiments/pm_n1_price_cache.json")
    )
    parser.add_argument("--bucket-edges", default="168,720", help="到期小时分桶边界，逗号分隔")
    parser.add_argument("--min-bucket-n", type=int, default=30)
    parser.add_argument("--ic-min", type=float, default=0.05)
    parser.add_argument("--max-markets", type=int, default=0, help="最多评估多少市场（0=全部）")
    parser.add_argument("--refresh", action="store_true", help="忽略缓存重新抓取")
    parser.add_argument("--write-links", action="store_true")
    parser.add_argument("--db", default="")
    parser.add_argument("--link-batch-id", default="")
    args = parser.parse_args(argv)

    if args.db:
        import os

        os.environ["DAL_DB_PATH"] = args.db

    edges = tuple(float(part) for part in args.bucket_edges.split(","))
    if len(edges) != 2:
        raise SystemExit("--bucket-edges 需要两个边界，例如 168,720")

    now = datetime.now(timezone.utc)
    record_pairs: list[tuple[dict, dict]] = []

    if args.from_report:
        prior = json.loads(Path(args.from_report).read_text(encoding="utf-8"))
        rows = list(prior.get("rows") or [])
        pairs = list(prior.get("pairs") or [])
        coverage = dict(prior.get("coverage") or {})
        coverage.setdefault("pairs", len(pairs))
        coverage.setdefault("missing_market", [])
        for key in (
            "detail_ok",
            "label_ok",
            "price_ok",
            "p_pre_ok",
            "label_agreement",
            "label_compared",
        ):
            coverage.setdefault(key, 0)
        unique_markets = []
        market_cache_path = price_cache_path = None
        market_cache, price_cache = {}, {}
    else:
        if not args.pairs:
            raise SystemExit("--pairs 或 --from-report 至少提供一个")
        pairs = json.loads(Path(args.pairs).read_text(encoding="utf-8"))["pairs"]
        market_cache_path = Path(args.market_cache)
        price_cache_path = Path(args.price_cache)
        market_cache = load_json(market_cache_path, {})
        price_cache = load_json(price_cache_path, {})

        unique_markets = []
        for pair in pairs:
            uid = str(pair["market"]["market_uid"])
            if uid not in unique_markets:
                unique_markets.append(uid)
        if args.max_markets:
            unique_markets = unique_markets[: args.max_markets]

        rows = []
        coverage = {
            "pairs": len(pairs),
            "markets": len(unique_markets),
            "detail_ok": 0,
            "label_ok": 0,
            "price_ok": 0,
            "p_pre_ok": 0,
            "label_agreement": 0,
            "label_compared": 0,
            "missing_market": [],
        }

    for uid in unique_markets:
        try:
            detail = _detail(uid, market_cache, refresh=args.refresh)
        except Exception as exc:
            print(f"[n1] 市场详情失败 {uid}: {exc}", file=sys.stderr)
            coverage["missing_market"].append(uid)
            continue
        coverage["detail_ok"] += 1
        label, outcome = _resolution(detail)
        token = _yes_token(detail)
        for pair in pairs:
            if str(pair["market"]["market_uid"]) != uid:
                continue
            news = pair["news"]
            event_dt = utc_from_ms(news.get("published_ms"))
            event_ts = int(event_dt.timestamp()) if event_dt else None
            p_pre = momentum = None
            if token and event_ts:
                points = _history(
                    token, event_ts - PRICE_LOOKBACK_S, event_ts, price_cache, refresh=args.refresh
                )
                p_pre, momentum = _p_pre(points, event_ts)
                if points:
                    coverage["price_ok"] += 1
            if label is not None:
                coverage["label_ok"] += 1
            if p_pre is not None:
                coverage["p_pre_ok"] += 1

            rule_label = news_rule_label(
                news_action=news["action"],
                news_value=news["value"],
                market_action=pair["market"]["action"],
                market_value=pair["market"]["value"],
                value_hi=pair["market"].get("value_hi"),
            )
            if label is not None and rule_label is not None:
                coverage["label_compared"] += 1
                coverage["label_agreement"] += int(label == rule_label)

            close_raw = pair["market"].get("close_time")
            hours = pair["market"].get("hours_to_expiry")
            if hours is None and close_raw and event_dt is not None:
                close_dt = datetime.fromisoformat(str(close_raw).replace("Z", "+00:00"))
                hours = round((close_dt - event_dt).total_seconds() / 3600.0, 3)
            row = {
                "market_uid": uid,
                "entity": news["entity"],
                "news_title": news.get("title"),
                "news_published_ms": news.get("published_ms"),
                "hours_to_expiry": hours,
                "evaluation_bucket": bucket_for_hours(
                    None if hours is None else float(hours), edges
                ),
                "outcome_label": label,
                "news_rule_label": rule_label,
                "label_consistent": (
                    None if (label is None or rule_label is None) else bool(label == rule_label)
                ),
                "resolution_outcome": outcome,
                "p_pre": None if p_pre is None else round(p_pre, 6),
                "pm_mom_24h": None if momentum is None else round(momentum, 6),
                "expiry_return": (
                    None if (label is None or p_pre is None) else round(label - p_pre, 6)
                ),
            }
            rows.append(row)
            record_pairs.append((row, pair))

    signals = ("p_pre", "pm_mom_24h")
    labels = ("outcome_label", "expiry_return")
    stats = {
        f"{signal}~{label}": _bucket_stats(rows, signal, label, args.min_bucket_n)
        for signal in signals
        for label in labels
    }
    primary = stats["p_pre~outcome_label"]
    qualified = {
        bucket: item
        for bucket, item in primary.items()
        if bucket in ("short", "mid", "long")
        and item["n"] >= args.min_bucket_n
        and item["ic"] is not None
        and abs(item["ic"]) >= args.ic_min
    }
    same_sign = {bucket: item for bucket, item in qualified.items() if item["ic"] > 0}
    opposite = {bucket: item for bucket, item in qualified.items() if item["ic"] < 0}
    coverage["label_agreement_rate"] = (
        round(coverage["label_agreement"] / coverage["label_compared"], 4)
        if coverage["label_compared"]
        else None
    )

    # 2026-12-01 用户确认的 N1 新判据：可用分层 ≥1、n≥30 且 |IC|≥0.05 即通过。
    # 月度宏观市场到期集中在 short 分层，3 层同号在结构上不可达；
    # 多层可用时仍披露符号一致性，但不再作为通过条件。
    verdict, usable_buckets = n1_verdict(primary, min_n=args.min_bucket_n, ic_min=args.ic_min)

    report = {
        "as_of": now.isoformat(),
        "spec": "SPEC-29 §17.9 N1（2026-12-01 修订）：可用分层 ≥1、n≥30 且 |IC|≥0.05",
        "bucket_edges_hours": list(edges),
        "min_bucket_n": args.min_bucket_n,
        "ic_min": args.ic_min,
        "coverage": coverage,
        "bucket_stats": stats,
        "usable_buckets": usable_buckets,
        "qualified_buckets": sorted(qualified),
        "sign_consistency": {"positive": sorted(same_sign), "negative": sorted(opposite)},
        "verdict": verdict,
        "rows": rows,
        "pairs": pairs,
    }
    calibration = None
    if args.calibration or args.calibration_out:
        calibration = build_calibration(rows, bins=args.calibration_bins, min_n=args.min_bucket_n)
        report["calibration"] = calibration
        if args.calibration_out:
            calib_path = Path(args.calibration_out)
            calib_path.parent.mkdir(parents=True, exist_ok=True)
            calib_path.write_text(
                json.dumps(calibration, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )

    out_path = args.out or (
        "" if args.from_report else str(BASE_DIR / "ml_data/experiments/pm_proposition_n1.json")
    )
    if out_path:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
    if market_cache_path is not None:
        market_cache_path.write_text(json.dumps(market_cache, ensure_ascii=False), encoding="utf-8")
    if price_cache_path is not None:
        price_cache_path.write_text(json.dumps(price_cache, ensure_ascii=False), encoding="utf-8")
    summary: dict = {
        "coverage": coverage,
        "bucket_stats": stats,
        "usable_buckets": usable_buckets,
        "qualified_buckets": sorted(qualified),
        "verdict": verdict,
    }
    if calibration is not None:
        summary["calibration_gate"] = calibration["gate"]
        summary["calibration_groups"] = {
            name: {
                key: item[key]
                for key in (
                    "n",
                    "base_rate",
                    "mean_p",
                    "brier",
                    "brier_skill",
                    "ece",
                    "accuracy",
                    "majority_accuracy",
                    "calibration_slope",
                )
            }
            for name, item in {**calibration["groups"], **calibration["by_entity"]}.items()
        }
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    if args.write_links:
        if not args.db:
            print("[n1] --write-links 需要 --db", file=sys.stderr)
            return 2
        from dreambuddy_dal import get_prediction_market_repo

        repo = get_prediction_market_repo()
        records = []
        for row, pair in record_pairs:
            records.append(
                build_link_record(
                    pair,
                    outcome_label=row["outcome_label"],
                    news_rule_label=row["news_rule_label"],
                    resolution_outcome=row["resolution_outcome"],
                    p_pre=None if row["p_pre"] is None else Decimal(str(row["p_pre"])),
                    pm_mom_24h=(
                        None if row["pm_mom_24h"] is None else Decimal(str(row["pm_mom_24h"]))
                    ),
                    expiry_return=(
                        None if row["expiry_return"] is None else Decimal(str(row["expiry_return"]))
                    ),
                    evaluation_bucket=row["evaluation_bucket"],
                )
            )
        batch_id = args.link_batch_id or f"n1-{now:%Y%m%dT%H%M%S}"
        result = repo.upsert_proposition_links(records, batch_id=batch_id)
        print(f"[n1] pm_proposition_link written={result.written_count} batch={batch_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
