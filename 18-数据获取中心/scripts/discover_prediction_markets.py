"""Polymarket 活跃市场受控发现（写入运行时 watchlist，不改版本控制配置）。

用途
    SPEC-29 预测市场时序特征要求稳定的 market watchlist；本脚本按
    ``sources.yaml → prediction.polymarket.watchlist.topics`` 的主题同义词，
    从 Gamma 公共 REST 拉取 ``active=true & closed=false`` 的活跃市场，
    经流动性/可交易/未到期门禁后，按 24h 成交量降序取前 N 个，
    写入 ``18-数据获取中心/runtime/prediction_watchlist.json``（运行时文件，不进 git）。

    collector 的 ``_watchlist`` 会合并该文件，因此 18 在线采集与 14d 回填
    无需 ``--market-ids`` 也能使用发现结果。

用法
    cd 18-数据获取中心
    python3 scripts/discover_prediction_markets.py --dry-run
    python3 scripts/discover_prediction_markets.py --max 30
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CONFIG_PATH = ROOT / "config" / "sources.yaml"
GAMMA_ENDPOINT = "https://gamma-api.polymarket.com/markets"
DEFAULT_OUT = ROOT / "runtime" / "prediction_watchlist.json"

TOPIC_SYNONYMS: dict[str, tuple[str, ...]] = {
    "crypto": (
        "crypto",
        "bitcoin",
        "btc",
        "ethereum",
        " eth",
        "solana",
        " xrp",
        "dogecoin",
        "cryptocurrency",
        "blockchain",
    ),
    "rates_policy": (
        "fed",
        "fomc",
        "interest rate",
        "rate cut",
        "rate hike",
        "powell",
        "central bank",
        "ecb",
        "boj",
        "basis points",
        " bps",
    ),
    "inflation": ("cpi", "inflation", "ppi", "pce", "price index"),
    "labor": ("jobs report", "payroll", "unemployment", "nonfarm", "jobless", "jobs added"),
    "geopolitics": (
        "election",
        "president",
        "war",
        "ceasefire",
        "sanction",
        "peace deal",
        "conflict",
        "russia",
        "ukraine",
        "china",
        "taiwan",
        "prime minister",
    ),
}


def _load_topics() -> list[str]:
    payload = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    watchlist = ((payload.get("prediction") or {}).get("polymarket") or {}).get("watchlist") or {}
    topics = watchlist.get("topics") or []
    return [str(item).strip() for item in topics if str(item).strip()]


def _json_list(value: Any) -> list:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    return list(value) if isinstance(value, (list, tuple)) else []


def _text_blob(market: dict) -> str:
    event = (market.get("events") or [{}])[0]
    parts = [
        market.get("question"),
        market.get("slug"),
        market.get("category"),
        market.get("description"),
        event.get("title"),
        event.get("slug"),
    ]
    parts.extend(
        str(tag.get("label") or tag.get("slug") or "") for tag in (event.get("tags") or [])
    )
    return " ".join(str(part) for part in parts if part).lower()


def _matches_topics(market: dict, topics: list[str]) -> bool:
    if not topics:
        return True
    blob = _text_blob(market)
    for topic in topics:
        for keyword in TOPIC_SYNONYMS.get(topic, (topic,)):
            if keyword.strip().lower() in blob:
                return True
    return False


def _future(market: dict, now: datetime) -> bool:
    raw = market.get("endDate") or market.get("end_date_iso")
    if not raw:
        return False
    try:
        end = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return False
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return end > now


def _liquid(market: dict) -> bool:
    def number(*keys: str) -> float:
        for key in keys:
            value = market.get(key)
            if value is None:
                continue
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
        return 0.0

    volume = number("volume24hr", "volume24Hr", "volume")
    liquidity = number("liquidityNum", "liquidity")
    return volume > 0 and liquidity > 0


def _is_candidate(market: dict, topics: list[str], now: datetime) -> bool:
    labels = _json_list(market.get("outcomes"))
    tokens = _json_list(market.get("clobTokenIds"))
    if not labels or len(tokens) != len(labels) or not all(str(token).strip() for token in tokens):
        return False
    if bool(market.get("closed")):
        return False
    return _matches_topics(market, topics) and _future(market, now) and _liquid(market)


def discover(
    *,
    topics: list[str],
    max_markets: int,
    max_pages: int,
    page_limit: int,
    sleep_s: float,
) -> list[dict]:
    now = datetime.now(timezone.utc)
    selected: dict[str, dict] = {}
    for page in range(max_pages):
        response = requests.get(
            GAMMA_ENDPOINT,
            params={
                "active": "true",
                "closed": "false",
                "limit": page_limit,
                "offset": page * page_limit,
                "order": "volume24hr",
                "ascending": "false",
            },
            timeout=20,
        )
        if response.status_code == 429:
            raise SystemExit("Gamma 429 限流，稍后重试")
        response.raise_for_status()
        payload = response.json()
        markets = payload if isinstance(payload, list) else payload.get("markets", [])
        if not markets:
            break
        for market in markets:
            market_id = str(market.get("id") or "").strip()
            if not market_id or market_id in selected:
                continue
            if _is_candidate(market, topics, now):
                selected[market_id] = market
        if len(selected) >= max_markets:
            break
        time.sleep(sleep_s)

    ranked = sorted(
        selected.values(),
        key=lambda market: float(market.get("volume24hr") or market.get("volume") or 0.0),
        reverse=True,
    )
    return ranked[:max_markets]


def _write_watchlist(path: Path, ids: list[str], topics: list[str]) -> None:
    payload: dict[str, Any] = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                payload = existing
        except (OSError, json.JSONDecodeError):
            payload = {}
    payload["polymarket"] = ids
    payload["topics"] = topics
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Polymarket 活跃市场受控发现")
    parser.add_argument("--max", type=int, default=50, help="最多保留多少个市场")
    parser.add_argument("--max-pages", type=int, default=10)
    parser.add_argument("--page-limit", type=int, default=100)
    parser.add_argument("--sleep", type=float, default=0.3)
    parser.add_argument("--topics", default="", help="逗号分隔覆盖配置 topics")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    topics = (
        [item.strip() for item in args.topics.split(",") if item.strip()]
        if args.topics
        else _load_topics()
    )
    if args.max <= 0:
        raise SystemExit("--max 必须为正整数")

    ranked = discover(
        topics=topics,
        max_markets=args.max,
        max_pages=args.max_pages,
        page_limit=args.page_limit,
        sleep_s=args.sleep,
    )
    ids = [str(market.get("id")) for market in ranked]
    print(f"topics={topics} selected={len(ids)}")
    for market in ranked:
        print(
            f"  {market.get('id')} vol24h={market.get('volume24hr')} "
            f"liq={market.get('liquidityNum') or market.get('liquidity')} "
            f"| {str(market.get('question'))[:80]}"
        )
    if args.dry_run:
        print("dry-run: 未写运行时 watchlist")
        return 0
    if not ids:
        print("未发现符合门禁的市场，保留原 watchlist 不变")
        return 0
    out = Path(args.out)
    _write_watchlist(out, ids, topics)
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
