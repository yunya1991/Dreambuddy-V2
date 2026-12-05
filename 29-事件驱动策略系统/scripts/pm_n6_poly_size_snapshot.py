#!/usr/bin/env python3
"""N6 Polymarket 规模快照采集（SPEC-29 PM 多场加权共识 / P2）。

只读：拉 gamma ``/markets/{id}`` 的**当前累计**规模，按采集时点 ``as_of`` 落盘。

硬约束（PIT）：gamma 只提供当前累计 ``volume/liquidity``，没有历史逐时点规模，
因此本快照**只能服务 ``as_of`` 之后的未来事件**；禁止用它回填历史事件的权重。
历史事件缺 PIT 规模时，P1 仍降级等权 + ``size_missing``。

输出结构（按 uid 保存快照序列，便于 P1 取 ``as_of_ts ≤ snapshot`` 的最近一条）：

    {
      "as_of": "...",
      "series": {
        "polymarket:4469526": [
          {"as_of": "...", "as_of_ts": 1790000000, "size": 2671.4,
           "source": "volume_total", "closed": true, "condition_id": "0x..."}
        ]
      },
      "errors": {"polymarket:xxx": "错误信息"}
    }

    python3 scripts/pm_n6_poly_size_snapshot.py --uids polymarket:4469526
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DAL_ROOT = BASE_DIR.parent / "19-数据访问层"
for _path in (BASE_DIR, DAL_ROOT, BASE_DIR / "scripts"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven import pm_dal_source  # noqa: E402
from pm_n1_evaluate import GAMMA_API, _http_json  # noqa: E402

SIZE_FIELDS = (
    ("volume_24h", "volume24hr"),
    ("open_interest", "openInterest"),
    ("volume_total", "volumeNum"),
    ("volume_total", "volume"),
    ("liquidity", "liquidityNum"),
    ("liquidity", "liquidity"),
)


def _to_float(value) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def select_size(payload: dict) -> dict | None:
    """按预注册优先级选规模：24h 量 > 未平仓 > 总成交量 > 流动性。"""
    for source, field in SIZE_FIELDS:
        value = _to_float(payload.get(field))
        if value is not None and value > 0:
            return {"size": value, "source": source}
    return None


def merge_snapshot(series: list[dict], snapshot: dict) -> list[dict]:
    """同一 as_of_ts 覆盖、其余保留，按时间升序返回。"""
    by_ts = {int(item["as_of_ts"]): item for item in series if item.get("as_of_ts") is not None}
    by_ts[int(snapshot["as_of_ts"])] = snapshot
    return [by_ts[ts] for ts in sorted(by_ts)]


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _parse_as_of(value: str) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _default_uids(markets: list[dict], max_markets: int) -> list[str]:
    rows = [
        market
        for market in markets
        if str(market.get("market_uid") or "").startswith("polymarket:")
    ]
    rows.sort(key=lambda market: str(market.get("close_time") or ""), reverse=True)
    return [str(market["market_uid"]) for market in rows[:max_markets]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Polymarket 规模快照采集（只读）")
    parser.add_argument(
        "--markets",
        default=str(BASE_DIR / "ml_data/experiments/pm_markets_n0_cache_local.json"),
        help="市场缓存（提供 market_uid/close_time）",
    )
    parser.add_argument("--uids", default="", help="逗号分隔的 market_uid；为空则从 --markets 取")
    parser.add_argument("--max-markets", type=int, default=100)
    parser.add_argument("--as-of", default="", help="采集时点 ISO；默认当前时间")
    parser.add_argument(
        "--source",
        choices=("auto", "dal", "gamma"),
        default="auto",
        help="规模来源：auto 优先 18→19 DAL pm_market_snapshots，缺失回退 gamma",
    )
    parser.add_argument("--dal-db", default="", help="19 DAL 路径；默认 dreambuddy_core.db")
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument(
        "--out",
        default=str(BASE_DIR / "ml_data/experiments/pm_poly_size_snapshot_local.json"),
    )
    args = parser.parse_args(argv)

    markets = load_json(Path(args.markets), [])
    if args.uids:
        uids = [uid.strip() for uid in args.uids.split(",") if uid.strip()]
    else:
        uids = _default_uids(markets, args.max_markets)

    as_of = _parse_as_of(args.as_of)
    as_of_iso = as_of.isoformat()
    as_of_ts = int(as_of.timestamp())

    out_path = Path(args.out)
    existing = load_json(out_path, {})
    series: dict[str, list[dict]] = existing.get("series") or {}
    errors: dict[str, str] = {}

    # 18 已把快照写入 19 DAL；优先按 as_of 取 PIT 快照，缺失再回退 gamma。
    dal_fields: dict[str, dict] = {}
    dal_meta: dict = {"available": False, "reason": "disabled"}
    if args.source in ("auto", "dal"):
        dal_fields, dal_meta = pm_dal_source.load_snapshot_fields(
            args.dal_db or None,
            uids=list(dict.fromkeys(uids)),
            as_of=as_of,
        )
        if args.source == "dal" and not dal_meta.get("available"):
            print(f"[size] DAL 不可用且 --source=dal: {dal_meta}", file=sys.stderr)
            return 2

    fetched = 0
    with_size = 0
    for uid in dict.fromkeys(uids):
        market_id = str(uid).partition(":")[2]
        if not market_id:
            continue
        dal_entry = dal_fields.get(uid)
        if dal_entry:
            fields = dal_entry.get("fields") or {}
            selected = select_size(fields)
            fetched += 1
            if selected:
                with_size += 1
            snapshot = {
                "as_of": as_of_iso,
                "as_of_ts": as_of_ts,
                "size": selected["size"] if selected else None,
                "source": selected["source"] if selected else None,
                "source_kind": "dal",
                "closed": not bool(dal_entry.get("is_tradeable", True))
                or dal_entry.get("status") != "active",
                "dal_status": dal_entry.get("status"),
                "source_ts": dal_entry.get("source_ts"),
                "available_at": dal_entry.get("available_at"),
                "volume": _to_float(fields.get("volumeNum")),
                "volume_24h": _to_float(fields.get("volume24hr")),
                "open_interest": _to_float(fields.get("openInterest")),
                "liquidity": _to_float(fields.get("liquidity")),
            }
            series[uid] = merge_snapshot(series.get(uid) or [], snapshot)
            continue
        if args.source == "dal":
            errors[uid] = "dal_snapshot_missing"
            continue
        try:
            payload = _http_json(f"{GAMMA_API}/markets/{market_id}")
        except Exception as exc:  # 网络失败逐条记录，不伪造
            errors[uid] = str(exc)
            print(f"[size] {uid} 拉取失败: {exc}", file=sys.stderr)
            continue
        fetched += 1
        selected = select_size(payload)
        if selected:
            with_size += 1
        snapshot = {
            "as_of": as_of_iso,
            "as_of_ts": as_of_ts,
            "size": selected["size"] if selected else None,
            "source": selected["source"] if selected else None,
            "source_kind": "gamma",
            "closed": bool(payload.get("closed")),
            "condition_id": payload.get("conditionId"),
            "volume": _to_float(payload.get("volumeNum")),
            "volume_24h": _to_float(payload.get("volume24hr")),
            "open_interest": _to_float(payload.get("openInterest")),
            "liquidity": _to_float(payload.get("liquidityNum")),
        }
        series[uid] = merge_snapshot(series.get(uid) or [], snapshot)
        if args.sleep > 0:
            time.sleep(args.sleep)

    report = {
        "as_of": as_of_iso,
        "as_of_ts": as_of_ts,
        "source": args.source,
        "dal": dal_meta,
        "spec": "SPEC-29 P2：仅采集时点快照；禁止回填历史事件权重",
        "requested": len(set(uids)),
        "fetched": fetched,
        "with_size": with_size,
        "series": series,
        "errors": errors,
    }
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[size] source={args.source} dal_available={dal_meta.get('available')} "
        f"requested={len(set(uids))} fetched={fetched} with_size={with_size} "
        f"errors={len(errors)} -> {out_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
