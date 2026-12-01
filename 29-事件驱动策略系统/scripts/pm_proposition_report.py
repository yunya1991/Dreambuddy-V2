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
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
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


GAMMA_API = "https://gamma-api.polymarket.com"
# 只保留宏观命题相关标题，避免把体育/政治市场带进配对
ECON_EVENT_TITLE = re.compile(
    r"cpi|inflation|fed\b|fomc|interest rate|rate (cut|hike|decision)|"
    r"jobs|payroll|nonfarm|unemploy",
    re.I,
)


def _gamma_get(url: str, tries: int = 3, timeout: int = 25):
    import time
    import urllib.request

    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dreambuddy-n0/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(1.5 + attempt)


def _event_markets(event: dict, event_title: str | None = None) -> list[dict]:
    """优先用事件自带 markets；为空时再拉详情，统一成报告所需结构。"""
    market_items = event.get("markets") or []
    if not market_items and event.get("id"):
        detail = _gamma_get(f"{GAMMA_API}/events/{event['id']}")
        market_items = detail.get("markets") or []
        event_title = detail.get("title") or event_title
    out: list[dict] = []
    for market in market_items or []:
        if not market.get("id"):
            continue
        out.append(
            {
                "market_uid": f"polymarket:{market.get('id')}",
                "question": market.get("question"),
                "group_item_title": market.get("groupItemTitle"),
                "event_title": event_title or event.get("title"),
                "close_time": market.get("endDate"),
            }
        )
    return out


def _gamma_markets(terms: list[str], per_type: int = 20) -> list[dict]:
    """gamma 搜索（以当前开放市场为主）。"""
    import urllib.parse

    out: list[dict] = []
    for term in terms:
        try:
            data = _gamma_get(
                f"{GAMMA_API}/public-search?q={urllib.parse.quote(term)}"
                f"&limit_per_type={per_type}"
            )
        except Exception as exc:
            print(f"[gamma] 搜索失败 {term}: {exc}", file=sys.stderr)
            continue
        for event in (data.get("events") or [])[:per_type]:
            try:
                out.extend(_event_markets(event))
            except Exception as exc:
                print(f"[gamma] 事件 {event.get('id')} 拉取失败: {exc}", file=sys.stderr)
    return out


def _month_windows(start: str, end: str):
    year, month = (int(part) for part in start.split("-"))
    end_year, end_month = (int(part) for part in end.split("-"))
    while (year, month) <= (end_year, end_month):
        first = date(year, month, 1)
        last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
        yield first.isoformat(), last.isoformat()
        month += 1
        if month == 13:
            year, month = year + 1, 1


MACRO_TAGS = ("100328", "102000")  # gamma: economy + macro-indicators


def _gamma_closed_markets(
    *,
    start: str,
    end: str,
    tags: tuple[str, ...] = MACRO_TAGS,
    page_size: int = 100,
    max_pages: int = 3,
):
    """按宏观标签 + 月份窗口分页拉已结算市场，覆盖新闻历史区间。"""
    out: list[dict] = []
    for tag in tags:
        for first, last in _month_windows(start, end):
            for page in range(max_pages):
                url = (
                    f"{GAMMA_API}/markets?closed=true&tag_id={tag}"
                    f"&limit={page_size}&offset={page * page_size}"
                    f"&end_date_min={first}T00:00:00Z&end_date_max={last}T23:59:59Z"
                    "&order=endDate&ascending=true"
                )
                try:
                    data = _gamma_get(url)
                except Exception as exc:
                    print(f"[gamma] 标签 {tag} {first} 第 {page} 页失败: {exc}", file=sys.stderr)
                    break
                items = data if isinstance(data, list) else data.get("data") or []
                if not items:
                    break
                for market in items:
                    text = " ".join(
                        str(market.get(key) or "") for key in ("question", "groupItemTitle", "slug")
                    )
                    if not market.get("id") or not ECON_EVENT_TITLE.search(text):
                        continue
                    events = market.get("events") or []
                    out.append(
                        {
                            "market_uid": f"polymarket:{market.get('id')}",
                            "question": market.get("question"),
                            "group_item_title": market.get("groupItemTitle"),
                            "event_title": (
                                events[0].get("title") if events else market.get("groupItemTitle")
                            ),
                            "close_time": market.get("endDate"),
                        }
                    )
                if len(items) < page_size:
                    break
    return out


