#!/usr/bin/env python3
"""N0 配对率报告：新闻命题 × 预测市场命题（SPEC-29 §17.9）。

输入：18 快讯语料（明文 jsonl 或 gz）+ 19 `pm_markets`（经 DAL 只读）。
输出：命题抽取量、双侧配对率、以及配对明细（供人工抽检准确率）。

    python3 scripts/pm_proposition_report.py \
        --news ../18-数据获取中心/backfill/newsflash_history.jsonl \
        --db ../19-数据访问层/data/dreambuddy_core.db \
        --out ml_data/experiments/pm_proposition_pairs.json
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DAL_ROOT = BASE_DIR.parent / "19-数据访问层"
for _path in (BASE_DIR, DAL_ROOT):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_proposition import (  # noqa: E402
    Proposition,
    extract_market_proposition,
    extract_news_propositions,
    match_score,
    utc_from_ms,
)

MATCH_MIN = 0.8


def _iter_news(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def _load_markets(as_of: datetime):
    from dreambuddy_dal import get_prediction_market_repo
    from dreambuddy_dal.models.prediction_market import MarketViewQuery

    repo = get_prediction_market_repo()
    return list(repo.load_market_view(MarketViewQuery(as_of=as_of)).items)


def _gamma_markets(terms: list[str], per_type: int = 8) -> list[dict]:
    """从 Polymarket gamma 公共接口取同命题市场（事件→市场两级）。"""
    import time
    import urllib.parse
    import urllib.request

    def get(url: str, tries: int = 3):
        for attempt in range(tries):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "dreambuddy-n0/1.0"})
                with urllib.request.urlopen(req, timeout=25) as resp:
                    return json.load(resp)
            except Exception:
                if attempt == tries - 1:
                    raise
                time.sleep(1.5)

    out: list[dict] = []
    for term in terms:
        try:
            data = get(
                "https://gamma-api.polymarket.com/public-search?"
                f"q={urllib.parse.quote(term)}&limit_per_type={per_type}"
            )
        except Exception as exc:
            print(f"[gamma] 搜索失败 {term}: {exc}", file=sys.stderr)
            continue
        for event in (data.get("events") or [])[:per_type]:
            event_id = event.get("id")
            if not event_id:
                continue
            try:
                detail = get(f"https://gamma-api.polymarket.com/events/{event_id}")
            except Exception as exc:
                print(f"[gamma] 事件 {event_id} 拉取失败: {exc}", file=sys.stderr)
                continue
            for market in detail.get("markets") or []:
                out.append(
                    {
                        "market_uid": f"polymarket:{market.get('id')}",
                        "question": market.get("question"),
                        "event_title": detail.get("title"),
                        "close_time": market.get("endDate"),
                    }
                )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="N0 命题级配对率报告")
    parser.add_argument("--news", required=True)
    parser.add_argument("--db", default="")
    parser.add_argument("--markets-json", default="", help="可选：直接用 JSON 市场清单代替 DAL")
    parser.add_argument(
        "--gamma-terms",
        default="",
        help="可选：逗号分隔的 gamma 搜索词（如 'Fed decision,Core CPI,jobs added'），直接触网取市场",
    )
    parser.add_argument("--limit", type=int, default=0, help="最多扫描多少条新闻（0=全部）")
    parser.add_argument(
        "--out", default=str(BASE_DIR / "ml_data/experiments/pm_proposition_pairs.json")
    )
    args = parser.parse_args(argv)

    if args.db:
        import os

        os.environ["DAL_DB_PATH"] = args.db

    now = datetime.now(timezone.utc)
    news_props: list[dict] = []
    scanned = 0
    for row in _iter_news(Path(args.news)):
        scanned += 1
        if args.limit and scanned > args.limit:
            break
        title = str(row.get("title") or "")
        published = utc_from_ms(row.get("published_ms"))
        for prop in extract_news_propositions(title, published=published):
            news_props.append(
                {
                    "entity": prop.entity,
                    "action": prop.action,
                    "value": prop.value,
                    "period": prop.period,
                    "kind": prop.kind,
                    "title": title,
                    "published_ms": row.get("published_ms"),
                }
            )

    if args.gamma_terms:
        terms = [term.strip() for term in args.gamma_terms.split(",") if term.strip()]
        markets = _gamma_markets(terms)
        print(f"[gamma] 拉到市场 {len(markets)} 个（搜索词 {len(terms)} 个）")
    elif args.markets_json:
        markets = json.loads(Path(args.markets_json).read_text(encoding="utf-8"))
    else:
        markets = []
        for item in _load_markets(now):
            close = getattr(item, "close_time", None)
            markets.append(
                {
                    "market_uid": item.market_uid,
                    "question": item.question,
                    "close_time": close.isoformat() if close else None,
                }
            )

    market_props: list[dict] = []
    for market in markets:
        close = market.get("close_time")
        close_dt = None
        if close:
            close_dt = datetime.fromisoformat(str(close).replace("Z", "+00:00"))
        text = " ".join(str(market.get(key) or "") for key in ("question", "event_title"))
        for prop in extract_market_proposition(text, close_time=close_dt):
            market_props.append(
                {
                    "market_uid": market.get("market_uid"),
                    "question": market.get("question"),
                    "event_title": market.get("event_title"),
                    "entity": prop.entity,
                    "action": prop.action,
                    "value": prop.value,
                    "value_hi": prop.value_hi,
                    "period": prop.period,
                    "kind": prop.kind,
                    "prop": prop,
                }
            )

    pairs: list[dict] = []
    matched_markets: set[int] = set()
    matched_news: set[int] = set()
    for mi, mprop in enumerate(market_props):
        best = None
        for ni, nprop in enumerate(news_props):
            if nprop["entity"] != mprop["entity"]:
                continue
            score = match_score(
                Proposition(
                    nprop["entity"], nprop["action"], nprop["value"], nprop["period"], nprop["kind"]
                ),
                mprop["prop"],
            )
            if score >= MATCH_MIN and (best is None or score > best[0]):
                best = (score, ni)
        if best:
            score, ni = best
            matched_markets.add(mi)
            matched_news.add(ni)
            pairs.append(
                {
                    "score": score,
                    "market": {k: v for k, v in mprop.items() if k != "prop"},
                    "news": news_props[ni],
                }
            )

    report = {
        "as_of": now.isoformat(),
        "news_rows_scanned": scanned,
        "news_propositions": len(news_props),
        "news_by_entity": dict(Counter(p["entity"] for p in news_props)),
        "market_propositions": len(market_props),
        "market_by_entity": dict(Counter(p["entity"] for p in market_props)),
        "markets_with_match": len(matched_markets),
        "news_with_match": len(matched_news),
        "market_pairing_rate": (
            round(len(matched_markets) / len(market_props), 4) if market_props else None
        ),
        "news_pairing_rate": round(len(matched_news) / len(news_props), 4) if news_props else None,
        "pairs": pairs,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(
        json.dumps({k: v for k, v in report.items() if k != "pairs"}, ensure_ascii=False, indent=2)
    )
    print(f"[n0] pairs={len(pairs)} → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
