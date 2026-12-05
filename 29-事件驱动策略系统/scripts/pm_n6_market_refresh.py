#!/usr/bin/env python3
"""N6 Polymarket 未到期市场刷新 + 经济日历过滤（SPEC-29 PM 多场加权共识 / P2b）。

问题：本地 ``pm_markets_n0_cache_local.json`` 全是已结算市场，无法前瞻累积
PIT 规模快照。本脚本拉取 gamma **未到期** 市场，再用 19 DAL ``mm_events``
（前端「经济日历」同一份数据）过滤，只保留与**未来已排期宏观事件**对齐的命题。

纪律：
    * 只做预期共识（ex-ante）：只保留 ``close_time > now`` 且命中的是
      ``release_at > now`` 的未公布事件；
    * 实体 → 日历类型映射固定，``u3`` 等无对应日历类型的宁缺勿造（跳过）；
    * 期间对齐：命题 ``period`` 与事件 ``release_at`` 的 ``YYYY-MM`` 相同；
      ``period`` 缺失时才退回 ``close_time`` 落在事件后 ``--window-days`` 窗口内；
    * 只读：gamma 只读，DAL 只读；不发写请求、不接 run.py、不 live。

输出：
    * ``--out``        P1 兼容的市场缓存（list），可直接作为
      ``pm_n6_consensus_index.py --poly-cache``；
    * ``--raw-out``    已抽出命题的未到期市场（offline 复跑过滤用）；
    * ``--meta-out``   本次刷新/过滤的计数、日历状态、跳过原因。

    python3 scripts/pm_n6_market_refresh.py --ahead-days 90
    python3 scripts/pm_n6_market_refresh.py --offline
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DAL_ROOT = BASE_DIR.parent / "19-数据访问层"
for _path in (BASE_DIR, DAL_ROOT, BASE_DIR / "scripts"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven import pm_dal_source  # noqa: E402
from event_driven.macro_calendar_source import MacroCalendarSource, MacroRelease  # noqa: E402
from event_driven.pm_proposition import (  # noqa: E402
    Proposition,
    extract_market_proposition,
)
from pm_n1_evaluate import GAMMA_API, _http_json  # noqa: E402

# 实体 → 19 DAL 日历 canonical 类型；没有对应日历类型的实体（如 u3）不进映射。
ENTITY_TO_CALENDAR = {
    "cpi": "cpi",
    "nfp": "nfp",
    "fed_rate": "fomc",
    "ppi": "ppi",
    "pce": "pce",
}
# gamma 宏观标签：economy + macro-indicators；只扫宏观标签，避免 2000+ 体育/政治市场。
# 宏观相关 gamma 标签：Economy(100328) / Macro Indicators(102000) / Economy(130)
# / Interest Rates(131) / Recession(100201) / Economic Policy(101800)
# 扩展后日历关联市场 1 → 42（2026-12-05 云端实测，FOMC/CPI 为主）
MACRO_TAGS = ("100328", "102000", "130", "131", "100201", "101800")
_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_EVENT_PERIOD_RE = re.compile(rf"\b({_MONTHS})\b(?:\s+\d{{1,2}},?)?\s+(20\d{{2}})", re.I)
_MONTH_NUMBER = {
    name: index
    for index, name in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ),
        start=1,
    )
}


def _parse_time(value) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat()


def release_period(release: MacroRelease) -> str:
    """日历事件的「数据月份」（YYYY-MM）。

    19 DAL 的 ``release_at`` 是**公布日**：11 月 CPI 在 12 月公布，标题为
    "Consumer Price Index for November 2026"，因此必须取标题里的数据月份，
    不能用公布月。FOMC 标题月份即会议月；标题无月份时按非 FOMC 数据月（上月）推断。
    """
    match = _EVENT_PERIOD_RE.search(release.title or "")
    if match:
        month = _MONTH_NUMBER[match.group(1).lower()]
        return f"{int(match.group(2)):04d}-{month:02d}"
    if release.event_type == "fomc":
        return release.release_at.strftime("%Y-%m")
    previous = release.release_at.replace(day=1) - timedelta(days=1)
    return previous.strftime("%Y-%m")


def proposition_payload(prop: Proposition) -> dict:
    return {
        "entity": prop.entity,
        "action": prop.action,
        "value": prop.value,
        "period": prop.period,
        "kind": prop.kind,
        "value_hi": prop.value_hi,
    }


def normalize_market(market: dict) -> dict | None:
    """gamma 市场对象 → P1 兼容的最小市场结构；缺 id 返回 None。"""
    market_id = market.get("id")
    if not market_id:
        return None
    events = market.get("events") or []
    event_title = ""
    if events:
        event_title = str(events[0].get("title") or "")
    return {
        "market_uid": f"polymarket:{market_id}",
        "question": str(market.get("question") or ""),
        "group_item_title": str(market.get("groupItemTitle") or ""),
        "event_title": event_title or str(market.get("groupItemTitle") or ""),
        "close_time": str(market.get("endDate") or market.get("endDateIso") or ""),
    }


def extract_raw_markets(
    gamma_markets: list[dict],
) -> tuple[list[dict], Counter]:
    """把 gamma 市场归一 + 抽命题；无命题的市场不进 raw（避免缓存膨胀）。"""
    raw: list[dict] = []
    counts: Counter = Counter()
    seen: set[str] = set()
    for market in gamma_markets:
        normalized = normalize_market(market)
        if normalized is None:
            counts["missing_market_id"] += 1
            continue
        uid = normalized["market_uid"]
        if uid in seen:
            counts["duplicate_market"] += 1
            continue
        seen.add(uid)
        close_dt = _parse_time(normalized["close_time"])
        if close_dt is None:
            counts["missing_close_time"] += 1
            continue
        text = " ".join(normalized[key] for key in ("question", "event_title", "group_item_title"))
        props = extract_market_proposition(text, close_time=close_dt)
        if not props:
            counts["no_proposition"] += 1
            continue
        raw.append({**normalized, "proposition": proposition_payload(props[0])})
        counts["raw_macro"] += 1
    return raw, counts


def releases_by_type(
    releases: list[MacroRelease], *, now: datetime
) -> dict[str, list[MacroRelease]]:
    """只保留 ``release_at > now`` 的未公布事件，按 canonical 类型分组。"""
    grouped: dict[str, list[MacroRelease]] = {}
    for release in releases:
        if release.release_at <= now:
            continue
        grouped.setdefault(release.event_type, []).append(release)
    for items in grouped.values():
        items.sort(key=lambda item: item.release_at)
    return grouped


def match_release(
    prop: Proposition,
    close_dt: datetime,
    grouped: dict[str, list[MacroRelease]],
    *,
    window_days: int,
) -> tuple[dict | None, str]:
    """返回 (匹配到的日历事件, 原因)；无法匹配时事件为 None。"""
    calendar_type = ENTITY_TO_CALENDAR.get(prop.entity)
    if calendar_type is None:
        return None, "unmapped_entity"
    candidates = grouped.get(calendar_type) or []
    if not candidates:
        return None, "no_upcoming_calendar"

    if prop.period:
        for release in candidates:
            period = release_period(release)
            if period == prop.period:
                return {
                    "event_id": release.event_id,
                    "event_type": release.event_type,
                    "event_period": period,
                    "release_at": _iso(release.release_at),
                    "title": release.title,
                    "match_reason": "period",
                }, "period"
        return None, "period_mismatch"

    # 命题期间缺失时才用 close_time 窗口兜底；要求市场在事件之后结算。
    for release in candidates:
        delta = (close_dt - release.release_at).total_seconds()
        if 0 <= delta <= window_days * 86400:
            return {
                "event_id": release.event_id,
                "event_type": release.event_type,
                "event_period": release_period(release),
                "release_at": _iso(release.release_at),
                "title": release.title,
                "match_reason": "close_window",
            }, "close_window"
    return None, "outside_window"


def filter_markets(
    raw_markets: list[dict],
    releases: list[MacroRelease],
    *,
    now: datetime,
    window_days: int,
) -> dict:
    """按未来经济日历过滤 raw 市场；返回 kept / skipped / 计数。"""
    grouped = releases_by_type(releases, now=now)
    kept: list[dict] = []
    skipped: list[dict] = []
    counts: Counter = Counter()
    for market in raw_markets:
        uid = str(market.get("market_uid") or "")
        close_dt = _parse_time(market.get("close_time"))
        if not uid:
            counts["missing_market_uid"] += 1
            skipped.append({"market_uid": uid, "reason": "missing_market_uid"})
            continue
        if close_dt is None:
            counts["missing_close_time"] += 1
            skipped.append({"market_uid": uid, "reason": "missing_close_time"})
            continue
        if close_dt <= now:
            counts["expired"] += 1
            skipped.append({"market_uid": uid, "reason": "expired"})
            continue

        text = " ".join(
            str(market.get(key) or "") for key in ("question", "event_title", "group_item_title")
        )
        props = extract_market_proposition(text, close_time=close_dt)
        if not props:
            counts["no_proposition"] += 1
            skipped.append({"market_uid": uid, "reason": "no_proposition"})
            continue

        matched: dict | None = None
        matched_prop: Proposition | None = None
        reason = "no_calendar_match"
        for prop in props:
            candidate, reason = match_release(prop, close_dt, grouped, window_days=window_days)
            if candidate is not None:
                matched, matched_prop = candidate, prop
                break
        if matched is None or matched_prop is None:
            counts[reason] += 1
            skipped.append({"market_uid": uid, "reason": reason})
            continue

        counts["kept"] += 1
        kept.append(
            {
                **{
                    key: market.get(key)
                    for key in (
                        "market_uid",
                        "question",
                        "group_item_title",
                        "event_title",
                        "close_time",
                    )
                },
                "proposition": proposition_payload(matched_prop),
                "calendar": matched,
            }
        )
    return {"markets": kept, "skipped": skipped, "counts": dict(counts)}


def fetch_active_markets(
    *,
    tag_ids: tuple[str, ...],
    page_size: int,
    max_pages: int,
    sleep: float,
) -> tuple[list[dict], list[dict], int]:
    """按宏观标签分页拉 gamma ``closed=false`` 市场；逐页失败记录，不伪造。"""
    markets: list[dict] = []
    errors: list[dict] = []
    pages = 0
    for tag in tag_ids or ("",):
        # gamma 会把 limit 截断到服务端上限（实测 100）；以首屏实际条数为步长，
        # 否则 len(items) < page_size 会被误判为「已到最后一页」。
        step = max(1, page_size)
        for page in range(max_pages):
            url = (
                f"{GAMMA_API}/markets?closed=false&limit={step}"
                f"&offset={page * step}&order=endDate&ascending=true"
            )
            if tag:
                url += f"&tag_id={tag}"
            try:
                payload = _http_json(url)
            except Exception as exc:  # 网络失败逐页记录并切到下一个标签，不编造数据
                errors.append({"tag": tag, "page": page, "url": url, "error": str(exc)})
                print(f"[refresh] tag={tag or '-'} 第 {page} 页失败: {exc}", file=sys.stderr)
                break
            items = payload if isinstance(payload, list) else (payload.get("data") or [])
            pages += 1
            if not items:
                break
            if page == 0 and len(items) < step:
                step = len(items)
            markets.extend(items)
            if len(items) < step:
                break
            if sleep > 0:
                time.sleep(sleep)
    return markets, errors, pages


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_watchlist(path: Path, market_uids: list[str]) -> int:
    """把过滤后的市场写入 18 域 runtime watchlist（合并去重，保留其他 venue 与已有条目）。

    18 域 collector ``load_runtime_watchlist(venue)`` 读此文件（格式
    ``{"polymarket": ["id", ...], "kalshi": [...]}``），自动与静态 config
    watchlist 合并。market_uid 形如 ``polymarket:<market_id>``。
    """
    existing = load_json(path, {}) if path.exists() else {}
    if not isinstance(existing, dict):
        existing = {}
    by_venue: dict[str, list[str]] = {}
    for uid in market_uids:
        if not isinstance(uid, str) or ":" not in uid:
            continue
        venue, mid = uid.split(":", 1)
        venue = venue.strip()
        mid = mid.strip()
        if venue and mid:
            by_venue.setdefault(venue, []).append(mid)
    for venue, ids in by_venue.items():
        cur = existing.get(venue)
        if not isinstance(cur, list):
            cur = []
        existing[venue] = list(dict.fromkeys(cur + ids))  # 去重保序
    existing["updated_at"] = datetime.now(timezone.utc).isoformat()
    existing["source"] = "pm_n6_market_refresh"
    write_json(path, existing)
    return sum(len(v) for k, v in existing.items() if isinstance(v, list))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Polymarket 未到期市场刷新 + 经济日历过滤（只读）")
    parser.add_argument(
        "--raw-out",
        default=str(BASE_DIR / "ml_data/experiments/pm_markets_active_raw_local.json"),
    )
    parser.add_argument(
        "--out",
        default=str(BASE_DIR / "ml_data/experiments/pm_markets_active_filtered_local.json"),
    )
    parser.add_argument(
        "--meta-out",
        default=str(BASE_DIR / "ml_data/experiments/pm_markets_active_filtered_meta.json"),
    )
    parser.add_argument("--offline", action="store_true", help="不联网，复用 --raw-out 重新过滤")
    parser.add_argument(
        "--source",
        choices=("auto", "dal", "gamma"),
        default="auto",
        help="市场来源：auto 优先 18→19 DAL pm_*，不可用回退 gamma；dal/gamma 强制",
    )
    parser.add_argument("--dal-db", default="", help="19 DAL 路径；默认 dreambuddy_core.db")
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--max-pages", type=int, default=30)
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument(
        "--tag-ids",
        default=",".join(MACRO_TAGS),
        help="gamma 宏观标签，逗号分隔；默认 economy + macro-indicators",
    )
    parser.add_argument("--ahead-days", type=int, default=90)
    parser.add_argument("--window-days", type=int, default=14)
    parser.add_argument("--calendar-db", default="", help="19 DAL 路径；默认 dreambuddy_core.db")
    parser.add_argument(
        "--watchlist-out",
        default=str(BASE_DIR.parent / "18-数据获取中心" / "runtime" / "prediction_watchlist.json"),
        help="把过滤后的市场写入 18 域 runtime watchlist（供 18 域在线采集器合并采集）；传空字符串禁用",
    )
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    calendar = MacroCalendarSource(
        db_path=args.calendar_db or None,
        back_days=0,
    )
    releases = calendar.upcoming(now, ahead_days=args.ahead_days)

    fetch_meta = {"source": "offline", "pages": 0, "fetched": 0, "errors": [], "tag_ids": []}
    raw_counts: Counter = Counter()
    raw_path = Path(args.raw_out)
    if args.offline:
        raw_markets = load_json(raw_path, None)
        if raw_markets is None:
            print(f"[refresh] --offline 但 raw 缓存不存在: {raw_path}", file=sys.stderr)
            return 2
        if not isinstance(raw_markets, list):
            print(f"[refresh] raw 缓存格式不是 list: {raw_path}", file=sys.stderr)
            return 2
        raw_counts["raw_macro"] = len(raw_markets)
    else:
        pages = 0
        errors: list[dict] = []
        tag_ids: tuple[str, ...] = ()
        dal_meta: dict = {"available": False, "reason": "disabled"}
        dal_markets: list[dict] = []
        gamma_markets: list[dict] = []

        if args.source in ("auto", "dal"):
            dal_markets, dal_meta = pm_dal_source.load_active_market_dicts(
                args.dal_db or None,
                now=now,
                ahead_days=args.ahead_days,
            )
            if args.source == "dal" and not dal_markets:
                print(f"[refresh] DAL 不可用且 --source=dal: {dal_meta}", file=sys.stderr)
                return 2

        if args.source in ("auto", "gamma"):
            tag_ids = tuple(part.strip() for part in args.tag_ids.split(",") if part.strip())
            gamma_markets, errors, pages = fetch_active_markets(
                tag_ids=tag_ids,
                page_size=args.page_size,
                max_pages=args.max_pages,
                sleep=args.sleep,
            )

        # auto = 18 DAL ∪ gamma 宏观标签：DAL 去重优先，gamma 补齐 18 watchlist 未覆盖的市场。
        merged = dal_markets + gamma_markets
        if dal_markets and gamma_markets:
            source_used = "dal+gamma"
        elif dal_markets:
            source_used = "dal"
        else:
            source_used = "gamma"

        raw_markets, raw_counts = extract_raw_markets(merged)
        write_json(raw_path, raw_markets)
        fetch_meta = {
            "source": source_used,
            "pages": pages,
            "fetched": len(merged),
            "errors": errors,
            "tag_ids": list(tag_ids),
            "dal": dal_meta,
            "dal_markets": len(dal_markets),
            "gamma_markets": len(gamma_markets),
        }

    filtered = filter_markets(
        raw_markets,
        releases,
        now=now,
        window_days=args.window_days,
    )
    write_json(Path(args.out), filtered["markets"])

    by_type: Counter = Counter(release.event_type for release in releases)
    meta = {
        "as_of": _iso(now),
        "spec": "SPEC-29 PM 多场加权共识 v0.1 / P2b：未到期市场 + 经济日历过滤",
        "mode": "offline" if args.offline else fetch_meta.get("source", "gamma"),
        "calendar": {
            "db": str(calendar.db_path),
            "degraded": calendar.degraded,
            "degraded_reason": calendar.degraded_reason,
            "ahead_days": args.ahead_days,
            "releases": len(releases),
            "by_type": dict(sorted(by_type.items())),
        },
        "fetch": fetch_meta,
        "raw": {"path": str(raw_path), "counts": dict(raw_counts)},
        "filter": {
            "window_days": args.window_days,
            "before": len(raw_markets),
            "after": len(filtered["markets"]),
            "counts": filtered["counts"],
            "skipped": filtered["skipped"][:200],
        },
        "outputs": {"markets": str(Path(args.out)), "meta": str(Path(args.meta_out))},
        "note": "PM 仍 shadow：不生成方向、不定仓、不 live、不接 M1",
    }
    # 同步写入 18 域 runtime watchlist：让 18 域在线采集器持续采集这些 CPI/NFP/FOMC 阶梯市场，
    # 在 19 DAL 累积事件时点前的 PIT 规模快照（volume/liquidity/openInterest），使 W1–W3 可验证。
    if args.watchlist_out:
        uids = [m.get("market_uid") for m in filtered["markets"] if isinstance(m, dict)]
        n = write_watchlist(Path(args.watchlist_out), [u for u in uids if u])
        print(f"[refresh] watchlist -> {args.watchlist_out} ({n} markets across venues)")
        meta["watchlist"] = {"path": args.watchlist_out, "markets": n}
    write_json(Path(args.meta_out), meta)

    print(
        f"[refresh] mode={meta['mode']} source={fetch_meta.get('source')} "
        f"fetched={fetch_meta['fetched']} "
        f"raw_macro={len(raw_markets)} filtered={len(filtered['markets'])} "
        f"calendar={len(releases)} degraded={calendar.degraded} -> {args.out}"
    )
    print(f"[refresh] filter_counts={filtered['counts']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