def _dedupe_markets(markets: list[dict]) -> list[dict]:
    """按 market_uid 去重；后到的非空字段覆盖旧值，便于增量补齐 groupItemTitle。"""
    merged: dict[str, dict] = {}
    for market in markets:
        uid = str(market.get("market_uid") or "")
        if not uid:
            continue
        existing = merged.get(uid)
        if existing is None:
            merged[uid] = dict(market)
            continue
        for key, value in market.items():
            if value not in (None, ""):
                existing[key] = value
    return list(merged.values())


def _decimal_or_none(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _parse_close_time(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def build_link_record(pair: dict, *, now: datetime | None = None, **override):
    """把一条 N0 配对明细转成 `PropositionLinkRecord`（N1 字段可经 override 注入）。"""
    from dreambuddy_dal.models.prediction_market import PropositionLinkRecord

    market, news = pair["market"], pair["news"]
    venue, _, source_market_id = str(market["market_uid"]).partition(":")
    event_time = utc_from_ms(news.get("published_ms"))
    close_dt = _parse_close_time(market.get("close_time"))
    hours = None
    if close_dt is not None and event_time is not None:
        hours = round((close_dt - event_time).total_seconds() / 3600.0, 3)
    received = now or datetime.now(timezone.utc)
    known_at = max((item for item in (event_time, close_dt) if item is not None), default=received)
    natural = "|".join(
        [
            str(market["market_uid"]),
            news["entity"],
            news["action"],
            str(news["value"]),
            news.get("period") or "",
            market.get("kind") or news.get("kind") or "",
            str(news.get("published_ms") or ""),
            str(news.get("title") or ""),
        ]
    )
    digest = hashlib.sha256(natural.encode("utf-8")).hexdigest()
    fields = {
        "venue": venue,
        "source_market_id": source_market_id,
        "entity": news["entity"],
        "news_action": news["action"],
        "news_value": Decimal(str(news["value"])),
        "market_action": market["action"],
        "market_value": Decimal(str(market["value"])),
        "match_score": Decimal(str(pair["score"])),
        "received_at": received,
        "available_at": known_at,
        "news_period": news.get("period") or "",
        "market_period": market.get("period") or "",
        "kind": market.get("kind") or news.get("kind") or "",
        "news_title": str(news.get("title") or ""),
        "news_published_at": event_time,
        "event_time": event_time,
        "market_question": str(market.get("question") or ""),
        "event_title": str(market.get("event_title") or ""),
        "group_item_title": str(market.get("group_item_title") or ""),
        "market_value_hi": _decimal_or_none(market.get("value_hi")),
        "close_time": close_dt,
        "hours_to_expiry": hours,
        "dedupe_key": f"pm-prop:{market['market_uid']}:{digest[:16]}",
        "payload_hash": digest,
        "evidence_json": json.dumps(
            {"score": pair["score"], "news": news, "market": market},
            ensure_ascii=False,
            default=str,
        ),
    }
    for key, value in override.items():
        if key in fields or key in PropositionLinkRecord.__dataclass_fields__:
            fields[key] = value
    return PropositionLinkRecord(**fields)


def write_links(pairs: list[dict], *, batch_id: str) -> int:
    """幂等写入 `pm_proposition_link`；返回写入行数。"""
    from dreambuddy_dal import get_prediction_market_repo

    repo = get_prediction_market_repo()
    records = [build_link_record(pair) for pair in pairs]
    result = repo.upsert_proposition_links(records, batch_id=batch_id)
    return result.written_count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="N0 命题级配对率报告")
    parser.add_argument("--news", required=True)
    parser.add_argument("--db", default="")
    parser.add_argument("--markets-json", default="", help="可选：直接用 JSON 市场清单代替 DAL")
    parser.add_argument(
        "--gamma-terms",
        default="",
        help="可选，逗号分隔的 gamma 搜索词（如 'Fed decision,Core CPI,jobs added'），直接触网取市场",
    )
    parser.add_argument(
        "--gamma-closed", action="store_true", help="按月窗口拉取已结算历史事件，覆盖新闻历史区间"
    )
    parser.add_argument("--gamma-start", default="2022-01", help="已结算事件起始月 YYYY-MM")
    parser.add_argument("--gamma-end", default="", help="已结算事件结束月 YYYY-MM（默认当前月）")
    parser.add_argument(
        "--gamma-tags", default=",".join(MACRO_TAGS), help="gamma 宏观标签 id，逗号分隔"
    )
    parser.add_argument(
        "--markets-cache", default="", help="市场清单缓存文件；重复运行直接复用，避免重复触网"
    )
    parser.add_argument("--refresh-markets", action="store_true", help="忽略缓存并重新抓取")
    parser.add_argument(
        "--harvest-only", action="store_true", help="只抓取市场并写缓存，不做新闻配对"
    )
    parser.add_argument("--limit", type=int, default=0, help="最多扫描多少条新闻（0=全部）")
    parser.add_argument(
        "--out", default=str(BASE_DIR / "ml_data/experiments/pm_proposition_pairs.json")
    )
    parser.add_argument(
        "--write-links",
        action="store_true",
        help="把配对结果幂等写入 19 DAL 的 pm_proposition_link 表（需同时指定 --db）",
    )
    parser.add_argument("--link-batch-id", default="", help="写入批次号；默认按时间生成")
    args = parser.parse_args(argv)

    if args.db:
        import os

        os.environ["DAL_DB_PATH"] = args.db

    now = datetime.now(timezone.utc)
    news_props: list[dict] = []
    scanned = 0
    if not args.harvest_only:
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

    if args.gamma_terms or args.gamma_closed:
        cache = Path(args.markets_cache) if args.markets_cache else None
        if cache and cache.exists() and not args.refresh_markets:
            markets = json.loads(cache.read_text(encoding="utf-8"))
            print(f"[gamma] 复用市场缓存 {len(markets)} 个 → {cache}")
        else:
            markets = []
            if cache and cache.exists():
                markets = json.loads(cache.read_text(encoding="utf-8"))
                print(f"[gamma] 在缓存 {len(markets)} 个基础上增量抓取")
            if args.gamma_terms:
                terms = [term.strip() for term in args.gamma_terms.split(",") if term.strip()]
                found = _gamma_markets(terms)
                markets.extend(found)
                print(f"[gamma] 搜索市场 {len(found)} 个（检索词 {len(terms)} 个）")
            if args.gamma_closed:
                gamma_end = args.gamma_end or now.strftime("%Y-%m")
                tags = tuple(term.strip() for term in args.gamma_tags.split(",") if term.strip())
                closed = _gamma_closed_markets(start=args.gamma_start, end=gamma_end, tags=tags)
                markets.extend(closed)
                print(f"[gamma] 已结算市场 {len(closed)} 个（{args.gamma_start}→{gamma_end}）")
            markets = _dedupe_markets(markets)
            print(f"[gamma] 去重后市场 {len(markets)} 个")
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(markets, ensure_ascii=False), encoding="utf-8")
                print(f"[gamma] 市场缓存写入 → {cache}")
            if args.harvest_only:
                print(f"[n0] harvest-only markets={len(markets)}")
                return 0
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
        text = " ".join(
            str(market.get(key) or "") for key in ("question", "event_title", "group_item_title")
        )
        for prop in extract_market_proposition(text, close_time=close_dt):
            market_props.append(
                {
                    "market_uid": market.get("market_uid"),
                    "question": market.get("question"),
                    "group_item_title": market.get("group_item_title"),
                    "event_title": market.get("event_title"),
                    "close_time": market.get("close_time"),
                    "entity": prop.entity,
                    "action": prop.action,
                    "value": prop.value,
                    "value_hi": prop.value_hi,
                    "period": prop.period,
                    "kind": prop.kind,
                    "prop": prop,
                }
            )

    unique_props: list[dict] = []
    seen_props: set[tuple] = set()
    for item in market_props:
        key = (
            item["market_uid"],
            item["entity"],
            item["action"],
            item["value"],
            item["value_hi"],
            item["period"],
            item["kind"],
        )
        if key in seen_props:
            continue
        seen_props.add(key)
        unique_props.append(item)
    market_props = unique_props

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

    market_entity = Counter(p["entity"] for p in market_props)
    pair_entity = Counter(p["market"]["entity"] for p in pairs)
    report = {
        "as_of": now.isoformat(),
        "news_rows_scanned": scanned,
        "markets_total": len(markets),
        "news_propositions": len(news_props),
        "news_by_entity": dict(Counter(p["entity"] for p in news_props)),
        "market_propositions": len(market_props),
        "market_by_entity": dict(market_entity),
        "pairs_by_entity": dict(pair_entity),
        "market_pairing_rate_by_entity": {
            entity: round(pair_entity[entity] / count, 4) for entity, count in market_entity.items()
        },
        "news_with_match_by_entity": dict(Counter(p["news"]["entity"] for p in pairs)),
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
    if args.write_links:
        if not args.db:
            print("[n0] --write-links 需要 --db 指向 19 DAL 数据库", file=sys.stderr)
            return 2
        batch_id = args.link_batch_id or f"n0-{now:%Y%m%dT%H%M%S}"
        written = write_links(pairs, batch_id=batch_id)
        print(f"[n0] pm_proposition_link written={written} batch={batch_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
