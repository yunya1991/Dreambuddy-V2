#!/usr/bin/env python3
"""18 数据源连接器（只读 18，归一化落 staging 库）.

目标:
- 复用 18-数据获取中心/data_center.db 的 records 统一表，不重复实现采集。
- 归一化为逐标的 OHLCV + 5 类衍生品，并补齐 PIT 字段与 snapshot_id。
- 18 库为空/不存在时明确返回 WAITING_FOR_18_SNAPSHOT，不伪造数据。

只读/写入边界:
- 18 库以 mode=ro 打开，绝不写 18。
- 仅写 --out 指定的 staging 库（默认 19-数据访问层/data/market_snapshot_staging.db），
  不触碰生产 dreambuddy_core.db。

用法:
    # 真实 18 库
    python3 scripts/connect_18_market_source.py --as-of 2026-12-05
    # 自测夹具（写临时 18 库并在 /tmp 归一化）
    python3 scripts/connect_18_market_source.py --self-test
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DEFAULT_18_DB = REPO / "18-数据获取中心" / "data_center.db"
DEFAULT_OUT = REPO / "19-数据访问层" / "data" / "market_snapshot_staging.db"
REPORT_DIR = ROOT / "reports" / "20261205_data_source_18"

DERIV_SOURCES = {
    "okx_derivatives",
    "binance_futures",
    "coinglass",
    "coinglass_v4_api",
    "coinglass.com",
}
OHLCV_SOURCES = {"okx", "binance", "ccxt", "yfinance", "yahoo"}

# metrics key -> (dataset, slot)
METRIC_MAP = {
    "funding_rate_pct": ("funding", "value"),
    "funding_rate_annualized_pct": ("funding", "value2"),
    "next_funding_rate_pct": ("funding", "value3"),
    "open_interest_btc": ("oi", "value"),
    "open_interest_usd": ("oi", "value2"),
    "long_short_ratio": ("long_short", "value"),
    "long_account_pct": ("long_short", "value2"),
    "taker_buy_vol": ("taker", "value2"),
    "taker_sell_vol": ("taker", "value3"),
    "taker_buy_sell_ratio": ("taker", "value"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS market_ohlcv (
    snapshot_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    source TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    event_time INTEGER NOT NULL,
    published_at INTEGER NOT NULL,
    available_at INTEGER NOT NULL,
    observed_at INTEGER NOT NULL,
    ingested_at INTEGER NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    revision_id TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, symbol, timeframe, event_time, source)
);
CREATE TABLE IF NOT EXISTS market_derivatives (
    snapshot_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    dataset TEXT NOT NULL,
    source TEXT NOT NULL,
    event_time INTEGER NOT NULL,
    published_at INTEGER NOT NULL,
    available_at INTEGER NOT NULL,
    observed_at INTEGER NOT NULL,
    ingested_at INTEGER NOT NULL,
    value REAL, value2 REAL, value3 REAL,
    unit TEXT,
    revision_id TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, symbol, dataset, event_time, source)
);
CREATE TABLE IF NOT EXISTS market_ingest_snapshot (
    snapshot_id TEXT PRIMARY KEY,
    as_of INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    sources TEXT NOT NULL,
    symbols TEXT NOT NULL,
    row_counts TEXT NOT NULL,
    content_digest TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS market_ingest_errors (
    snapshot_id TEXT NOT NULL,
    dataset TEXT,
    detail TEXT,
    created_at INTEGER NOT NULL
);
"""


