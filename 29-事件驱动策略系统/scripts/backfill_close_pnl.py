#!/usr/bin/env python3
"""backfill_close_pnl — 为事件门禁平仓/影子平仓回填事后价格与反事实收益（G-12）。

输入（均为 JSONL，只追加落盘的记录）：
    * ``runtime/event_gate_closes.jsonl``     22 真实平仓留痕
    * ``runtime/event_gate_close_shadow.jsonl`` 22 影子平仓留痕（shadow=True）

回填字段：
    * ``px_1h_later`` / ``px_4h_later`` / ``px_24h_later``：平仓后 1h/4h/24h 的
      实际价格（PIT：取覆盖目标时刻的小时/日线收盘，缺价跳过，不插值）；
    * ``would_be_pnl``：反事实收益 = 平仓后价格相对平仓价的方向收益，
      ``>0`` 表示「本次平仓方向正确」（做多平仓后下跌 / 做空平仓后上涨）；
    * ``px_at_close`` / ``pnl_source`` / ``pnl_backfilled_at``：可追溯标记。

价格源：54 ``l1agg.candles`` → L0 ``market.candles``（唯一取数口径）。
口径：只读回填，不改动原始执行字段；无法取价的记录保持 None（不伪造）。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE_DIR.parent
DEFAULT_CLOSES = BASE_DIR / "runtime" / "event_gate_closes.jsonl"
DEFAULT_SHADOW = BASE_DIR / "runtime" / "event_gate_close_shadow.jsonl"
DEFAULT_HORIZONS: tuple[int, ...] = (1, 4, 24)
DAY = 86400
HOUR = 3600
PNL_SOURCE = "54.l1agg.candles:l0.market.candles"

_candles_module: Any = None


def _load_candles() -> Any:
    """按文件路径加载 54 K 线模块（避免 29 侧引入重依赖）。"""
    global _candles_module
    if _candles_module is None:
        path = REPO_ROOT / "54-L1架构能力聚合层" / "l1agg" / "candles.py"
        spec = importlib.util.spec_from_file_location("_l1agg_candles_29", path)
        if spec is None or spec.loader is None:
            raise ImportError("l1agg.candles spec unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _candles_module = module
    return _candles_module


def normalize_symbol(inst_id: str) -> str:
    """把交易标的归一为 K 线可识别的基币（BTC-USDT-SWAP → BTC）。"""
    text = str(inst_id or "").strip().upper()
    for sep in ("-", "/", ":", "_"):
        if sep in text:
            text = text.split(sep, 1)[0]
            break
    for suffix in ("USDT", "USDC", "USD"):
        if text.endswith(suffix) and len(text) > len(suffix):
            text = text[: -len(suffix)]
            break
    return text


def _to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_ts(value: Any) -> int | None:
    if value in (None, ""):
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


def load_closes(path: str | Path) -> list[dict]:
    """读取 JSONL；文件不存在返回空列表。"""
    rows: list[dict] = []
    file_path = Path(path)
    if not file_path.is_file():
        return rows
    with file_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                payload = json.loads(text)
            except ValueError:
                continue
            if isinstance(payload, Mapping):
                rows.append(dict(payload))
    return rows


def _load_hourly_closes(symbol: str, days: int) -> list[tuple[int, float]]:
    """1h 收盘序列（按 ts 升序）；不可用返回空。测试可 monkeypatch。"""
    try:
        cset = _load_candles().load(symbol, bar="1h", days=max(2, int(days)))
    except Exception:  # noqa: BLE001 — 取数失败按缺价处理（FAIL-OPEN）
        return []
    return [(int(ts), float(close)) for ts, close in zip(cset.ts, cset.close, strict=False)]


def _load_daily_closes(symbol: str, days: int) -> list[tuple[int, float]]:
    """1d 收盘序列（仅用于 24h 兜底）；不可用返回空。"""
    try:
        cset = _load_candles().load(symbol, bar="1d", days=max(2, int(days)))
    except Exception:  # noqa: BLE001
        return []
    return [(int(ts), float(close)) for ts, close in zip(cset.ts, cset.close, strict=False)]


def _price_containing(
    series: Sequence[tuple[int, float]], target_ts: int, width: int
) -> float | None:
    """取覆盖 target_ts 的那根 K 线的收盘（PIT：收盘发生在 target 之后且不插值）。"""
    for ts, close in series:
        if ts - 1 <= target_ts < ts + width:
            return close
    return None


def _benefit(pos_side: str, px_close: float, px_later: float) -> float | None:
    """平仓动作的反事实收益（>0 表示平仓方向正确）。"""
    if px_close <= 0 or px_later <= 0:
        return None
    forward = (px_later - px_close) / px_close
    side = str(pos_side or "").lower()
    if side == "long":
        return round(-forward, 8)
    if side == "short":
        return round(forward, 8)
    return None


def backfill_record(
    record: Mapping[str, Any],
    *,
    hourly_loader: Callable[[str, int], list[tuple[int, float]]] = _load_hourly_closes,
    daily_loader: Callable[[str, int], list[tuple[int, float]]] = _load_daily_closes,
    horizons: Sequence[int] = DEFAULT_HORIZONS,
    force: bool = False,
) -> dict:
    """就地回填单条记录（返回新 dict；不修改入参）。"""
    row = dict(record)
    if not force and row.get("would_be_pnl") not in (None, ""):
        return row
    close_ts = _parse_ts(row.get("ts"))
    symbol = normalize_symbol(str(row.get("symbol") or ""))
    pos_side = str(row.get("pos_side") or "").lower()
    if close_ts is None or not symbol or pos_side not in ("long", "short"):
        return row

    max_horizon = max(int(h) for h in horizons) if horizons else 24
    days = max(2, math.ceil(max_horizon / 24) + 2)
    hourly = list(hourly_loader(symbol, days))
    daily: list[tuple[int, float]] | None = None

    px_close = _to_float(row.get("close_px"))
    if px_close is None:
        px_close = _price_containing(hourly, close_ts, HOUR)
    if px_close is None:
        return row

    px_later: dict[int, float | None] = {}
    for horizon in horizons:
        target = close_ts + int(horizon) * HOUR
        price = _price_containing(hourly, target, HOUR)
        if price is None and int(horizon) >= 24:
            if daily is None:
                daily = list(daily_loader(symbol, days))
            price = _price_containing(daily, target, DAY)
        px_later[int(horizon)] = price

    for horizon in (1, 4, 24):
        if horizon in px_later:
            row[f"px_{horizon}h_later"] = px_later[horizon]

    base_horizon = 24 if 24 in px_later else (max(px_later) if px_later else None)
    if base_horizon is not None and px_later.get(base_horizon) is not None:
        row["would_be_pnl"] = _benefit(pos_side, px_close, float(px_later[base_horizon]))
        row["would_be_pnl_horizon_h"] = int(base_horizon)

    if row.get("would_be_pnl") is not None:
        row["px_at_close"] = px_close
        row["pnl_source"] = PNL_SOURCE
        row["pnl_backfilled_at"] = datetime.now(timezone.utc).isoformat()
    return row


def backfill_file(
    path: str | Path,
    *,
    force: bool = False,
    dry_run: bool = False,
    **kwargs: Any,
) -> dict:
    """回填单个 JSONL 文件；返回统计。"""
    file_path = Path(path)
    rows = load_closes(file_path)
    if not rows:
        return {"path": str(file_path), "total": 0, "filled": 0, "skipped": True}
    filled = 0
    output: list[dict] = []
    for record in rows:
        updated = backfill_record(record, force=force, **kwargs)
        if updated.get("would_be_pnl") not in (None, "") and record.get("would_be_pnl") in (
            None,
            "",
        ):
            filled += 1
        output.append(updated)
    if not dry_run and filled:
        _atomic_write(file_path, output)
    return {
        "path": str(file_path),
        "total": len(rows),
        "filled": filled,
        "skipped": False,
        "dry_run": dry_run,
    }


def _atomic_write(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    """原子重写 JSONL（保留 .bak 备份，云端可回滚）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(dict(row), ensure_ascii=False) + "\n" for row in rows)
    if path.exists():
        path.with_name(path.name + ".bak").write_text(
            path.read_text(encoding="utf-8"), encoding="utf-8"
        )
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 事件门禁平仓事后收益回填")
    parser.add_argument("--closes", default=str(DEFAULT_CLOSES))
    parser.add_argument("--shadow", default=str(DEFAULT_SHADOW))
    parser.add_argument("--force", action="store_true", help="覆盖已回填记录")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    results = [
        backfill_file(args.closes, force=args.force, dry_run=args.dry_run),
        backfill_file(args.shadow, force=args.force, dry_run=args.dry_run),
    ]
    for result in results:
        print(
            f"{result['path']}: total={result['total']} filled={result['filled']}"
            + (" (dry-run)" if result.get("dry_run") else "")
        )
    total_filled = sum(result["filled"] for result in results)
    return 0 if total_filled >= 0 else 2


if __name__ == "__main__":
    sys.exit(main())