def _iso_epoch(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
        return int(v / 1000 if v > 1e11 else v)
    s = str(raw).strip()
    if not s:
        return None
    try:
        return int(float(s) / (1000 if float(s) > 1e11 else 1))
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        try:
            return int(
                datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
            )
        except ValueError:
            return None


def _symbol_of(raw: dict[str, Any], sub_category: str) -> str:
    for key in ("symbol", "instId", "inst_id", "ccy", "ticker"):
        val = raw.get(key)
        if isinstance(val, str) and val:
            s = val.upper()
            for suffix in ("-USDT-SWAP", "-USDT", "USDT", "-USD", "USD"):
                if s.endswith(suffix) and len(s) > len(suffix):
                    return s[: -len(suffix)]
            return s
    sub = (sub_category or "").upper()
    for suffix in ("-USDT-SWAP", "-USDT", "-USD"):
        if sub.endswith(suffix):
            return sub[: -len(suffix)]
    return sub or "UNKNOWN"


def _revision(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[
        :16
    ]


def normalize(
    con18: sqlite3.Connection, as_of_epoch: int
) -> tuple[list[dict], list[dict], dict[str, Any]]:
    stats: dict[str, Any] = {"records": 0, "unmapped_metrics": 0, "skipped_ts": 0}
    ohlcv: list[dict] = []
    deriv: list[dict] = []

    cols = {r[1] for r in con18.execute("PRAGMA table_info(records)")}
    if not cols:
        return ohlcv, deriv, stats
    required = {"source", "sub_category", "timestamp", "metrics", "timeseries", "raw"}
    if not required.issubset(cols):
        stats["schema_error"] = f"records 缺少列: {sorted(required - cols)}"
        return ohlcv, deriv, stats

    rows = con18.execute(
        "SELECT source, sub_category, timestamp, metrics, timeseries, raw FROM records"
    ).fetchall()
    stats["records"] = len(rows)

    for source, sub, ts_raw, metrics_raw, timeseries_raw, raw_raw in rows:
        source = (source or "").lower()
        record_ts = _iso_epoch(ts_raw)
        raw = _safe_json(raw_raw, {})
        metrics = _safe_json(metrics_raw, {})

        if source in DERIV_SOURCES and isinstance(metrics, dict) and record_ts:
            symbol = _symbol_of(raw, sub or "")
            merged: dict[tuple[str, str, int], dict] = {}
            for key, val in metrics.items():
                slot = METRIC_MAP.get(key)
                if slot is None and ("liq" in key.lower()):
                    if "long" in key.lower():
                        slot = ("liquidation", "value")
                    elif "short" in key.lower():
                        slot = ("liquidation", "value2")
                    else:
                        slot = ("liquidation", "value3")
                if slot is None or not isinstance(val, (int, float)):
                    if slot is None:
                        stats["unmapped_metrics"] += 1
                    continue
                dataset, field = slot
                item = merged.setdefault(
                    (symbol, dataset, record_ts),
                    {
                        "symbol": symbol,
                        "dataset": dataset,
                        "source": source,
                        "event_time": record_ts,
                        "published_at": record_ts,
                        "available_at": record_ts,
                        "observed_at": record_ts,
                        "ingested_at": record_ts,
                        "value": None,
                        "value2": None,
                        "value3": None,
                        "unit": key,
                    },
                )
                item[field] = float(val)
            deriv.extend(merged.values())

        timeseries = _safe_json(timeseries_raw, [])
        if isinstance(timeseries, dict):
            timeseries = timeseries.get("data") or []
        if isinstance(timeseries, list) and timeseries:
            for bar in timeseries:
                if not isinstance(bar, dict):
                    continue
                event = _iso_epoch(
                    bar.get("date") or bar.get("timestamp") or bar.get("ts") or bar.get("time")
                )
                close = bar.get("close", bar.get("value"))
                if event is None or close is None:
                    stats["skipped_ts"] += 1
                    continue
                if event > as_of_epoch:
                    continue
                published = event + 86400  # 日线收盘后才可用
                if published > as_of_epoch:
                    continue
                symbol = _symbol_of(raw, sub or "")
                payload = [
                    symbol,
                    event,
                    bar.get("open"),
                    bar.get("high"),
                    bar.get("low"),
                    close,
                    bar.get("volume"),
                ]
                ohlcv.append(
                    {
                        "symbol": symbol,
                        "source": source or "unknown",
                        "timeframe": "1D",
                        "event_time": event,
                        "published_at": published,
                        "available_at": published,
                        "observed_at": record_ts or published,
                        "ingested_at": record_ts or published,
                        "open": _float_or_none(bar.get("open")),
                        "high": _float_or_none(bar.get("high")),
                        "low": _float_or_none(bar.get("low")),
                        "close": float(close),
                        "volume": _float_or_none(bar.get("volume")),
                        "revision_id": _revision(payload),
                    }
                )

    return ohlcv, deriv, stats


def _safe_json(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _float_or_none(v: Any) -> Optional[float]:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def probe(con18: sqlite3.Connection, as_of_epoch: int) -> dict[str, Any]:
    """只读探测 18 库：表、覆盖、可映射性；不写任何库。"""
    tables = [r[0] for r in con18.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    out: dict[str, Any] = {"tables": tables}
    if "records" not in tables:
        return {**out, "verdict": "NO_RECORDS_TABLE"}

    cols = [r[1] for r in con18.execute("PRAGMA table_info(records)")]
    out["records_columns"] = cols
    total = con18.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    out["records"] = total
    if total == 0:
        return {**out, "verdict": "EMPTY"}

    min_ts, max_ts = con18.execute("SELECT MIN(timestamp), MAX(timestamp) FROM records").fetchone()
    out["timestamp_min"] = min_ts
    out["timestamp_max"] = max_ts
    out["top_pairs"] = [
        {"source": s, "sub_category": sub, "rows": n}
        for s, sub, n in con18.execute(
            "SELECT source, sub_category, COUNT(*) c FROM records "
            "GROUP BY source, sub_category ORDER BY c DESC LIMIT 15"
        )
    ]
    out["with_timeseries"] = con18.execute(
        "SELECT COUNT(*) FROM records WHERE timeseries IS NOT NULL AND timeseries NOT IN ('', '[]', 'null')"
    ).fetchone()[0]
    out["with_metrics"] = con18.execute(
        "SELECT COUNT(*) FROM records WHERE metrics IS NOT NULL AND metrics NOT IN ('', '{}', 'null')"
    ).fetchone()[0]
    out["ohlcv_candidates"] = con18.execute(
        "SELECT COUNT(*) FROM records WHERE timeseries IS NOT NULL AND timeseries NOT IN ('', '[]', 'null') "
        "AND (source IN ('okx','binance','ccxt','yfinance','yahoo') OR sub_category LIKE '%-USD%' OR sub_category LIKE '%-USDT%')"
    ).fetchone()[0]
    out["derivative_candidates"] = con18.execute(
        "SELECT COUNT(*) FROM records WHERE metrics IS NOT NULL AND metrics NOT IN ('', '{}', 'null') "
        "AND source IN ('okx_derivatives','binance_futures','coinglass','coinglass_v4_api','coinglass.com')"
    ).fetchone()[0]
    out["verdict"] = (
        "READY_FOR_CONNECT"
        if out["ohlcv_candidates"] or out["derivative_candidates"]
        else "NO_MAPPABLE_ROWS"
    )
    return out


def content_digest(ohlcv: list[dict], deriv: list[dict]) -> str:
    payload = {
        "ohlcv": sorted(
            [[r["symbol"], r["timeframe"], r["event_time"], r["close"], r["volume"]] for r in ohlcv]
        ),
        "deriv": sorted(
            [
                [r["symbol"], r["dataset"], r["event_time"], r["value"], r["value2"], r["value3"]]
                for r in deriv
            ]
        ),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def write_snapshot(
    out_db: Path,
    as_of_epoch: int,
    ohlcv: list[dict],
    deriv: list[dict],
    stats: dict[str, Any],
) -> dict[str, Any]:
    out_db.parent.mkdir(parents=True, exist_ok=True)
    digest = content_digest(ohlcv, deriv)
    snapshot_id = (
        f"snap18-{datetime.fromtimestamp(as_of_epoch, tz=timezone.utc):%Y%m%d}-{digest[:12]}"
    )
    now = int(datetime.now(timezone.utc).timestamp())

    con = sqlite3.connect(str(out_db))
    try:
        con.executescript(SCHEMA)
        for row in ohlcv:
            con.execute(
                "INSERT OR REPLACE INTO market_ohlcv (snapshot_id,symbol,source,timeframe,event_time,"
                "published_at,available_at,observed_at,ingested_at,open,high,low,close,volume,revision_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    snapshot_id,
                    row["symbol"],
                    row["source"],
                    row["timeframe"],
                    row["event_time"],
                    row["published_at"],
                    row["available_at"],
                    row["observed_at"],
                    row["ingested_at"],
                    row["open"],
                    row["high"],
                    row["low"],
                    row["close"],
                    row["volume"],
                    row["revision_id"],
                ),
            )
        for row in deriv:
            con.execute(
                "INSERT OR REPLACE INTO market_derivatives (snapshot_id,symbol,dataset,source,event_time,"
                "published_at,available_at,observed_at,ingested_at,value,value2,value3,unit,revision_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    snapshot_id,
                    row["symbol"],
                    row["dataset"],
                    row["source"],
                    row["event_time"],
                    row["published_at"],
                    row["available_at"],
                    row["observed_at"],
                    row["ingested_at"],
                    row["value"],
                    row["value2"],
                    row["value3"],
                    row["unit"],
                    _revision(
                        [
                            row["symbol"],
                            row["dataset"],
                            row["event_time"],
                            row["value"],
                            row["value2"],
                            row["value3"],
                        ]
                    ),
                ),
            )
        row_counts = {
            "ohlcv": len(ohlcv),
            "derivatives": len(deriv),
            "datasets": sorted({r["dataset"] for r in deriv}),
            "symbols": sorted({r["symbol"] for r in ohlcv} | {r["symbol"] for r in deriv}),
        }
        con.execute(
            "INSERT OR REPLACE INTO market_ingest_snapshot "
            "(snapshot_id,as_of,created_at,sources,symbols,row_counts,content_digest,status) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                snapshot_id,
                as_of_epoch,
                now,
                json.dumps(sorted({r["source"] for r in ohlcv} | {r["source"] for r in deriv})),
                json.dumps(row_counts["symbols"]),
                json.dumps(row_counts, ensure_ascii=False),
                digest,
                "PARTIAL" if stats.get("schema_error") else "OK",
            ),
        )
        con.commit()
    finally:
        con.close()
    return {"snapshot_id": snapshot_id, "content_digest": digest, "row_counts": row_counts}


def build_fixture(path: Path, as_of_epoch: int) -> None:
    """构造 18 风格 records，用于自测连接器。"""
    con = sqlite3.connect(str(path))
    try:
        con.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, source TEXT, category TEXT, sub_category TEXT, "
            "timestamp TEXT, metrics TEXT, timeseries TEXT, raw TEXT)"
        )
        ts = datetime.fromtimestamp(as_of_epoch - 3600, tz=timezone.utc).isoformat()
        con.execute(
            "INSERT INTO records (source,category,sub_category,timestamp,metrics,timeseries,raw) VALUES (?,?,?,?,?,?,?)",
            (
                "okx_derivatives",
                "chain",
                "derivatives",
                ts,
                json.dumps(
                    {
                        "funding_rate_pct": 0.01,
                        "funding_rate_annualized_pct": 10.95,
                        "open_interest_btc": 1000.0,
                        "open_interest_usd": 50000000.0,
                        "long_short_ratio": 1.2,
                        "taker_buy_vol": 100.0,
                        "taker_sell_vol": 80.0,
                        "taker_buy_sell_ratio": 1.25,
                        "liquidation_long_usd": 120000.0,
                        "liquidation_short_usd": 45000.0,
                    }
                ),
                "[]",
                json.dumps({"instId": "BTC-USDT-SWAP"}),
            ),
        )
        con.execute(
            "INSERT INTO records (source,category,sub_category,timestamp,metrics,timeseries,raw) VALUES (?,?,?,?,?,?,?)",
            (
                "yfinance",
                "market",
                "BTC-USD",
                ts,
                "{}",
                json.dumps(
                    [
                        {
                            "date": datetime.fromtimestamp(
                                as_of_epoch - 86400, tz=timezone.utc
                            ).strftime("%Y-%m-%d"),
                            "open": 100.0,
                            "high": 110.0,
                            "low": 95.0,
                            "close": 105.0,
                            "volume": 12345.0,
                        }
                    ]
                ),
                json.dumps({"symbol": "BTC-USD"}),
            ),
        )
        con.commit()
    finally:
        con.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="18 数据源连接器")
    parser.add_argument("--db", default=str(DEFAULT_18_DB), help="18 data_center.db（只读）")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="归一化 staging 库")
    parser.add_argument("--as-of", default="2026-12-05")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--probe", action="store_true", help="只读探测 18 库，不落库")
    args = parser.parse_args()

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    as_of_epoch = int(
        datetime.strptime(args.as_of, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    )

    src_db = Path(args.db).resolve()
    out_db = Path(args.out).resolve()
    if args.self_test:
        tmpdir = Path(tempfile.mkdtemp(prefix="18selftest_"))
        src_db = tmpdir / "data_center.db"
        out_db = tmpdir / "market_snapshot.db"
        build_fixture(src_db, as_of_epoch)

    status: dict[str, Any] = {
        "as_of": args.as_of,
        "source_18_db": str(src_db),
        "out_db": str(out_db),
        "self_test": args.self_test,
    }

    if args.probe:
        if not src_db.is_file() or src_db.stat().st_size == 0:
            probe_out: dict[str, Any] = {
                "verdict": "WAITING_FOR_18_SNAPSHOT",
                "source": str(src_db),
                "size_bytes": src_db.stat().st_size if src_db.is_file() else 0,
            }
        else:
            con18 = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
            try:
                probe_out = probe(con18, as_of_epoch)
            finally:
                con18.close()
        status.update({"probe": probe_out, "verdict": probe_out["verdict"]})
        (REPORT_DIR / "status.json").write_text(
            json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0

    if not src_db.is_file() or src_db.stat().st_size == 0:
        status.update(
            {
                "verdict": "WAITING_FOR_18_SNAPSHOT",
                "reason": "18 data_center.db 不存在或为空；需云端快照/镜像后再连",
                "rows": 0,
            }
        )
        (REPORT_DIR / "status.json").write_text(
            json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("WAITING_FOR_18_SNAPSHOT")
        print(f"source={src_db}")
        return 0

    con18 = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
    try:
        ohlcv, deriv, stats = normalize(con18, as_of_epoch)
    finally:
        con18.close()

    if not ohlcv and not deriv:
        status.update({"verdict": "NO_MAPPABLE_ROWS", "stats": stats, "rows": 0})
        (REPORT_DIR / "status.json").write_text(
            json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("NO_MAPPABLE_ROWS", json.dumps(stats, ensure_ascii=False))
        return 0

    written = write_snapshot(out_db, as_of_epoch, ohlcv, deriv, stats)
    status.update({"verdict": "OK", "stats": stats, **written})
    (REPORT_DIR / "status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("CONNECT_18_OK")
    print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
